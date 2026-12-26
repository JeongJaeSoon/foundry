"""0.1.199: prefs `days_off` lists the owner's dates that count as a weekend for schedules, reminders and card batches. The
default (an empty list) changes nothing. 2026-11-18 is a Wednesday."""

import json
import os
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_0125 as t25

sys.path.insert(0, tf.SCRIPTS)
import cards  # noqa: E402
import factory  # noqa: E402
import foundrylib as cl  # noqa: E402
import intake  # noqa: E402
import prefs  # noqa: E402
import report  # noqa: E402
import watchers  # noqa: E402

CONF = {"batch": True, "times": ["11:00", "16:00"], "days": [1, 2, 3, 4, 5]}


def at(text):
    return cl.parse_ts(text + ":00+09:00")


def P(off, schedules=()):
    p = prefs.merge(prefs.defaults(), {"timezone": "Asia/Tokyo", "days_off": off})
    return p | ({"schedules": list(schedules)} if schedules else {})


class Dates(unittest.TestCase):
    def test_a_date_or_a_range_and_nothing_else(self):
        self.assertEqual(prefs.validate({"days_off": ["2026-11-19", "2026-12-29..2027-01-03"]}), [])
        for bad in ("2026-02-30", "11/19", "2026-11-20..2026-11-19", "2026-11-19..", 20261119, None):
            self.assertTrue(prefs.validate({"days_off": [bad]}), bad)
        self.assertTrue(prefs.validate({"days_off": "2026-11-19"}))

    def test_the_default_is_no_day_off(self):
        self.assertEqual(prefs.defaults()["days_off"], [])
        self.assertEqual(prefs.days_off(P([])), [])

    def test_a_workday(self):
        p = P(["2026-11-19..2026-11-20"])
        got = [prefs.is_workday(at(f"2026-11-{d}T10:00"), p) for d in range(18, 24)]
        self.assertEqual(got, [True, False, False, False, False, True])  # Wed; off Thu, Fri; Sat, Sun; Mon


class Clocks(unittest.TestCase):
    def test_business_hours_skip_a_day_off(self):
        a, b = at("2026-11-18T10:00"), at("2026-11-20T10:00")
        self.assertEqual(factory.business_hours(a, b, cl.JST, []), 48)
        self.assertEqual(factory.business_hours(a, b, cl.JST, prefs.days_off(P(["2026-11-19"]))), 24)

    def test_cards_wait_for_the_next_day_that_is_not_off(self):
        off = prefs.days_off(P(["2026-11-18..2026-12-18"]))  # longer than any week of card days
        self.assertEqual(cl.iso(cards.next_slot(at("2026-11-18T10:00"), CONF, cl.JST, off)), "2026-12-21T11:00:00+09:00")
        self.assertEqual(cl.iso(cards.next_slot(at("2026-11-18T10:00"), CONF, cl.JST)), "2026-11-18T11:00:00+09:00")

    def test_an_urgent_card_is_still_asked_on_a_day_off(self):
        c = {"opened": "2026-11-18T10:00:00+09:00", "urgent": "incident"}
        self.assertTrue(cards.timing({"units": {}}, c, P(["2026-11-18"]), at("2026-11-18T10:01"))["due"])

    def test_a_reminder_is_sent_on_the_next_workday(self):
        self.assertEqual(report._send_at(P(["2026-11-19"]), at("2026-11-18T10:00"), "09:00"), "2026-11-20T09:00+09:00")
        self.assertEqual(report._send_at(P([]), at("2026-11-18T10:00"), "09:00"), "2026-11-19T09:00+09:00")


WEEKDAY = {"name": "scan", "cron": "15 9-19 * * 1-5", "run": "foundry intake scan"}
EARLY = {"name": "early", "cron": "10 0 * * 1,2,3,4,5", "run": "foundry report kaizen"}  # its cron fires the evening before
DAILY = {"name": "handover", "cron": "0 8 * * *", "run": "foundry report handover"}


class Schedules(unittest.TestCase):
    def rests(self, s, t, off):
        return watchers.rests_today(watchers.cron_prompt(s), at(t), P(off, [WEEKDAY, EARLY, DAILY]))

    def test_a_weekday_schedule_rests_and_a_daily_one_runs_as_on_a_weekend(self):
        self.assertEqual(self.rests(WEEKDAY, "2026-11-19T10:20", ["2026-11-19"]), "scan")
        self.assertIsNone(self.rests(DAILY, "2026-11-19T07:40", ["2026-11-19"]))
        self.assertIsNone(self.rests(WEEKDAY, "2026-11-18T10:20", ["2026-11-19"]))
        self.assertIsNone(self.rests(WEEKDAY, "2026-11-19T10:20", []))

    def test_a_cron_moved_ahead_over_midnight_goes_by_the_day_it_is_for(self):
        self.assertEqual(self.rests(EARLY, "2026-11-18T23:45", ["2026-11-19"]), "early")
        self.assertIsNone(self.rests(EARLY, "2026-11-18T23:45", ["2026-11-18"]))

    def test_only_a_tagged_prompt_of_a_known_schedule_can_rest(self):
        for text in ("foundry intake scan", "", None, "[foundry-cron gone 0123abcd] Run `x`"):
            self.assertIsNone(watchers.rests_today(text, at("2026-11-19T10:20"), P(["2026-11-19"], [WEEKDAY])))

    def test_a_rested_run_is_not_caught_up_later(self):
        snap = {"foreman": {"alive": True, "ts": "2026-11-19T08:00:00+09:00"}}
        with mock.patch.object(watchers, "all_stream_live", return_value=False):
            def names(off):
                return [m["name"] for m in watchers.missed_schedules(snap, P(off, [WEEKDAY, DAILY]), at("2026-11-19T20:00"))]
            self.assertEqual(names([]), ["scan"])
            self.assertEqual(names(["2026-11-19"]), [])

    def test_tonight_and_the_next_scan_leave_it_out(self):
        self.assertEqual(report.tonight({"units": {}}, P(["2026-11-18"], [WEEKDAY, DAILY]), at("2026-11-18T18:00")),
                         ["08:00 handover"])
        off = prefs.days_off(P(["2026-11-19"]))
        self.assertEqual(intake.next_fire(WEEKDAY["cron"], at("2026-11-18T19:30"), cl.JST, off=off), at("2026-11-20T09:15"))


class PromptHook(tf.Base):
    def prefs(self, **kw):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"timezone": "Asia/Tokyo", "schedules": [WEEKDAY, DAILY]} | kw, f)

    def test_the_cron_prompt_is_stopped_before_a_model_turn(self):
        self.prefs(days_off=["2026-11-18"])
        out = self.hook("UserPromptSubmit", prompt=watchers.cron_prompt(WEEKDAY))
        self.assertEqual(out["decision"], "block")
        self.assertIn("scan", out["reason"])
        self.assertIsNone(self.hook("UserPromptSubmit", prompt=watchers.cron_prompt(DAILY)))
        self.assertIsNone(self.hook("UserPromptSubmit", prompt="foundry intake scan"))  # the owner's own words pass

    def test_no_day_off_no_effect(self):
        self.prefs()
        before = self.journal()
        self.assertIsNone(self.hook("UserPromptSubmit", prompt=watchers.cron_prompt(WEEKDAY)))
        self.assertEqual(self.journal(), before)


class Reminder(t25._Clock):
    def reminders(self, off):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"days_off": off}, f)
        self.foundry("pr", "age")
        return [o["oid"] for o in self.snap()["outbox"].values() if o["kind"] == "review-remind"]

    def test_no_reminder_is_filed_on_a_day_off(self):
        self.at("2026-11-16T10:00:00+09:00")  # Monday
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="OPEN", title="t",
                    created="2026-11-16T10:00:00+09:00")
        self.record("outbox.add", oid="ob-ask", unit="alpha", channel="C1", thread=None, kind="review-ask",
                    text="review please", prs=[t25.REF], to=["U1"])
        self.record("outbox.done", oid="ob-ask", sent_ts="1795061530.355009")
        self.at("2026-11-18T12:00:00+09:00")  # due since Tuesday, and Wednesday is off
        self.assertEqual(self.reminders(["2026-11-18"]), [])
        self.at("2026-11-19T00:30:00+09:00")
        self.assertEqual(len(self.reminders(["2026-11-18"])), 1)


if __name__ == "__main__":
    unittest.main()
