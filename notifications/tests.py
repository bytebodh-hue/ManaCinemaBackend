from types import SimpleNamespace
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from challenges import services as challenge_services
from rewards.models import GiftCard, Redemption
from user.models import CoinTransaction, move_coins

from . import push
from .models import Broadcast, Notification, PushDevice

User = get_user_model()


class FakeFCM:
    """Stands in for firebase_admin.messaging.send_each_for_multicast."""

    def __init__(self, dead=()):
        self.calls = []
        self.dead = set(dead)

    def __call__(self, message, app=None):
        from firebase_admin import messaging

        self.calls.append(message)
        responses = [
            SimpleNamespace(success=t not in self.dead, exception=messaging.UnregisteredError("gone") if t in self.dead else None)
            for t in message.tokens
        ]
        ok = sum(r.success for r in responses)
        return SimpleNamespace(success_count=ok, failure_count=len(responses) - ok, responses=responses)


@override_settings(PUSH_IN_BACKGROUND=False, ALLOWED_HOSTS=["testserver"])
class PushTests(TestCase):
    def setUp(self):
        self.fcm = FakeFCM(dead={"dead-token"})
        patches = [
            mock.patch("notifications.push._firebase", return_value=object()),
            mock.patch("firebase_admin.messaging.send_each_for_multicast", self.fcm),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.ravi = User.objects.create_user("ravi@x.com", "ravi@x.com", "Pw#123456", first_name="Ravi")
        self.priya = User.objects.create_user("priya@x.com", "priya@x.com", "Pw#123456", first_name="Priya")
        self.api = APIClient()
        self.api.force_authenticate(self.ravi)

    def register(self, client, token, platform="android"):
        return client.post("/api/notifications/devices/", {"token": token, "platform": platform, "app_version": "1.0.0"}, format="json")

    def test_register_unregister_and_token_moves_between_accounts(self):
        self.assertEqual(self.register(self.api, "tok-1").status_code, 200)
        self.assertEqual(PushDevice.objects.get().user, self.ravi)
        other = APIClient()
        other.force_authenticate(self.priya)
        self.register(other, "tok-1")  # same phone, now signed in as Priya
        self.assertEqual(PushDevice.objects.get().user, self.priya)
        self.assertEqual(other.delete("/api/notifications/devices/", {"token": "tok-1"}, format="json").status_code, 204)
        self.assertFalse(PushDevice.objects.exists())

    def test_inbox_and_mark_read(self):
        with self.captureOnCommitCallbacks(execute=True):
            push.notify_user(self.ravi, "One", "first")
            push.notify_user(self.ravi, "Two", "second", route="/wallet")
        data = self.api.get("/api/notifications/").data
        self.assertEqual((data["unread"], [i["title"] for i in data["items"]]), (2, ["Two", "One"]))
        self.assertEqual(data["items"][0]["route"], "/wallet")
        r = self.api.post("/api/notifications/read/", {"ids": [data["items"][0]["id"]]}, format="json")
        self.assertEqual(r.data["unread"], 1)
        r = self.api.post("/api/notifications/read/", {"all": True}, format="json")
        self.assertEqual(r.data["unread"], 0)

    def test_push_reaches_tokens_and_dead_tokens_are_switched_off(self):
        self.register(self.api, "good-token")
        self.register(self.api, "dead-token")
        with self.captureOnCommitCallbacks(execute=True):
            push.notify_user(self.ravi, "Hello", "World", route="/wallet")
        msg = self.fcm.calls[-1]
        self.assertEqual(sorted(msg.tokens), ["dead-token", "good-token"])
        self.assertEqual((msg.notification.title, msg.data["route"]), ("Hello", "/wallet"))
        self.assertFalse(PushDevice.objects.get(token="dead-token").is_active)
        self.assertTrue(PushDevice.objects.get(token="good-token").is_active)

    def test_redemption_decisions_notify_the_player(self):
        self.register(self.api, "ravi-phone")
        move_coins(self.ravi, 3000, CoinTransaction.Kind.BONUS, "x")
        self.api.post("/api/redemptions/", {}, format="json")
        self.api.post("/api/redemptions/", {}, format="json")
        first, second = Redemption.objects.order_by("pk")
        card = GiftCard(brand="flipkart", value_inr=60)
        card.set_secrets("1234", "9")
        card.save()
        with self.captureOnCommitCallbacks(execute=True):
            first.status, first.gift_card = Redemption.Status.APPROVED, card
            first.save()
            second.status, second.reject_reason = Redemption.Status.REJECTED, "Duplicate account."
            second.save()
        titles = list(Notification.objects.filter(user=self.ravi).values_list("title", "body"))
        self.assertIn(("Your gift card is ready 🎁", "Your ₹60 Flipkart gift card was approved. Open Wallet to copy the code."), titles)
        self.assertTrue(any(t == "Redemption not approved" and "1,500 coins are back" in b for t, b in titles))
        self.assertEqual(len(self.fcm.calls), 2)
        # saving again doesn't notify twice
        with self.captureOnCommitCallbacks(execute=True):
            first.save()
        self.assertEqual(Notification.objects.filter(user=self.ravi).count(), 2)

    def test_challenge_announcement_once_and_prize_notification(self):
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo

        call_command("seed_content", verbosity=0)
        ist = ZoneInfo("Asia/Kolkata")
        day = datetime(2026, 12, 3, tzinfo=ist).date()
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 12, 3, 0, 0, 5, tzinfo=ist)):
            with self.captureOnCommitCallbacks(execute=True):
                challenge_services.keep_current()
                challenge_services.keep_current()  # second call: nothing new to announce
        live = Notification.objects.filter(kind="challenge")
        self.assertEqual(live.count(), 2)  # one per player, once
        self.assertIn("before 11:59 PM IST", live.first().body)
        # Ravi plays and wins
        from challenges.models import DailyChallenge

        ch = DailyChallenge.objects.get(date=day, slot=1)
        ch.entries.create(user=self.ravi, score=7, time_ms=9000, current_index=10, question_ids=[1], served_at=ch.starts_at, finished_at=ch.starts_at + timedelta(minutes=2))
        with mock.patch("django.utils.timezone.now", return_value=datetime(2026, 12, 3, 23, 59, 30, tzinfo=ist)):
            with self.captureOnCommitCallbacks(execute=True):
                challenge_services.award_due()
        prize = Notification.objects.get(user=self.ravi, kind="prize")
        self.assertEqual(prize.title, "You won 200 coins! 🏆")
        self.assertIn(f"challenge={ch.pk}", prize.route)

    def test_admin_broadcast_test_send_and_send_to_players(self):
        admin_user = User.objects.create_superuser("admin", "a@x.com", "pw")
        self.client.force_login(admin_user)
        self.register(self.api, "ravi-phone")
        form = {"title": "Weekend special", "body": "Double coins all weekend!", "route": "/home", "audience": "all", "test_token": "my-test-token"}
        r = self.client.post("/admin/notifications/broadcast/add/", {**form, "_send_test": "1"})
        self.assertEqual(r.status_code, 302)
        b = Broadcast.objects.get()
        self.assertEqual(self.fcm.calls[-1].tokens, ["my-test-token"])
        self.assertTrue(self.fcm.calls[-1].notification.title.startswith("[Test]"))
        self.assertEqual(b.status, "draft")
        self.assertEqual(Notification.objects.count(), 0)  # tests reach no players
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(f"/admin/notifications/broadcast/{b.pk}/change/", {**form, "test_token": "", "_send_now": "1"})
        b.refresh_from_db()
        self.assertEqual((b.status, b.recipients, b.pushes_sent), ("sent", 2, 1))  # 2 players, 1 has a phone
        self.assertEqual(set(Notification.objects.values_list("user__email", flat=True)), {"ravi@x.com", "priya@x.com"})
        # sending again is a no-op
        self.client.post(f"/admin/notifications/broadcast/{b.pk}/change/", {**form, "_send_now": "1"})
        self.assertEqual(Notification.objects.count(), 2)
        for url in ["/admin/notifications/broadcast/", f"/admin/notifications/broadcast/{b.pk}/change/",
                    "/admin/notifications/pushdevice/", "/admin/notifications/notification/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_selected_audience(self):
        b = Broadcast.objects.create(title="Hi Priya", body="Just you", audience="selected")
        b.users.add(self.priya)
        from . import broadcasts

        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(broadcasts.send(b), 1)
        self.assertEqual(list(Notification.objects.values_list("user__email", flat=True)), ["priya@x.com"])

    def test_test_command(self):
        call_command("send_test_push", token="cli-token", verbosity=0)
        self.assertEqual(self.fcm.calls[-1].tokens, ["cli-token"])


class NotConfiguredTests(TestCase):
    def test_inbox_still_works_and_command_explains(self):
        u = User.objects.create_user("x@x.com", "x@x.com", "Pw#123456")
        with self.captureOnCommitCallbacks(execute=True):
            push.notify_user(u, "Hi", "there")
        self.assertEqual(Notification.objects.count(), 1)
        with self.assertRaisesMessage(CommandError, "FIREBASE_CREDENTIALS_FILE"):
            call_command("send_test_push", token="t")
