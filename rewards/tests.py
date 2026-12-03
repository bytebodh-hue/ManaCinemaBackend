from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from user.models import CoinTransaction, move_coins

from .models import GiftCard, Redemption

User = get_user_model()


def make_card(brand, value, number, pin):
    card = GiftCard(brand=brand, value_inr=value)
    card.set_secrets(number, pin)
    card.save()
    return card


class GiftCardAssignmentTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("player", password="x")
        self.card = make_card("flipkart", 50, "1111222233334444", "123456")
        self.req = Redemption.objects.create(user=self.user, coins=1500)

    def test_approving_assigns_card(self):
        self.req.gift_card = self.card
        self.req.status = Redemption.Status.APPROVED
        self.req.full_clean()
        self.req.save()
        self.card.refresh_from_db()
        self.assertEqual(self.card.status, GiftCard.Status.ASSIGNED)
        self.assertIsNotNone(self.req.reviewed_at)

    def test_approve_requires_a_card_of_any_brand(self):
        other = make_card("amazon", 20, "9999", "1")
        self.req.status = Redemption.Status.APPROVED
        self.req.gift_card = other
        self.req.full_clean()  # any brand / value the admin chooses
        self.req.gift_card = None
        with self.assertRaises(ValidationError):
            self.req.full_clean()

    def test_card_value_must_be_20_to_80_rupees(self):
        for bad in (19, 81, 100):
            card = GiftCard(brand="phonepe", value_inr=bad)
            card.set_secrets(f"12345{bad}", "1")
            with self.assertRaises(ValidationError):
                card.full_clean()

    def test_other_brand_needs_a_name(self):
        card = GiftCard(brand="other", value_inr=40)
        card.set_secrets("777", "1")
        with self.assertRaises(ValidationError):
            card.full_clean()
        card.brand_name = "Swiggy"
        card.full_clean()
        self.assertEqual(str(card), "Swiggy ₹40 ···777")

    def test_swapping_card_frees_the_old_one(self):
        second = make_card("flipkart", 50, "5555666677778888", "654321")
        self.req.gift_card, self.req.status = self.card, Redemption.Status.APPROVED
        self.req.save()
        self.req.gift_card = second
        self.req.save()
        self.card.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.card.status, GiftCard.Status.AVAILABLE)
        self.assertEqual(second.status, GiftCard.Status.ASSIGNED)

    def test_reject_needs_reason(self):
        self.req.status = Redemption.Status.REJECTED
        with self.assertRaises(ValidationError):
            self.req.full_clean()


@override_settings(ALLOWED_HOSTS=["testserver"])
class GiftCardSecurityTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("admin", "admin@x.com", "pw")
        self.player = User.objects.create_user("p@x.com", "p@x.com", "Pw#123456", first_name="Priya")
        move_coins(self.player, 1500, CoinTransaction.Kind.BONUS, "prize")
        self.api = APIClient()
        self.api.force_authenticate(self.player)
        r = self.api.post("/api/redemptions/", {}, format="json")
        self.assertEqual(r.status_code, 201)  # 1,500 is now enough to redeem
        self.redemption = Redemption.objects.get()
        self.client.force_login(self.admin)

    def change(self, **data):
        base = {"status": "pending", "reject_reason": "", "gift_card": "", "new_card_brand": "", "new_card_brand_name": "",
                "new_card_value": "", "new_card_number": "", "new_card_pin": "", "new_card_expires_on": ""}
        base.update(data)
        return self.client.post(f"/admin/rewards/redemption/{self.redemption.pk}/change/", base)

    def test_admin_approves_by_typing_card_and_it_is_encrypted(self):
        # pending request shows the ₹20–₹80 range until the admin decides
        self.assertEqual(self.api.get("/api/wallet/").data["requests"][0]["value"], "₹20–₹80")
        r = self.change(status="approved", new_card_brand="flipkart", new_card_value=60,
                        new_card_number="7777 8888 9999 0000", new_card_pin="246810", new_card_expires_on="2027-12-31")
        self.assertEqual(r.status_code, 302)
        card = GiftCard.objects.get()
        self.assertEqual((card.brand, card.value_inr, card.last4, card.status), ("flipkart", 60, "0000", "assigned"))
        # nothing readable in the database columns
        raw = GiftCard.objects.values_list("number_encrypted", "pin_encrypted").get()
        self.assertNotIn("7777", raw[0])
        self.assertNotIn("246810", raw[1])
        # the admin never shows it again, the player gets it
        page = self.client.get(f"/admin/rewards/giftcard/{card.pk}/change/").content.decode()
        self.assertNotIn("246810", page)
        self.assertNotIn("7777 8888", page)
        req = self.api.get("/api/wallet/").data["requests"][0]
        self.assertEqual((req["status"], req["giftCard"]["number"], req["giftCard"]["pin"]), ("approved", "7777 8888 9999 0000", "246810"))
        self.assertEqual((req["title"], req["value"], req["brand"]), ("Flipkart Gift Card", "₹60", "flipkart"))
        self.assertEqual(self.api.get("/api/wallet/")["Cache-Control"], "no-store")

    def test_approve_without_card_is_refused(self):
        r = self.change(status="approved")
        self.assertEqual(r.status_code, 200)
        self.redemption.refresh_from_db()
        self.assertEqual(self.redemption.status, "pending")

    def test_duplicate_card_number_refused(self):
        other = GiftCard(brand="flipkart", value_inr=50)
        other.set_secrets("1234-5678-0000-1111", "1")
        other.save()
        r = self.change(status="approved", new_card_brand="flipkart", new_card_value=50, new_card_number="1234 5678 0000 1111", new_card_pin="9")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already been added")

    def test_reject_refunds(self):
        r = self.change(status="rejected", reject_reason="Duplicate account.")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.api.get("/api/wallet/").data["balance"], 1500)

    def test_gift_card_admin_add_and_search_by_full_number(self):
        r = self.client.post("/admin/rewards/giftcard/add/", {"brand": "phonepe", "brand_name": "", "value_inr": 30, "card_number": "5555 6666 7777 8888", "pin": "1357", "expires_on": ""})
        self.assertEqual(r.status_code, 302)
        page = self.client.get("/admin/rewards/giftcard/", {"q": "5555666677778888"})
        self.assertContains(page, "···· 8888")
        self.assertNotContains(page, "1357")

    def test_admin_value_outside_range_and_other_brand_name(self):
        r = self.change(status="approved", new_card_brand="amazon", new_card_value=100, new_card_number="1", new_card_pin="2")
        self.assertEqual(r.status_code, 200)
        r = self.change(status="approved", new_card_brand="other", new_card_value=40, new_card_number="1", new_card_pin="2")
        self.assertContains(r, "Name the gift card")
        r = self.change(status="approved", new_card_brand="other", new_card_brand_name="Swiggy", new_card_value=40, new_card_number="1", new_card_pin="2")
        self.assertEqual(r.status_code, 302)
        req = self.api.get("/api/wallet/").data["requests"][0]
        self.assertEqual((req["title"], req["value"], req["brandName"]), ("Swiggy Gift Card", "₹40", "Swiggy"))

    def test_needs_1500_coins(self):
        poor = User.objects.create_user("q@x.com", "q@x.com", "Pw#123456")
        move_coins(poor, 1499, CoinTransaction.Kind.BONUS, "x")
        api = APIClient()
        api.force_authenticate(poor)
        r = api.post("/api/redemptions/", {}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("1,500", r.data["detail"])


class RekeyTests(TestCase):
    def test_cards_saved_with_old_secret_are_re_encrypted(self):
        from django.core.management import call_command

        from rewards import crypto

        old = "django-insecure-change-me-in-env"
        with self.settings(APP_DATA_KEY=old, GIFT_CARD_ENCRYPTION_KEY=""):
            crypto._fernet.cache_clear()
            card = make_card("flipkart", 50, "1111 2222 3333 4444", "9876")
        with self.settings(APP_DATA_KEY="brand-new-production-data-key", GIFT_CARD_ENCRYPTION_KEY=""):
            crypto._fernet.cache_clear()
            card.refresh_from_db()
            self.assertEqual(card.number, "")  # unreadable before
            call_command("rekey_gift_cards", old_secret=[old], verbosity=0)
            card.refresh_from_db()
            self.assertEqual((card.number, card.pin), ("1111 2222 3333 4444", "9876"))
            self.assertTrue(GiftCard.number_in_use("1111222233334444"))  # hash recomputed with the new key
            call_command("rekey_gift_cards", old_secret=[old], verbosity=0)  # idempotent
            card.refresh_from_db()
            self.assertEqual(card.pin, "9876")
        crypto._fernet.cache_clear()
