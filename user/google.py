"""Google Sign-In.

Flow used by the app (works on Android, iOS and web with the single "web" OAuth
client from the uploaded client-secret JSON):

1. App opens   GET /api/auth/google/start/?redirect_uri=manacinema://auth/google
2. Backend redirects to Google's consent screen.
3. Google redirects to GET /api/auth/google/callback/?code=...&state=...
   The backend swaps the code for tokens using the client secret, verifies the
   ID token and finds or creates the player.
4. Backend redirects to the app deep link with a short-lived one-time `ticket`.
5. App calls POST /api/auth/google/exchange/ {ticket} and gets its API token.

There's also POST /api/auth/google/ {id_token} for native Google Sign-In SDKs.
"""

import secrets
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import IntegrityError, transaction
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from .models import Profile
from .services import normalize_email

User = get_user_model()

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
STATE_SALT = "mana-cinema.google.state"
TICKET_SALT = "mana-cinema.google.ticket"
STATE_MAX_AGE = 10 * 60
TICKET_MAX_AGE = 2 * 60


class GoogleAuthError(Exception):
    pass


def configured():
    return bool(settings.GOOGLE_CLIENT_ID and settings.GOOGLE_CLIENT_SECRET)


def callback_uri(request):
    return settings.GOOGLE_REDIRECT_URI or request.build_absolute_uri("/api/auth/google/callback/")


def app_redirect_allowed(uri):
    return bool(uri) and any(uri.startswith(p) for p in settings.GOOGLE_APP_REDIRECT_PREFIXES)


def consent_url(request, app_redirect):
    state = signing.dumps({"r": app_redirect, "n": secrets.token_urlsafe(8)}, salt=STATE_SALT)
    params = {
        "client_id": settings.GOOGLE_CLIENT_ID,
        "redirect_uri": callback_uri(request),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "select_account",
        "access_type": "online",
    }
    return f"{AUTH_URL}?{urlencode(params)}"


def read_state(state):
    try:
        data = signing.loads(state, salt=STATE_SALT, max_age=STATE_MAX_AGE)
    except signing.BadSignature as e:
        raise GoogleAuthError("Sign-in took too long or was tampered with. Please try again.") from e
    if not app_redirect_allowed(data.get("r")):
        raise GoogleAuthError("Invalid redirect.")
    return data["r"]


def exchange_code(request, code):
    resp = requests.post(
        TOKEN_URL,
        data={
            "code": code,
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": settings.GOOGLE_CLIENT_SECRET,
            "redirect_uri": callback_uri(request),
            "grant_type": "authorization_code",
        },
        timeout=15,
    )
    if resp.status_code != 200:
        raise GoogleAuthError("Google rejected the sign-in. Please try again.")
    token = resp.json().get("id_token")
    if not token:
        raise GoogleAuthError("Google didn't return an ID token.")
    return verify_id_token(token)


def verify_id_token(token):
    audiences = [settings.GOOGLE_CLIENT_ID, *settings.GOOGLE_EXTRA_CLIENT_IDS]
    try:
        info = google_id_token.verify_oauth2_token(token, google_requests.Request())
    except ValueError as e:
        raise GoogleAuthError("Invalid Google token.") from e
    if info.get("aud") not in audiences:
        raise GoogleAuthError("This Google token wasn't issued for Mana Cinema.")
    if not info.get("email") or not info.get("email_verified"):
        raise GoogleAuthError("Your Google account has no verified email address.")
    return info


def existing_user(info):
    """The account this Google identity would sign in to, if there already is one."""
    profile = Profile.objects.select_related("user").filter(google_sub=info["sub"]).first()
    if profile:
        return profile.user
    email = normalize_email(info["email"])
    return User.objects.filter(email__iexact=email).first() or User.objects.filter(username__iexact=email).first()


def user_from_google(info):
    """Find the player by Google ID, else by verified email (linking it), else create one."""
    sub = info["sub"]
    email = normalize_email(info["email"])
    profile = Profile.objects.select_related("user").filter(google_sub=sub).first()
    if profile:
        user = profile.user
    else:
        user = User.objects.filter(email__iexact=email).first() or User.objects.filter(username__iexact=email).first()
        with transaction.atomic():
            if not user:
                try:
                    user = User(username=email, email=email, first_name=(info.get("name") or "")[:150])
                    user.set_unusable_password()
                    user.save()
                except IntegrityError as e:
                    raise GoogleAuthError("An account with this email already exists.") from e
            profile, _ = Profile.objects.get_or_create(user=user)
            profile.google_sub = sub
            if info.get("picture") and not profile.avatar_url:
                profile.avatar_url = info["picture"][:200]
            profile.save()
    if not user.is_active:
        raise GoogleAuthError("This account has been disabled.")
    return user


def make_ticket(user):
    return signing.dumps({"u": user.pk}, salt=TICKET_SALT)


def read_ticket(ticket):
    try:
        data = signing.loads(ticket, salt=TICKET_SALT, max_age=TICKET_MAX_AGE)
    except signing.BadSignature as e:
        raise GoogleAuthError("Sign-in link expired. Please try again.") from e
    user = User.objects.filter(pk=data.get("u"), is_active=True).first()
    if not user:
        raise GoogleAuthError("Account not found.")
    return user


def with_params(uri, **params):
    sep = "&" if "?" in uri else "?"
    return f"{uri}{sep}{urlencode(params)}"
