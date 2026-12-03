import re
from datetime import timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from quiz.models import Question
from rewards.models import GiftCard, Redemption
from user.models import CoinTransaction, Referral, move_coins

User = get_user_model()
PW = "Tollywood#2026"


class ApiTest(APITestCase):
    def setUp(self):
        cache.clear()  # reset the per-IP login rate limit between tests
        call_command("seed_content", verbosity=0)
        self.client.defaults["HTTP_X_DEVICE_ID"] = "test-device-0001"  # the app sends one on every request

    def register(self, email="ravi@example.com", name="Ravi Teja", password=PW):
        r = self.client.post("/api/auth/register/", {"name": name, "email": email, "password": password}, format="json")
        if r.status_code == 201:
            self.client.credentials(HTTP_AUTHORIZATION="Token " + r.data["token"])
        return r


class AuthTests(ApiTest):
    def test_register_login_logout(self):
        r = self.register(email="Ravi@Example.com ")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.data["user"]["email"], "ravi@example.com")
        self.assertEqual(self.register().status_code, 400)  # duplicate

        self.client.credentials()
        bad = self.client.post("/api/auth/login/", {"email": "ravi@example.com", "password": "nope"}, format="json")
        self.assertEqual(bad.status_code, 401)
        ok = self.client.post("/api/auth/login/", {"email": "RAVI@example.com", "password": PW}, format="json")
        self.assertEqual(ok.status_code, 200)

        self.client.credentials(HTTP_AUTHORIZATION="Token " + ok.data["token"])
        self.assertEqual(self.client.get("/api/me/").status_code, 200)
        self.assertEqual(self.client.post("/api/auth/logout/").status_code, 204)
        self.assertEqual(self.client.get("/api/me/").status_code, 401)

    def test_weak_password_rejected(self):
        self.assertEqual(self.register(password="12345678").status_code, 400)

    def test_change_password(self):
        old = self.register().data["token"]
        r = self.client.post("/api/auth/password/change/", {"current_password": "wrong", "new_password": "Brand#New2026"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/password/change/", {"current_password": PW, "new_password": "Brand#New2026"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertNotEqual(r.data["token"], old)
        self.assertTrue(User.objects.get().check_password("Brand#New2026"))

    def test_forgot_and_reset_password(self):
        self.register()
        self.client.credentials()
        r = self.client.post("/api/auth/password/forgot/", {"email": "nobody@example.com"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)
        self.client.post("/api/auth/password/forgot/", {"email": "ravi@example.com"}, format="json")
        code = re.search(r"\b(\d{6})\b", mail.outbox[-1].body).group(1)
        wrong = "000000" if code != "000000" else "111111"
        r = self.client.post("/api/auth/password/reset/", {"email": "ravi@example.com", "code": wrong, "new_password": "Reset#Pass2026"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = self.client.post("/api/auth/password/reset/", {"email": "ravi@example.com", "code": code, "new_password": "Reset#Pass2026"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertIn("token", r.data)
        # code is single use
        r = self.client.post("/api/auth/password/reset/", {"email": "ravi@example.com", "code": code, "new_password": "Other#Pass2026"}, format="json")
        self.assertEqual(r.status_code, 400)

    def test_profile_update_and_delete(self):
        self.register()
        r = self.client.patch("/api/me/", {"name": "Ravi T", "city": "Vizag", "favouriteMovie": "Eega", "phone": "9876543210"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.data["name"], r.data["city"], r.data["favouriteMovie"]), ("Ravi T", "Vizag", "Eega"))
        self.assertEqual(self.client.delete("/api/me/", {"reason": "test"}, format="json").status_code, 204)
        self.assertFalse(User.objects.exists())


class GoogleTests(ApiTest):
    INFO = {"sub": "g-123", "email": "priya@gmail.com", "email_verified": True, "name": "Priya Reddy", "aud": "x"}

    def test_redirect_flow_creates_user_and_exchanges_ticket(self):
        r = self.client.get("/api/auth/google/start/", {"redirect_uri": "manacinema://auth/google"})
        self.assertEqual(r.status_code, 302)
        url = urlparse(r["Location"])
        q = parse_qs(url.query)
        self.assertEqual(url.netloc, "accounts.google.com")
        self.assertTrue(q["client_id"][0].startswith("356059584900-"))
        state = q["state"][0]

        with mock.patch("user.google.exchange_code", return_value=self.INFO):
            r = self.client.get("/api/auth/google/callback/", {"code": "abc", "state": state})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith("manacinema://auth/google?ticket="))
        ticket = parse_qs(urlparse(r["Location"]).query)["ticket"][0]

        r = self.client.post("/api/auth/google/exchange/", {"ticket": ticket}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["user"]["name"], "Priya Reddy")
        self.assertFalse(r.data["user"]["hasPassword"])
        # password login is refused with a helpful message
        r = self.client.post("/api/auth/login/", {"email": "priya@gmail.com", "password": "x"}, format="json")
        self.assertIn("Google", str(r.data))

    def test_bad_redirect_rejected(self):
        r = self.client.get("/api/auth/google/start/", {"redirect_uri": "https://evil.example/"})
        self.assertEqual(r.status_code, 400)

    def test_links_existing_email_account(self):
        self.register(email="priya@gmail.com", name="Priya")
        with mock.patch("user.google.verify_id_token", return_value=self.INFO):
            r = self.client.post("/api/auth/google/", {"id_token": "t"}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(r.data["user"]["googleLinked"])


class QuizWalletTests(ApiTest):
    def test_levels_unlock_in_order_and_pay_once(self):
        self.register()
        r = self.client.get("/api/levels/")
        self.assertEqual((r.data["total"], r.data["cleared"], r.data["next"]), (30, 0, 1))
        self.assertNotIn("question", r.data["levels"][1])  # locked level hides the question

        self.assertEqual(self.client.post("/api/levels/2/answer/", {"option": 0}, format="json").status_code, 403)
        r = self.client.post("/api/levels/1/answer/", {"option": 0}, format="json")
        self.assertFalse(r.data["correct"])
        r = self.client.post("/api/levels/1/answer/", {"option": "B"}, format="json")
        self.assertEqual((r.data["correct"], r.data["coinsEarned"], r.data["balance"], r.data["next"]), (True, 10, 10, 2))
        r = self.client.post("/api/levels/1/answer/", {"option": 1}, format="json")  # replay
        self.assertEqual((r.data["correct"], r.data["coinsEarned"]), (True, 0))

        me = self.client.get("/api/me/").data
        self.assertEqual((me["coins"], me["levelsCleared"], me["accuracy"], me["rank"]), (10, 1, 0, 1))

    def test_redeem_hold_and_refund_on_reject(self):
        self.register()
        user = User.objects.get()
        self.assertEqual(self.client.post("/api/redemptions/", {}, format="json").status_code, 400)

        move_coins(user, 2500, CoinTransaction.Kind.BONUS, "Weekly prize")
        r = self.client.post("/api/redemptions/", {}, format="json")
        self.assertEqual((r.status_code, r.data["balance"]), (201, 1000))

        red = Redemption.objects.get()
        red.status, red.reject_reason = Redemption.Status.REJECTED, "Duplicate account."
        red.full_clean()
        red.save()
        red.save()  # saving again must not refund twice
        w = self.client.get("/api/wallet/").data
        self.assertEqual(w["balance"], 2500)
        self.assertEqual(w["requests"][0]["status"], "rejected")
        self.assertIn("refunded", w["requests"][0]["reason"])

    def test_approved_request_shows_gift_card(self):
        self.register()
        user = User.objects.get()
        move_coins(user, 2000, CoinTransaction.Kind.BONUS, "Prize")
        self.client.post("/api/redemptions/", {}, format="json")
        card = GiftCard(brand="phonepe", value_inr=50)
        card.set_secrets("1111 2222 3333 4444", "9999")
        card.save()
        red = Redemption.objects.get()
        red.status, red.gift_card = Redemption.Status.APPROVED, card
        red.full_clean()
        red.save()
        req = self.client.get("/api/redemptions/").data[0]
        self.assertEqual((req["giftCard"]["number"], req["giftCard"]["pin"]), ("1111 2222 3333 4444", "9999"))

    def test_leaderboard_ranks_by_earned_coins(self):
        self.register()
        a = User.objects.get()
        self.client.credentials()
        self.register(email="b@example.com", name="Bhanu")
        b = User.objects.get(email="b@example.com")
        move_coins(a, 300, CoinTransaction.Kind.BONUS, "x")
        move_coins(b, 500, CoinTransaction.Kind.LEVEL, "x")
        move_coins(b, -400, CoinTransaction.Kind.REDEEM, "spent")  # spending doesn't lower rank
        r = self.client.get("/api/leaderboard/", {"period": "daily"})
        self.assertEqual([e["name"] for e in r.data["entries"]], ["Bhanu", "Ravi Teja"])
        self.assertEqual(r.data["me"]["rank"], 1)


class DeviceLimitTests(ApiTest):
    def login(self, email, device, password=PW):
        c = APIClient()
        c.defaults["HTTP_X_DEVICE_ID"] = device
        return c.post("/api/auth/login/", {"email": email, "password": password}, format="json")

    def register_on(self, device, email, name="Player"):
        c = APIClient()
        c.defaults["HTTP_X_DEVICE_ID"] = device
        return c.post("/api/auth/register/", {"name": name, "email": email, "password": PW}, format="json")

    def test_only_three_accounts_per_device(self):
        for i in range(3):
            self.assertEqual(self.register_on("phone-AAAA-1111", f"u{i}@x.com").status_code, 201)
        r = self.register_on("phone-AAAA-1111", "u3@x.com")
        self.assertEqual(r.status_code, 403)
        self.assertIn("3 Mana Cinema accounts", r.data["detail"])
        self.assertFalse(User.objects.filter(email="u3@x.com").exists())  # nothing created
        # the three existing accounts still work there
        self.assertEqual(self.login("u0@x.com", "phone-AAAA-1111").status_code, 200)
        # a 4th account made elsewhere can't sign in on the full phone
        self.assertEqual(self.register_on("phone-BBBB-2222", "u4@x.com").status_code, 201)
        self.assertEqual(self.login("u4@x.com", "phone-AAAA-1111").status_code, 403)
        # admin frees a slot by deleting one account's device row
        from user.models import DeviceLogin

        DeviceLogin.objects.filter(user__email="u2@x.com").delete()
        self.assertEqual(self.login("u4@x.com", "phone-AAAA-1111").status_code, 200)

    def test_missing_device_id_is_refused(self):
        c = APIClient()
        r = c.post("/api/auth/register/", {"name": "X", "email": "x@x.com", "password": PW}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("update", r.data["detail"])

    def test_admins_are_exempt(self):
        for i in range(3):
            self.register_on("phone-CCCC-3333", f"c{i}@x.com")
        User.objects.create_superuser("boss@x.com", "boss@x.com", PW)
        self.assertEqual(self.login("boss@x.com", "phone-CCCC-3333").status_code, 200)

    def test_google_new_account_not_created_on_full_device(self):
        for i in range(3):
            self.register_on("phone-DDDD-4444", f"d{i}@x.com")
        c = APIClient()
        c.defaults["HTTP_X_DEVICE_ID"] = "phone-DDDD-4444"
        info = {"sub": "g-9", "email": "new@gmail.com", "email_verified": True, "name": "New", "aud": "x"}
        with mock.patch("user.google.verify_id_token", return_value=info):
            r = c.post("/api/auth/google/", {"id_token": "t"}, format="json")
        self.assertEqual(r.status_code, 403)
        self.assertFalse(User.objects.filter(email="new@gmail.com").exists())

    def test_device_id_is_stored_hashed(self):
        self.register_on("raw-device-id-xyz", "h@x.com")
        from user.models import Device

        self.assertNotIn("raw-device-id-xyz", Device.objects.get().id_hash)


class ReferralTests(ApiTest):
    def client_on(self, device, token=None):
        c = APIClient()
        c.defaults["HTTP_X_DEVICE_ID"] = device
        if token:
            c.credentials(HTTP_AUTHORIZATION="Token " + token)
        return c

    def signup(self, device, email, name, code=None):
        body = {"name": name, "email": email, "password": PW}
        if code:
            body["referral_code"] = code
        r = self.client_on(device).post("/api/auth/register/", body, format="json")
        return r, (self.client_on(device, r.data["token"]) if r.status_code == 201 else None)

    def clear_levels(self, client, n):
        for level in range(1, n + 1):
            q = Question.objects.get(level=level)
            r = client.post(f"/api/levels/{level}/answer/", {"option": "ABCD".index(q.correct_option)}, format="json")
            self.assertTrue(r.data["correct"])

    def coins(self, email, kind="referral"):
        return list(CoinTransaction.objects.filter(user__email=email, kind=kind).values_list("title", "amount"))

    def test_invite_code_pays_both_after_five_levels_once(self):
        r, ravi = self.signup("phone-ravi-0001", "ravi@x.com", "Ravi")
        code = r.data["user"]["referralCode"]
        self.assertEqual(len(code), 7)
        r, priya = self.signup("phone-priya-0002", "priya@x.com", "Priya", code=code.lower())  # case doesn't matter
        self.assertEqual(r.status_code, 201)
        self.clear_levels(priya, 4)
        self.assertEqual(self.coins("ravi@x.com"), [])  # not yet
        self.assertEqual(ravi.get("/api/referrals/").data["friends"][0]["progress"], 4)
        self.clear_levels_from(priya, 5, 7)
        self.assertEqual(self.coins("ravi@x.com"), [("Referral bonus", 100)])
        self.assertEqual(self.coins("priya@x.com"), [("Welcome bonus", 50)])
        # shows up in the wallet history (transactions)
        hist = ravi.get("/api/wallet/").data["history"]
        self.assertEqual((hist[0]["title"], hist[0]["amount"], hist[0]["kind"]), ("Referral bonus", 100, "referral"))
        self.assertIn("Priya joined with your code", hist[0]["detail"])
        summary = ravi.get("/api/referrals/").data
        self.assertEqual((summary["earned"], summary["friends"][0]["status"]), (100, "rewarded"))

    def clear_levels_from(self, client, start, end):
        for level in range(start, end + 1):
            q = Question.objects.get(level=level)
            client.post(f"/api/levels/{level}/answer/", {"option": "ABCD".index(q.correct_option)}, format="json")

    def test_bad_code_creates_nothing(self):
        r, _ = self.signup("phone-x-0003", "x@x.com", "X", code="NOPE123")
        self.assertEqual(r.status_code, 400)
        self.assertIn("isn't valid", str(r.data))
        self.assertFalse(User.objects.filter(email="x@x.com").exists())

    def test_cannot_use_a_code_from_the_same_device(self):
        r, _ = self.signup("phone-same-0004", "a@x.com", "A")
        r2, _ = self.signup("phone-same-0004", "b@x.com", "B", code=r.data["user"]["referralCode"])
        self.assertEqual(r2.status_code, 400)
        self.assertIn("same device", str(r2.data))

    def test_blocked_if_accounts_later_share_a_device(self):
        r, _ = self.signup("phone-one-0005", "a@x.com", "A")
        _, b = self.signup("phone-two-0006", "b@x.com", "B", code=r.data["user"]["referralCode"])
        # B then signs in on A's phone
        self.client_on("phone-one-0005").post("/api/auth/login/", {"email": "b@x.com", "password": PW}, format="json")
        self.clear_levels(b, 5)
        self.assertEqual(self.coins("a@x.com"), [])
        self.assertEqual(Referral.objects.get().status, "blocked")

    def test_apply_code_later_for_google_players_within_7_days(self):
        r, _ = self.signup("phone-ref-0007", "a@x.com", "A")
        code = r.data["user"]["referralCode"]
        _, b = self.signup("phone-new-0008", "b@x.com", "B")
        self.assertTrue(b.get("/api/referrals/").data["canApplyCode"])
        self.assertEqual(b.post("/api/referrals/apply/", {"code": "SELF"}, format="json").status_code, 400)
        ok = b.post("/api/referrals/apply/", {"code": code}, format="json")
        self.assertEqual((ok.status_code, ok.data["invitedBy"]["name"]), (200, "A"))
        again = b.post("/api/referrals/apply/", {"code": code}, format="json")
        self.assertIn("already used", str(again.data))
        # too late for an older account
        _, c = self.signup("phone-old-0009", "c@x.com", "C")
        User.objects.filter(email="c@x.com").update(date_joined=timezone.now() - timedelta(days=8))
        late = c.post("/api/referrals/apply/", {"code": code}, format="json")
        self.assertIn("within 7 days", str(late.data))

    def test_own_code_rejected(self):
        r, a = self.signup("phone-own-0010", "a@x.com", "A")
        res = a.post("/api/referrals/apply/", {"code": r.data["user"]["referralCode"]}, format="json")
        self.assertIn("own invite code", str(res.data))
