"""0.1.200: the morning check (prefs `checkup`, off by default). Waits and units past their check-by time are said in one
line per workday morning, listed by `foundry checkup` with the act for each, and come back only after their whole time
passed again. 2026-11-16 is a Monday."""

import json
import os
import sys
import unittest

import test_foundry as tf
import test_lifecycle_01172 as t172

sys.path.insert(0, tf.SCRIPTS)
import checkup  # noqa: E402
import foundrylib as cl  # noqa: E402
import prefs  # noqa: E402

REF = "o/r#5"


class Base(t172.InProc):
    def setUp(self):
        super().setUp()
        self.set({"checkup": {"enabled": True}})
        self.at_("16T10:00")

    def set(self, p):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump(p, f)

    def at_(self, t):
        self.env["FOUNDRY_NOW"] = f"2026-11-{t}:00+09:00"

    def rec(self, op, **f):
        with self.env_on():
            cl.append(op, **f)

    def unit(self, uid, status="waiting_others"):
        self.rec("unit.new", id=uid, title=uid, kind="project", repo="app")
        self.rec("unit.status", id=uid, status=status)

    def wait(self, uid, kind, ref=None, until=None):
        self.rec("wait.add", id=uid, wid=f"{kind}:{ref or until}", kind=kind, ref=ref, until=until, note=f"{kind} note")

    def said(self, claimed=True):
        return [x for x in self.cycle("sessions", claimed=claimed) if "checkup (" in x]

    def list(self, *more):
        return {r["key"]: r for r in self.foundry("checkup", *more)[1]["items"]}

    def ask(self, uid="alpha"):
        self.rec("pr.state", unit=uid, repo="o/r", number=5, state="OPEN", title="t", created="2026-11-16T10:00:00+09:00")
        self.rec("outbox.add", oid="ob-ask", unit=uid, channel="C1", thread=None, kind="review-ask", text="review please",
                 prs=[REF], to=["U1"])
        self.rec("outbox.done", oid="ob-ask", sent_ts="1795061530.355009")

    def reminders(self):
        return [o["oid"] for o in self.snap()["outbox"].values() if o["kind"] == "review-remind"]


class Morning(Base):
    def test_off_by_default_and_nothing_is_said_or_held(self):
        self.assertFalse(prefs.defaults()["checkup"]["enabled"])
        self.set({})
        self.unit("alpha")
        self.wait("alpha", "team", until="2026-11-17T10:00:00+09:00")
        self.at_("20T10:00")
        self.assertEqual(self.said(), [])
        self.assertFalse(os.path.exists(os.path.join(self.dir, checkup.SAID)))
        self.assertNotIn("checkups", self.snap())

    def test_one_line_a_morning(self):
        for uid in ("a", "b"):
            self.unit(uid)
            self.wait(uid, "jira", until="2026-11-17T12:00:00+09:00")
        self.at_("18T09:10")
        self.assertEqual(self.said(), [])  # before checkup.time
        self.at_("18T09:31")
        self.assertEqual(self.said(), ["[foundry sessions] checkup (2): a, b: run `foundry checkup` once and act on each item as it "
                                       "says"])
        self.at_("18T14:00")
        self.assertEqual(self.said(), [])
        self.at_("19T09:31")
        self.assertEqual(len(self.said()), 1)  # nobody ran `foundry checkup`: not lost, said again

    def test_what_passes_its_time_after_the_morning_waits_for_the_next(self):
        self.unit("a")
        self.wait("a", "team", until="2026-11-18T11:00:00+09:00")
        self.at_("18T09:31")
        self.assertEqual(self.said(), [])
        self.at_("18T11:30")
        self.assertEqual(self.said(), [])
        self.at_("19T09:31")
        self.assertEqual(len(self.said()), 1)

    def test_never_on_a_weekend_a_day_off_or_at_night(self):
        self.set({"checkup": {"enabled": True}, "days_off": ["2026-11-23"]})
        self.unit("a")
        self.wait("a", "jira", until="2026-11-19T12:00:00+09:00")
        for t in ("21T10:00", "22T10:00", "23T10:00", "20T22:30", "20T07:00"):
            self.at_(t)
            self.assertEqual(self.said(), [], t)
        self.at_("24T10:00")
        self.assertEqual(len(self.said()), 1)

    def test_a_pass_that_holds_nothing_does_not_use_up_the_morning(self):
        self.unit("a")
        self.wait("a", "jira", until="2026-11-17T12:00:00+09:00")
        self.at_("18T09:31")
        self.assertEqual(len(self.said(claimed=False)), 1)
        self.assertEqual(len(self.said()), 1)


class Items(Base):
    def test_a_check_by_time_per_kind_and_an_act_for_each(self):
        for uid, kind, ref in (("m", "pr-merge", "o/r#1"), ("c", "ci", "o/r#2"), ("d", "deploy-window", "deploy:app@dev"),
                               ("r", "pr-review", "o/r#3")):
            self.unit(uid)
            self.wait(uid, kind, ref)
        self.unit("l", status="in_progress")
        self.rec("unit.goal", id="l", text="g", finish=["x", "y"])
        self.at_("16T23:00")
        self.assertEqual({r["kind"] for r in self.list("--dry-run").values()}, {"ci"})  # half a business day
        self.at_("17T10:01")
        got = self.list("--dry-run")
        self.assertEqual({r["kind"] for r in got.values()}, {"ci", "merge", "deploy", "lead"})
        self.assertEqual(got["l|lead"]["waits_for"], "2 finish line(s) left")
        self.assertIn("foundry unit resume l", got["l|lead"]["act"])
        self.at_("18T10:01")
        got = self.list("--dry-run")
        self.assertIn("foundry review assign o/r#3 --unit r", got["r|pr-review:o/r#3"]["act"])  # no ask ever went out
        self.assertEqual(got["r|pr-review:o/r#3"]["business_days"], 2.0)

    def test_a_review_that_was_reminded_gets_no_second_reminder(self):
        self.unit("alpha")
        self.wait("alpha", "pr-review", REF)
        self.ask()
        self.at_("17T10:30")
        self.cycle("github")
        [oid] = self.reminders()
        self.at_("18T11:00")
        self.assertIn("send the dispatcher", self.list("--dry-run")[f"alpha|pr-review:{REF}"]["act"])
        self.rec("outbox.done", oid=oid, sent_ts="1795161530.355009")
        self.at_("20T11:01")
        self.assertIn("no second reminder", self.list("--dry-run")[f"alpha|pr-review:{REF}"]["act"])

    def test_every_kind_has_a_time_and_an_act(self):
        days = prefs.defaults()["checkup"]["business_days"]
        self.assertEqual(set(checkup.ACTS), set(days))
        self.assertLessEqual(set(checkup.KINDS.values()), set(days))

    def test_an_item_comes_back_only_after_its_time_passed_again_with_no_progress(self):
        self.unit("a")
        self.wait("a", "team", "other-team", until="2026-11-17T09:00:00+09:00")
        self.at_("17T09:35")
        self.assertEqual(len(self.list()), 1)
        self.at_("18T09:31")
        self.assertEqual(self.list(), {})
        self.at_("19T09:31")  # two business days later, a few minutes earlier in the day
        self.assertEqual(len(self.list()), 1)

    def test_a_new_wait_or_an_ask_in_slack_is_progress(self):
        self.unit("alpha")
        self.wait("alpha", "pr-review", REF)
        self.at_("18T11:00")
        self.ask()
        self.assertEqual(self.list("--dry-run"), {})
        self.at_("20T11:01")
        self.assertEqual(len(self.list("--dry-run")), 1)

    def test_time_and_approval_waits_and_units_the_owner_holds_are_left_out(self):
        self.unit("a")
        self.wait("a", "time", until="2026-11-17T09:00:00+09:00")
        self.wait("a", "approval", "ap-1")
        self.unit("b", status="waiting_owner")
        self.unit("c", status="parked")
        self.at_("27T10:00")
        self.assertEqual(self.list("--dry-run"), {})

    def test_a_team_wait_names_the_threads_to_read(self):
        self.unit("a")
        self.rec("outbox.add", oid="ob-m", unit="a", channel="C9", thread=None, kind="message", text="hello", prs=[], to=[])
        self.rec("outbox.done", oid="ob-m", sent_ts="1795061530.355009")
        self.wait("a", "team", "other-team", until="2026-11-17T09:00:00+09:00")
        self.at_("17T09:35")
        [row] = self.list("--dry-run").values()
        self.assertEqual(row["read"], [{"channel": "C9", "thread": "1795061530.355009"}])
        self.assertIn("show it to the owner before it goes out", row["act"])

    def test_dry_run_records_nothing(self):
        self.unit("a")
        self.wait("a", "team", "other-team", until="2026-11-17T09:00:00+09:00")
        self.at_("17T09:35")
        before = self.journal()
        self.list("--dry-run")
        self.assertEqual(self.journal(), before)
        self.list()
        self.assertEqual(self.journal()[-1]["op"], "checkup.listed")


class Reminders(Base):
    def github(self, t):
        self.at_(t)
        self.cycle("github")

    def test_reminders_are_gathered_into_the_morning(self):
        self.unit("alpha")
        self.ask()
        self.github("17T10:30")  # due since 10:00, and the first pass of the morning files it
        self.assertEqual(len(self.reminders()), 1)

    def test_one_due_after_the_morning_pass_waits_for_the_next_and_is_filed_once(self):
        self.unit("alpha")
        self.ask()
        self.github("17T09:40")  # this morning's pass: not due yet
        for t in ("17T10:30", "17T23:00", "18T03:00", "18T09:20"):
            self.github(t)
            self.assertEqual(self.reminders(), [], t)
        self.github("18T09:31")
        self.assertEqual(len(self.reminders()), 1)
        for t in ("18T09:33", "19T09:31", "20T09:31"):
            self.github(t)
        self.assertEqual(len(self.reminders()), 1)  # one per ask, however many mornings

    def test_with_the_check_off_a_reminder_goes_as_before(self):
        self.set({})
        self.unit("alpha")
        self.ask()
        self.github("18T03:00")
        self.assertEqual(len(self.reminders()), 1)


class Prefs(unittest.TestCase):
    def test_values(self):
        self.assertEqual(prefs.validate({"checkup": {"enabled": True, "time": "10:00", "business_days": {"team": 0.5}}}), [])
        for bad in ({"time": "9"}, {"enabled": "yes"}, {"business_days": {"nobody": 1}}, {"business_days": {"team": -1}}):
            self.assertTrue(prefs.validate({"checkup": bad}), bad)


if __name__ == "__main__":
    unittest.main()
