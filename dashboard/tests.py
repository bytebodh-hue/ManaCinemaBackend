from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from quiz.models import LevelAttempt, Question
from user.models import CoinTransaction, Profile, Referral, move_coins

from . import stats

User = get_user_model()


class DashboardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_superuser("boss", "boss@x.com", "pw12345!")
        self.p1 = User.objects.create_user("a@x.com", "a@x.com", "pw12345!")
        self.p2 = User.objects.create_user("b@x.com", "b@x.com", "pw12345!")
        q = Question.objects.create(level=1, movie="M", text="Q?", option_a="a", option_b="b", option_c="c",
                                    option_d="d", correct_option="A")
        LevelAttempt.objects.create(user=self.p1, question=q, cleared_at=timezone.now(), coins_awarded=10)
        move_coins(self.p1, 10, CoinTransaction.Kind.LEVEL, "Level 1 cleared")
        old = move_coins(self.p2, 7, CoinTransaction.Kind.BONUS, "Prize")
        CoinTransaction.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=2))
        Referral.objects.create(referrer=self.p1, referee=self.p2, code_used="X", status="rewarded",
                                rewarded_at=timezone.now())
        self.client.force_login(self.boss)

    def test_pages_render(self):
        for url in ("/admin/", "/admin/analytics/", "/admin/analytics/?days=90", "/admin/referrals-dashboard/",
                    f"/admin/players/{self.p1.pk}/coins/", f"/admin/auth/user/{self.p1.pk}/change/",
                    "/admin/user/cointransaction/"):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_days_are_ist_days(self):
        o = stats.overview(7)
        self.assertEqual(o["charts"]["earned"]["Levels"][-1], 10)
        self.assertEqual(o["charts"]["earned"]["Challenge prizes & bonuses"][-3], 7)
        self.assertEqual(o["charts"]["active"][-1], 1)

    def test_players_cannot_open_dashboard(self):
        self.client.force_login(self.p1)
        self.assertEqual(self.client.get("/admin/analytics/").status_code, 302)
        self.assertEqual(self.client.post(f"/admin/players/{self.p2.pk}/coins/",
                                          {"action": "add", "amount": 999, "reason": "x"}).status_code, 302)
        self.assertEqual(Profile.objects.get(user=self.p2).coins, 7)

    def test_adjust_coins(self):
        url = f"/admin/players/{self.p1.pk}/coins/"
        self.client.post(url, {"action": "add", "amount": 40, "reason": "Sorry"})
        self.assertEqual(Profile.objects.get(user=self.p1).coins, 50)
        r = self.client.post(url, {"action": "remove", "amount": 500, "reason": "x"})
        self.assertContains(r, "below 0")
        self.client.post(url, {"action": "set", "amount": 1500, "reason": "Fix"})
        self.assertEqual(Profile.objects.get(user=self.p1).coins, 1500)
        adj = CoinTransaction.objects.filter(user=self.p1, kind=CoinTransaction.Kind.ADJUST)
        self.assertEqual(sorted(adj.values_list("amount", flat=True)), [40, 1450])
        self.assertTrue(all(d.startswith("By boss") for d in adj.values_list("detail", flat=True)))
        # Admin adjustments never count towards leaderboards
        self.assertNotIn(CoinTransaction.Kind.ADJUST, CoinTransaction.EARNING_KINDS)


class QuestionActivationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(User.objects.create_superuser("boss", "boss@x.com", "pw12345!"))
        for i in range(1, 4):
            Question.objects.create(level=i, movie="M", text=f"Q{i}?", option_a="a", option_b="b", option_c="c",
                                    option_d="d", correct_option="A", is_active=False)

    def test_bulk_activate_and_deactivate(self):
        ids = list(Question.objects.values_list("pk", flat=True))
        r = self.client.get("/admin/quiz/question/?is_active__exact=0")
        self.assertContains(r, "Make selected questions active")
        r = self.client.post("/admin/quiz/question/?is_active__exact=0",
                             {"action": "make_active", "_selected_action": ids[:2]}, follow=True)
        self.assertContains(r, "2 questions made active")
        self.assertEqual(Question.objects.filter(is_active=True).count(), 2)
        self.client.post("/admin/quiz/question/", {"action": "make_inactive", "_selected_action": ids})
        self.assertEqual(Question.objects.filter(is_active=True).count(), 0)


class PaginationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(User.objects.create_superuser("boss", "boss@x.com", "pw12345!"))
        Question.objects.bulk_create(
            Question(level=i, movie="M", text=f"Q{i}?", option_a="a", option_b="b", option_c="c", option_d="d",
                     correct_option="A") for i in range(1, 61)
        )

    def test_per_page_choice_is_remembered(self):
        r = self.client.get("/admin/quiz/question/?per_page=25")
        self.assertContains(r, "Showing <b>1–25</b> of <b>60</b>")
        r = self.client.get("/admin/quiz/question/?p=2")  # choice kept in the session
        self.assertContains(r, "Showing <b>26–50</b> of <b>60</b>")
        self.assertContains(r, "Next ›")
        r = self.client.get("/admin/quiz/question/?per_page=100&is_active__exact=1")
        self.assertContains(r, "Showing <b>1–60</b> of <b>60</b>")
        self.assertNotContains(r, "?e=1")

    def test_bad_per_page_ignored(self):
        r = self.client.get("/admin/quiz/question/?per_page=7")
        self.assertEqual(r.status_code, 200)

    def test_branding_and_dashboard_pages(self):
        r = self.client.get("/admin/")
        self.assertContains(r, "dashboard/admin.css")
        self.assertContains(r, "Mana Cinema")
        self.assertEqual(self.client.get("/admin/referrals-dashboard/?tp=2&rp=99").status_code, 200)
