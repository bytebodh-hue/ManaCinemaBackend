import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.http import HttpResponse, HttpResponseRedirect
from django.utils import timezone
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from . import devices, google, referrals
from .models import PasswordResetCode, Profile
from .services import PERIODS, find_user_by_email, leaderboard, normalize_email, user_payload

log = logging.getLogger(__name__)
User = get_user_model()


class AuthThrottle(SimpleRateThrottle):
    """Per-IP limit on login / sign-up / code checks."""

    scope = "auth"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class ResetThrottle(AuthThrottle):
    scope = "password_reset"


class AppRedirect(HttpResponseRedirect):
    # Allow redirecting back into the app's deep-link scheme
    allowed_schemes = ["http", "https", "manacinema", "exp", "exps"]


def _require(data, *fields):
    missing = {f: "This field is required." for f in fields if not str(data.get(f) or "").strip()}
    if missing:
        raise ValidationError(missing)


def _check_password(password, user=None, field="password"):
    try:
        password_validation.validate_password(password, user)
    except DjangoValidationError as e:
        raise ValidationError({field: list(e.messages)})


def _session(request, user, status_code=status.HTTP_200_OK):
    # Enforces the accounts-per-device limit and remembers this device for the account
    devices.link(request, user)
    token, _ = Token.objects.get_or_create(user=user)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    return Response({"token": token.key, "user": user_payload(user)}, status=status_code)


# --- Email + password --------------------------------------------------------


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def register(request):
    data = request.data
    _require(data, "name", "email", "password")
    email = normalize_email(data["email"])
    name = data["name"].strip()[:150]
    if find_user_by_email(email):
        raise ValidationError({"email": ["An account with this email already exists. Try logging in."]})
    devices.ensure_room(request)  # before creating anything
    code = referrals.normalise(data.get("referral_code"))
    if code:
        owner = Profile.objects.select_related("user").filter(referral_code=code, user__is_active=True).first()
        if not owner:
            raise ValidationError({"referral_code": ["That invite code isn't valid. Check it, or leave it empty."]})
    user = User(username=email, email=email, first_name=name)
    _check_password(data["password"], user)
    with transaction.atomic():
        user.set_password(data["password"])
        user.save()
        if code:
            try:
                referrals.apply(user, code, request, at_signup=True)
            except referrals.ReferralError as e:
                transaction.set_rollback(True)
                raise ValidationError({"referral_code": [str(e)]})
    return _session(request, user, status.HTTP_201_CREATED)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def login(request):
    data = request.data
    _require(data, "email", "password")
    user = find_user_by_email(data["email"])
    if user and not user.has_usable_password():
        raise AuthenticationFailed(
            "This account signs in with Google. Use \"Continue with Google\", or set a password with \"Forgot password\"."
        )
    authed = authenticate(request, username=user.username, password=data["password"]) if user else None
    if not authed:
        raise AuthenticationFailed("Incorrect email or password.")
    return _session(request, authed)


@api_view(["POST"])
def logout(request):
    Token.objects.filter(user=request.user).delete()
    return Response(status=status.HTTP_204_NO_CONTENT)


@api_view(["POST"])
def change_password(request):
    user = request.user
    data = request.data
    _require(data, "new_password")
    if user.has_usable_password():
        if not user.check_password(data.get("current_password") or ""):
            raise ValidationError({"current_password": ["Your current password is incorrect."]})
        if data["new_password"] == data.get("current_password"):
            raise ValidationError({"new_password": ["New password must be different."]})
    _check_password(data["new_password"], user, "new_password")
    user.set_password(data["new_password"])
    user.save()
    # Sign out every other device: issue a fresh token for this one
    Token.objects.filter(user=user).delete()
    return _session(request, user)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([ResetThrottle])
def forgot_password(request):
    _require(request.data, "email")
    user = find_user_by_email(request.data["email"])
    if user and user.is_active:
        code = f"{secrets.randbelow(1_000_000):06d}"
        PasswordResetCode.objects.filter(user=user, used=False).update(used=True)
        reset = PasswordResetCode(
            user=user, expires_at=timezone.now() + timedelta(minutes=settings.PASSWORD_RESET_CODE_MINUTES)
        )
        reset.set_code(code)
        reset.save()
        try:
            send_mail(
                "Your Mana Cinema password reset code",
                f"Hi {user.first_name or 'there'},\n\n"
                f"Your code to reset your Mana Cinema password is: {code}\n\n"
                f"It expires in {settings.PASSWORD_RESET_CODE_MINUTES} minutes. "
                "If you didn't ask for this, you can ignore this email.\n\n— Mana Cinema",
                None,
                [user.email or user.username],
            )
        except Exception:  # don't reveal mail problems (or whether the account exists)
            log.exception("Could not send password reset email")
    # Same answer whether or not the account exists
    return Response({"detail": "If an account exists for this email, a reset code has been sent."})


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def reset_password(request):
    data = request.data
    _require(data, "email", "code", "new_password")
    user = find_user_by_email(data["email"])
    reset = PasswordResetCode.objects.filter(user=user, used=False).order_by("-created_at").first() if user else None
    if not reset or not reset.usable:
        raise ValidationError({"code": ["This code has expired. Request a new one."]})
    if not reset.matches(str(data["code"]).strip()):
        reset.attempts += 1
        reset.save(update_fields=["attempts"])
        raise ValidationError({"code": ["That code isn't right. Check the email and try again."]})
    _check_password(data["new_password"], user, "new_password")
    with transaction.atomic():
        reset.used = True
        reset.save(update_fields=["used"])
        user.set_password(data["new_password"])
        user.save()
        Token.objects.filter(user=user).delete()
    return _session(request, user)


# --- Google ----------------------------------------------------------------------


@api_view(["GET"])
@permission_classes([AllowAny])
def google_start(request):
    app_redirect = request.query_params.get("redirect_uri", "")
    if not google.configured():
        return HttpResponse("Google Sign-In isn't configured on the server.", status=503)
    if not google.app_redirect_allowed(app_redirect):
        return HttpResponse("Invalid redirect_uri.", status=400)
    return HttpResponseRedirect(google.consent_url(request, app_redirect))


@api_view(["GET"])
@permission_classes([AllowAny])
def google_callback(request):
    try:
        app_redirect = google.read_state(request.query_params.get("state", ""))
    except google.GoogleAuthError as e:
        return HttpResponse(str(e), status=400)
    try:
        if request.query_params.get("error"):
            raise google.GoogleAuthError("Google sign-in was cancelled.")
        info = google.exchange_code(request, request.query_params.get("code", ""))
        user = google.user_from_google(info)
    except google.GoogleAuthError as e:
        return AppRedirect(google.with_params(app_redirect, error=str(e)))
    return AppRedirect(google.with_params(app_redirect, ticket=google.make_ticket(user)))


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def google_exchange(request):
    _require(request.data, "ticket")
    try:
        user = google.read_ticket(request.data["ticket"])
    except google.GoogleAuthError as e:
        raise AuthenticationFailed(str(e))
    return _session(request, user)


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([AuthThrottle])
def google_id_token(request):
    _require(request.data, "id_token")
    try:
        info = google.verify_id_token(request.data["id_token"])
        # Don't create a new account on a device that's already at its limit
        devices.ensure_room(request, google.existing_user(info))
        user = google.user_from_google(info)
    except google.GoogleAuthError as e:
        raise AuthenticationFailed(str(e))
    return _session(request, user)


# --- Profile ---------------------------------------------------------------------


@api_view(["GET", "PATCH", "DELETE"])
def me(request):
    user = request.user
    if request.method == "GET":
        return Response(user_payload(user))

    if request.method == "DELETE":
        if user.is_superuser:
            raise ValidationError({"detail": "Admin accounts can't be deleted from the app."})
        log.info("Account %s deleted. Reason: %s", user.pk, request.data.get("reason", ""))
        user.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    data = request.data
    profile, _ = Profile.objects.get_or_create(user=user)
    if "name" in data:
        name = str(data["name"]).strip()
        if len(name) < 2:
            raise ValidationError({"name": ["Name is too short."]})
        user.first_name, user.last_name = name[:150], ""
    if "email" in data:
        email = normalize_email(data["email"])
        if email != normalize_email(user.email):
            other = find_user_by_email(email)
            if other and other.pk != user.pk:
                raise ValidationError({"email": ["Another account already uses this email."]})
            if profile.google_sub:
                raise ValidationError({"email": ["Your email comes from your Google account and can't be changed here."]})
            user.email = user.username = email
    for field, attr, limit in (("phone", "phone", 20), ("city", "city", 80), ("favouriteMovie", "favourite_movie", 120)):
        if field in data:
            setattr(profile, attr, str(data[field] or "").strip()[:limit])
    user.save()
    profile.save()
    return Response(user_payload(user))


@api_view(["GET"])
def leaderboard_view(request):
    period = request.query_params.get("period", "weekly")
    if period not in PERIODS:
        raise ValidationError({"period": [f"Use one of: {', '.join(PERIODS)}"]})
    return Response(leaderboard(period, request.user))


# --- Invites ---------------------------------------------------------------------


@api_view(["GET"])
def referral_summary(request):
    return Response(referrals.summary(request.user))


@api_view(["POST"])
@throttle_classes([AuthThrottle])
def referral_apply(request):
    try:
        referrals.apply(request.user, request.data.get("code"), request)
    except referrals.ReferralError as e:
        raise ValidationError({"code": [str(e)]})
    referrals.maybe_reward(request.user)  # already played enough? pay now
    return Response(referrals.summary(request.user))
