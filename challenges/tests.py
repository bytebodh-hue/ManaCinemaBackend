from datetime import date, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from user.models import CoinTransaction

from . import services
from quiz.models import Question

from .models import ChallengeEntry, DailyChallenge

User = get_user_model()
IST = ZoneInfo("Asia/Kolkata")


def at(day, hh, mm=0, ss=0):
    return datetime(day.year, day.month, day.day, hh, mm, ss, tzinfo=IST)


class Clock:
    """Freeze timezone.now() everywhere the challenge code reads it."""

    def __init__(self, when):
        self.when = when
        self.patches = [mock.patch("django.utils.timezone.now", side_effect=lambda: self.when)]

    def __enter__(self):
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self.patches:
            p.stop()

    def tick(self, **kw):
        self.when += timedelta(**kw)


DAY = date(2026, 12, 3)


def shown_index_of_answer(q):
    """Where the correct answer sits in this player's shuffled options."""
    level_q = Question.objects.get(pk=q["id"])
    return q["options"].index(level_q.options["ABCD".index(level_q.correct_option)])


@override_settings(ALLOWED_HOSTS=["testserver"], DAILY_CHALLENGE_START="00:00", DAILY_CHALLENGE_END="12:00")
class ChallengeTestBase(TestCase):
    def setUp(self):
        call_command("seed_content", verbosity=0)  # 30 levels + the 2 templates
        self.players = [User.objects.create_user(f"p{i}@x.com", f"p{i}@x.com", "Pw#123456", first_name=f"P{i}") for i in range(4)]

    def api(self, user):
        c = APIClient()
        c.force_authenticate(user)
        return c

    def play(self, client, ch_id, clock, correct=10, seconds=2):
        r = client.post(f"/api/challenges/{ch_id}/start/")
        self.assertEqual(r.status_code, 200, r.data)
        q = r.data["question"]
        for i in range(q["total"]):
            right = shown_index_of_answer(q)
            clock.tick(seconds=seconds)
            r = client.post(f"/api/challenges/{ch_id}/answer/", {"question_id": q["id"], "option": right if i < correct else (right + 1) % 4}, format="json")
            self.assertEqual(r.status_code, 200, r.data)
            if r.data["finished"]:
                return r.data
            q = r.data["question"]
        return r.data



@override_settings(ALLOWED_HOSTS=["testserver"], DAILY_CHALLENGE_START="00:00", DAILY_CHALLENGE_END="12:00")
class DailyChallengeTests(ChallengeTestBase):
    def test_two_challenges_created_at_midnight_ist_closing_at_noon(self):
        with Clock(at(DAY, 0, 0, 5)):
            data = self.api(self.players[0]).get("/api/challenges/").data
        cards = data["challenges"]
        self.assertEqual(len(cards), 2)
        self.assertEqual({c["title"] for c in cards}, {"Blockbuster Blitz", "Star Spotter"})
        ch = DailyChallenge.objects.get(slot=1)
        self.assertEqual((ch.date, timezone.localtime(ch.starts_at, IST).hour, timezone.localtime(ch.ends_at, IST).hour), (DAY, 0, 12))
        self.assertEqual(ch.prizes, [200, 150, 100])
        self.assertEqual(cards[0]["questions"], 10)

    def test_play_rank_and_prizes_paid_once_after_noon(self):
        with Clock(at(DAY, 9)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            # P0: 10/10 slow, P1: 10/10 fast (wins tie on time), P2: 8/10, P3: 5/10
            self.play(self.api(self.players[0]), ch.pk, clock, correct=10, seconds=5)
            res = self.play(self.api(self.players[1]), ch.pk, clock, correct=10, seconds=2)
            self.assertEqual((res["score"], res["rank"]), (10, 1))
            self.play(self.api(self.players[2]), ch.pk, clock, correct=8)
            self.play(self.api(self.players[3]), ch.pk, clock, correct=5)
            # one attempt only
            again = self.api(self.players[1]).post(f"/api/challenges/{ch.pk}/start/")
            self.assertEqual(again.status_code, 400)

            clock.when = at(DAY, 12, 0, 1)  # closed
            self.api(self.players[0]).get("/api/challenges/")
            self.api(self.players[0]).get("/api/challenges/")  # second call must not pay twice
        prizes = {
            u.first_name: sum(CoinTransaction.objects.filter(user=u, kind="bonus").values_list("amount", flat=True))
            for u in self.players
        }
        self.assertEqual(prizes, {"P1": 200, "P0": 150, "P2": 100, "P3": 0})
        with Clock(at(DAY, 13)):
            r = self.api(self.players[3]).get(f"/api/challenges/{ch.pk}/results/").data
        self.assertTrue(r["final"])
        self.assertEqual([e["name"] for e in r["entries"]], ["P1", "P0", "P2", "P3"])
        self.assertEqual(r["me"]["rank"], 4)

    def test_late_answer_is_wrong_and_closed_challenge_cannot_start(self):
        with Clock(at(DAY, 11, 59, 50)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            c = self.api(self.players[0])
            q = c.post(f"/api/challenges/{ch.pk}/start/").data["question"]
            right = shown_index_of_answer(q)
            clock.tick(seconds=ch.seconds_per_question + services.GRACE_SECONDS + 1)
            r = c.post(f"/api/challenges/{ch.pk}/answer/", {"question_id": q["id"], "option": right}, format="json").data
            self.assertEqual((r["correct"], r["late"]), (False, True))
            clock.when = at(DAY, 12, 5)
            r = self.api(self.players[1]).post(f"/api/challenges/{ch.pk}/start/")
            self.assertEqual(r.status_code, 400)

    def test_resume_counts_expired_questions_as_wrong(self):
        with Clock(at(DAY, 8)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=2)
            c = self.api(self.players[0])
            first = c.post(f"/api/challenges/{ch.pk}/start/").data["question"]
            clock.tick(seconds=40)  # app closed for two question timers
            resumed = c.post(f"/api/challenges/{ch.pk}/start/").data["question"]
        self.assertEqual(resumed["index"], 2)
        self.assertNotEqual(resumed["id"], first["id"])
        self.assertEqual(ChallengeEntry.objects.get().score, 0)

    def test_admin_can_edit_a_day_and_pages_load(self):
        admin = User.objects.create_superuser("admin", "a@x.com", "pw")
        self.client.force_login(admin)
        with Clock(at(DAY, 1)):
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            for url in ["/admin/challenges/dailychallenge/", f"/admin/challenges/dailychallenge/{ch.pk}/change/",
                        "/admin/challenges/challengetemplate/",
                        "/admin/challenges/challengeentry/"]:
                self.assertEqual(self.client.get(url).status_code, 200, url)
            ch.title, ch.ends_at, ch.prize_first = "Mega Monday", at(DAY, 23, 59), 500
            ch.full_clean()
            ch.save()
            card = next(c for c in self.api(self.players[0]).get("/api/challenges/").data["challenges"] if c["id"] == ch.pk)
        self.assertEqual((card["title"], card["prizes"][0]), ("Mega Monday", 500))
        self.assertTrue(card["endsAt"].startswith("2026-12-03T23:59:00+05:30"))

    def test_cron_command(self):
        with Clock(at(DAY, 0, 1)):
            call_command("daily_challenges", verbosity=0)
        self.assertEqual(DailyChallenge.objects.filter(date=DAY).count(), 2)


@override_settings(ALLOWED_HOSTS=["testserver"], DAILY_CHALLENGE_START="00:00", DAILY_CHALLENGE_END="12:00")
class RankingAndRandomTests(ChallengeTestBase):
    def test_more_correct_beats_faster_and_equal_score_goes_to_less_time(self):
        with Clock(at(DAY, 9)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            self.play(self.api(self.players[0]), ch.pk, clock, correct=9, seconds=1)   # fastest, 9 right
            self.play(self.api(self.players[1]), ch.pk, clock, correct=10, seconds=8)  # slowest, 10 right
            self.play(self.api(self.players[2]), ch.pk, clock, correct=9, seconds=4)   # 9 right, slower than P0
            r = self.api(self.players[0]).get(f"/api/challenges/{ch.pk}/results/").data
        self.assertEqual([(e["name"], e["score"]) for e in r["entries"]], [("P1", 10), ("P0", 9), ("P2", 9)])
        self.assertLess(r["entries"][1]["timeMs"], r["entries"][2]["timeMs"])

    def test_draws_are_random_from_all_levels(self):
        seen, sequences = set(), set()
        for _ in range(25):
            ids, orders = services.draw_for_player(10)
            self.assertEqual(len(set(ids)), 10)
            self.assertTrue(all(sorted(o) == [0, 1, 2, 3] for o in orders))
            seen.update(ids)
            sequences.add(tuple(ids))
        self.assertEqual(len(seen), Question.objects.count())  # every level can come up
        self.assertGreater(len(sequences), 20)

    def test_each_player_gets_own_questions_order_and_option_order(self):
        with Clock(at(DAY, 9)):
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            firsts = [self.api(p).post(f"/api/challenges/{ch.pk}/start/").data["question"] for p in self.players]
        entries = list(ChallengeEntry.objects.filter(challenge=ch))
        sequences = {tuple(e.question_ids) for e in entries}
        self.assertEqual(len(sequences), len(self.players))  # nobody shares a question list
        # options are shuffled per player: across 4 players x 10 questions, not all in A-D order
        self.assertTrue(any(o != [0, 1, 2, 3] for e in entries for o in e.option_orders))
        # the shown options are this player's order of the real options
        for entry in entries:
            q = Question.objects.get(pk=entry.question_ids[0])
            self.assertEqual(sorted(q.options), sorted([q.options[k] for k in entry.option_orders[0]]))
        self.assertEqual({f["total"] for f in firsts}, {10})

    def test_shuffled_options_are_scored_by_meaning_not_position(self):
        with Clock(at(DAY, 9)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            c = self.api(self.players[0])
            q = c.post(f"/api/challenges/{ch.pk}/start/").data["question"]
            entry = ChallengeEntry.objects.get()
            entry.option_orders[0] = [3, 2, 1, 0]  # force a reversed order for the first question
            entry.save()
            q = c.post(f"/api/challenges/{ch.pk}/start/").data["question"]  # resume shows the new order
            real = Question.objects.get(pk=q["id"])
            self.assertEqual(q["options"], list(reversed(real.options)))
            clock.tick(seconds=2)
            shown = 3 - "ABCD".index(real.correct_option)
            r = c.post(f"/api/challenges/{ch.pk}/answer/", {"question_id": q["id"], "option": shown}, format="json").data
        self.assertTrue(r["correct"])

    def test_same_player_gets_no_repeats_across_todays_two_challenges(self):
        with Clock(at(DAY, 9)):
            services.ensure_day(DAY)
            c = self.api(self.players[0])
            for ch in DailyChallenge.objects.filter(date=DAY):
                c.post(f"/api/challenges/{ch.pk}/start/")
        a, b = (set(e.question_ids) for e in ChallengeEntry.objects.filter(user=self.players[0]))
        self.assertFalse(a & b)

    def test_history_lists_each_challenge_for_its_own_board(self):
        with Clock(at(DAY, 9)):
            services.ensure_day(DAY - timedelta(days=1))
            services.ensure_day(DAY)
            data = self.api(self.players[0]).get("/api/challenges/history/").data
        self.assertEqual([(c["date"], c["title"]) for c in data][:2], [(str(DAY), "Blockbuster Blitz"), (str(DAY), "Star Spotter")])
        self.assertEqual(len(data), 4)
        self.assertEqual({c["status"] for c in data if c["date"] == str(DAY - timedelta(days=1))}, {"ended"})

    def test_hidden_levels_are_never_drawn(self):
        Question.objects.filter(level__gt=12).update(is_active=False)
        for _ in range(10):
            ids, _ = services.draw_for_player(10)
            self.assertTrue(all(q.level <= 12 for q in Question.objects.filter(pk__in=ids)))


@override_settings(ALLOWED_HOSTS=["testserver"], DAILY_CHALLENGE_START="00:00", DAILY_CHALLENGE_END="23:59")
class PrizeDistributionTests(ChallengeTestBase):
    def bonus(self, user):
        return sum(CoinTransaction.objects.filter(user=user, kind="bonus").values_list("amount", flat=True))

    def test_runs_all_day_and_pays_nothing_until_it_ends(self):
        with Clock(at(DAY, 0, 0, 1)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            self.assertEqual(
                (timezone.localtime(ch.starts_at, IST).strftime("%H:%M"), timezone.localtime(ch.ends_at, IST).strftime("%H:%M")),
                ("00:00", "23:59"),
            )
            clock.when = at(DAY, 20)
            self.play(self.api(self.players[0]), ch.pk, clock, correct=10)
            clock.when = at(DAY, 23, 58)
            data = self.api(self.players[1]).get(f"/api/challenges/{ch.pk}/results/").data
            self.assertFalse(data["final"])  # leaderboard only
            self.assertEqual(data["entries"][0]["name"], "P0")
            self.assertEqual(self.bonus(self.players[0]), 0)
            # automatic payout at 11:59 PM
            clock.when = at(DAY, 23, 59, 1)
            services.award_due()
        self.assertEqual(self.bonus(self.players[0]), 200)

    def test_admin_distribute_closes_early_pays_once_and_blocks_more_play(self):
        admin_user = User.objects.create_superuser("admin", "a@x.com", "pw")
        self.client.force_login(admin_user)
        with Clock(at(DAY, 10)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=1)
            self.play(self.api(self.players[0]), ch.pk, clock, correct=9)
            # P1 is midway through when the admin distributes
            c1 = self.api(self.players[1])
            q = c1.post(f"/api/challenges/{ch.pk}/start/").data["question"]
            clock.tick(seconds=2)
            r = self.client.post(
                "/admin/challenges/dailychallenge/", {"action": "distribute_prizes", "_selected_action": [ch.pk]}
            )
            self.assertEqual(r.status_code, 302)
            ch.refresh_from_db()
            self.assertIsNotNone(ch.prizes_awarded_at)
            self.assertEqual(ch.ends_at, clock.when)  # closed at the moment of distribution
            self.assertEqual(self.bonus(self.players[0]), 200)
            # P1's late answer and new players are refused; nothing changes after payout
            late = c1.post(f"/api/challenges/{ch.pk}/answer/", {"question_id": q["id"], "option": 0}, format="json")
            self.assertEqual(late.status_code, 400)
            self.assertEqual(self.api(self.players[2]).post(f"/api/challenges/{ch.pk}/start/").status_code, 400)
            # second click / the 11:59 PM run don't pay again
            self.assertEqual(services.distribute_now(ch), "already paid")
            clock.when = at(DAY, 23, 59, 30)
            services.award_due()
        self.assertEqual(self.bonus(self.players[0]), 200)
        self.assertTrue(self.api(self.players[0]).get(f"/api/challenges/{ch.pk}/results/").data["final"])

    def test_change_page_button_and_upcoming_is_left_alone(self):
        admin_user = User.objects.create_superuser("admin", "a@x.com", "pw")
        self.client.force_login(admin_user)
        with Clock(at(DAY, 9)) as clock:
            services.ensure_day(DAY)
            ch = DailyChallenge.objects.get(slot=2)
            self.play(self.api(self.players[3]), ch.pk, clock, correct=5)
            page = self.client.get(f"/admin/challenges/dailychallenge/{ch.pk}/change/")
            self.assertContains(page, "Distribute prizes now")
            self.assertContains(self.client.get("/admin/challenges/dailychallenge/"), "Live (leaderboard only)")
            self.assertEqual(services.distribute_now(ch), "paid")
            page = self.client.get(f"/admin/challenges/dailychallenge/{ch.pk}/change/")
            self.assertNotContains(page, 'name="_distribute_prizes"')
            # tomorrow's challenge hasn't started: can't distribute
            services.ensure_day(DAY + timedelta(days=1))
            tomorrow = DailyChallenge.objects.get(date=DAY + timedelta(days=1), slot=1)
            self.assertEqual(services.distribute_now(tomorrow), "not started yet")
        self.assertEqual(self.bonus(self.players[3]), 200)
