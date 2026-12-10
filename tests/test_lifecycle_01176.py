"""0.1.176: the github stream reads PRs by tier (fast for what a lead or the owner waits on, backed off when idle,
rare once merged or closed), keeps review threads across a fallback read, and spends conditional requests."""

import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import test_foundry as tf  # noqa: E402
import foundrylib as cl  # noqa: E402
import pollplan  # noqa: E402
import watch  # noqa: E402
import watchers  # noqa: E402

UTC = dt.timezone.utc
NOON = dt.datetime(2026, 12, 10, 3, 0, tzinfo=UTC)  # 12:00 JST: outside the default quiet hours
NIGHT = dt.datetime(2026, 12, 10, 15, 0, tzinfo=UTC)  # 00:00 JST: inside them
P = {"slack_quiet": "22:00-08:00", "timezone": "Asia/Tokyo", "github_poll": dict(pollplan.DEFAULTS)}
OPEN_FP = "OPEN|REVIEW_REQUIRED|success|abc1234|b|alice||fb:0|v3"
MERGED_FP = "MERGED|APPROVED|success|abc1234|b||alice|fb:0|v3"


def ago(now, minutes):
    return cl.iso(now - dt.timedelta(minutes=minutes))


def snap(**units):
    """units: id -> dict(status, waits, session, release)."""
    out = {"units": {}, "sessions": {}}
    for uid, u in units.items():
        out["units"][uid] = {"id": uid, "kind": "project", "status": u.get("status", "waiting_others"),
                             "waits": u.get("waits", []), "session": u.get("session"), "release": u.get("release")}
        if u.get("session"):
            out["sessions"][u["session"]] = {"name": u["session"], "unit": uid, "state": "running"}
    return out


class Plan(unittest.TestCase):
    def plan(self, s, ent, fp=OPEN_FP, now=NOON, uid="u", marks=None, level="ok", p=P):
        ref = "example-org/app#1"
        with mock.patch.object(cl, "session_live", side_effect=lambda x, at=None: bool(x)):
            return pollplan.plan(s, {ref: uid}, {ref: fp}, {ref: ent}, marks or {}, now, p, level).get(ref)

    def test_a_pr_a_unit_waits_on_is_read_every_cycle(self):
        s = snap(u={"waits": [{"kind": "pr-review", "ref": "example-org/app#1"}]})
        self.assertEqual(self.plan(s, {"read": ago(NOON, 1), "idle": 5}), "wait")

    def test_a_release_unit_and_a_live_lead_keep_their_prs_fast(self):
        self.assertEqual(self.plan(snap(**{"release-app-1": {"status": "in_progress"}}), {"read": ago(NOON, 1)},
                                   uid="release-app-1"), "release")
        self.assertEqual(self.plan(snap(u={"status": "in_progress", "session": "lead-u"}), {"read": ago(NOON, 1)}),
                         "lead")

    def test_an_approved_pr_and_a_unit_waiting_on_the_owner_stay_fast(self):
        idle = {"read": ago(NOON, 1), "changed": ago(NOON, 600), "idle": 2}
        approved = OPEN_FP.replace("REVIEW_REQUIRED", "APPROVED")
        self.assertEqual(self.plan(snap(u={}), idle, fp=approved), "approved")
        self.assertEqual(self.plan(snap(u={}), idle, fp=approved, now=NIGHT), "approved")
        self.assertEqual(self.plan(snap(u={"status": "waiting_owner"}), idle), "owner")
        self.assertIsNone(self.plan(snap(u={}), idle))

    def test_a_change_within_the_window_keeps_it_fast(self):
        ent = {"read": ago(NOON, 1), "changed": ago(NOON, 119), "idle": 0}
        self.assertEqual(self.plan(snap(u={}), ent), "recent")

    def test_an_idle_open_pr_backs_off_step_by_step(self):
        s = snap(u={})
        for idle, step in ((0, 4), (1, 8), (2, 15), (7, 15)):
            ent = {"read": ago(NOON, step - 1), "changed": ago(NOON, 600), "idle": idle}
            self.assertIsNone(self.plan(s, ent), f"idle {idle}: not due before {step} min")
            ent["read"] = ago(NOON, step)
            self.assertEqual(self.plan(s, ent), "slow")

    def test_quiet_hours_stretch_only_the_slow_tier(self):
        s = snap(u={})
        ent = {"read": ago(NIGHT, 20), "changed": ago(NIGHT, 600), "idle": 2}
        self.assertIsNone(self.plan(s, ent, now=NIGHT))
        ent["read"] = ago(NIGHT, 30)
        self.assertEqual(self.plan(s, ent, now=NIGHT), "slow")
        waiting = snap(u={"waits": [{"kind": "ci", "ref": "example-org/app#1"}]})
        self.assertEqual(self.plan(waiting, {"read": ago(NIGHT, 1)}, now=NIGHT), "wait")

    def test_a_low_budget_stretches_the_slow_tier_and_the_floor_stops_it(self):
        s = snap(u={})
        ent = {"read": ago(NOON, 30), "changed": ago(NOON, 600), "idle": 2}
        self.assertEqual(self.plan(s, ent), "slow")
        self.assertIsNone(self.plan(s, ent, level="low"))
        ent["read"] = ago(NOON, 60)
        self.assertEqual(self.plan(s, ent, level="low"), "slow")
        self.assertIsNone(self.plan(s, ent, level="floor"))
        waiting = snap(u={"waits": [{"kind": "pr-merge", "ref": "example-org/app#1"}]})
        self.assertEqual(self.plan(waiting, {"read": ago(NOON, 1)}, level="floor"), "wait")

    def test_merged_and_closed_prs_are_read_rarely(self):
        s = snap(u={"status": "in_progress", "session": "lead-u"})  # a live lead does not keep a merged PR fast
        self.assertIsNone(self.plan(s, {"read": ago(NOON, 300)}, fp=MERGED_FP))
        self.assertEqual(self.plan(s, {"read": ago(NOON, 360)}, fp=MERGED_FP), "done")
        closed = "CLOSED" + MERGED_FP[len("MERGED"):]
        self.assertIsNone(self.plan(s, {"read": ago(NOON, 59)}, fp=closed))
        self.assertEqual(self.plan(s, {"read": ago(NOON, 60)}, fp=closed), "done")
        waiting = snap(u={"waits": [{"kind": "pr-merge", "ref": "example-org/app#1"}]})
        self.assertEqual(self.plan(waiting, {"read": ago(NOON, 1)}, fp=MERGED_FP), "wait")

    def test_a_refresh_mark_and_a_new_pr_are_read_at_once(self):
        ent = {"read": ago(NOON, 1), "changed": ago(NOON, 600), "idle": 2}
        self.assertEqual(self.plan(snap(u={}), ent, marks={"example-org/app#1": ago(NOON, 0)}), "forced")
        ent["forced"] = ago(NOON, 0)
        self.assertIsNone(self.plan(snap(u={}), ent, marks={"example-org/app#1": ago(NOON, 0)}))
        self.assertEqual(self.plan(snap(u={}), {}), "new")
        self.assertEqual(self.plan(snap(u={}), ent, fp=None), "new")


class AfterRead(unittest.TestCase):
    def test_a_change_resets_and_no_change_backs_off(self):
        tiers = {}
        pollplan.after_read(tiers, "r", OPEN_FP, OPEN_FP, NOON, "slow", {})
        self.assertEqual(tiers["r"]["idle"], 1)
        pollplan.after_read(tiers, "r", OPEN_FP, OPEN_FP.replace("success", "failure"), NOON, "slow", {})
        self.assertEqual((tiers["r"]["idle"], tiers["r"]["changed"]), (0, cl.iso(NOON)))

    def test_a_version_bump_is_no_change_and_fast_reads_do_not_back_off(self):
        tiers = {"r": {"idle": 1}}
        pollplan.after_read(tiers, "r", OPEN_FP, OPEN_FP[:-3] + "|v4", NOON, "slow", {})
        self.assertEqual(tiers["r"]["idle"], 2)
        pollplan.after_read(tiers, "r", OPEN_FP, OPEN_FP, NOON, "wait", {})
        self.assertEqual(tiers["r"]["idle"], 2)

    def test_a_forced_read_counts_as_a_change(self):
        tiers = {}
        pollplan.after_read(tiers, "r", OPEN_FP, OPEN_FP, NOON, "forced", {"r": "mark"})
        self.assertEqual((tiers["r"]["changed"], tiers["r"]["forced"], tiers["r"]["idle"]), (cl.iso(NOON), "mark", 0))


class Budget(unittest.TestCase):
    def test_levels(self):
        c = pollplan.conf(P)
        self.assertEqual(pollplan.budget_level(None, c), "ok")
        self.assertEqual(pollplan.budget_level({"core": 4000, "graphql": 999}, c), "low")
        self.assertEqual(pollplan.budget_level({"core": 299, "graphql": 4000}, c), "floor")

    def test_the_rate_limit_endpoint_is_read(self):
        body = {"resources": {"core": {"remaining": 10, "reset": 1796913623},
                              "graphql": {"remaining": 20, "reset": 1796912000}}}
        with mock.patch.object(pollplan.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, json.dumps(body), "")) as run:
            b = pollplan.budget()
        self.assertEqual(run.call_args[0][0][-2:], ["api", "rate_limit"])
        self.assertEqual((b["core"], b["graphql"]), (10, 20))
        self.assertEqual(b["reset"], cl.iso(dt.datetime.fromtimestamp(1796912000, UTC)))

    def test_one_warning_per_reset_window(self):
        tiers, c = {}, pollplan.conf(P)
        b = {"core": 500, "graphql": 4000, "reset": "2026-12-10T14:00:00+00:00"}
        first = watchers.budget_lines(tiers, b, "low", c)
        self.assertEqual(len(first), 1)
        self.assertIn("API budget low", first[0])
        self.assertEqual(watchers.budget_lines(tiers, b, "low", c), [])
        self.assertEqual(len(watchers.budget_lines(tiers, {**b, "reset": "2026-12-10T15:00:00+00:00"}, "floor", c)), 1)


class Threads(unittest.TestCase):
    PR = {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [], "headRefOid": "abc", "headRefName": "b",
          "title": "T", "reviewRequests": [], "latestReviews": [], "author": {"login": "me"}, "viewer": "me"}

    def test_a_fallback_read_keeps_the_fingerprint_and_the_recorded_threads(self):
        full = {**self.PR, "reviewThreads": [{"id": "T1", "resolved": False, "last": 7, "by": "bob", "starter": "me"}]}
        rec = watchers.pr_state_record("u", "example-org/app#1", full)
        fallback = watchers.carry_threads({**self.PR, "reviewThreads": None}, rec)
        with mock.patch.object(watchers, "_me", return_value="me"):
            self.assertEqual(watchers._pr_facts(fallback)[0], watchers._pr_facts(full)[0])
            again = watchers.pr_state_record("u", "example-org/app#1", fallback)
        self.assertEqual(again["threads"], rec["threads"])
        self.assertIsNotNone(rec["threads"])

    def test_no_record_no_carry(self):
        pr = {**self.PR, "reviewThreads": None}
        self.assertIs(watchers.carry_threads(pr, None), pr)


class FallbackCache(unittest.TestCase):
    def test_a_gh_pr_view_answer_serves_the_rest_of_the_cycle(self):
        watch.PR_CACHE.clear()
        self.addCleanup(watch.PR_CACHE.clear)
        self.addCleanup(watch.RATE.update, {"until": None})
        watch.RATE["until"] = None
        out = subprocess.CompletedProcess([], 0, json.dumps({"state": "OPEN"}), "")
        with mock.patch.object(watch.subprocess, "run", return_value=out) as run:
            watch.gh_pr("example-org/app#1")
            watch.gh_pr("example-org/app#1")
        self.assertEqual(run.call_count, 1)


class ETag(tf.Base):
    def setUp(self):
        super().setUp()
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))

    def test_a_304_answers_from_the_stored_body(self):
        import factory
        calls = []
        answers = [subprocess.CompletedProcess([], 0, 'HTTP/2.0 200 OK\nEtag: "e1"\n\n[{"name": "v1"}]', ""),
                   subprocess.CompletedProcess([], 1, 'HTTP/2.0 304 Not Modified\nEtag: "e1"\n\n', "gh: HTTP 304")]
        with mock.patch.object(factory.subprocess, "run", side_effect=lambda a, **k: calls.append(a) or answers.pop(0)):
            self.assertEqual(factory.gh_etag("repos/example-org/app/tags?per_page=100"), [{"name": "v1"}])
            self.assertEqual(factory.gh_etag("repos/example-org/app/tags?per_page=100"), [{"name": "v1"}])
        self.assertNotIn("If-None-Match", " ".join(calls[0]))
        self.assertIn('If-None-Match: "e1"', calls[1])

    def test_an_answer_without_headers_is_still_read(self):
        import factory
        with mock.patch.object(factory.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, '[{"name": "v2"}]', "")):
            self.assertEqual(factory.gh_etag("repos/example-org/app/tags?per_page=100"), [{"name": "v2"}])
        with mock.patch.object(factory.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 1, "", "gh: HTTP 304")):
            self.assertIsNone(factory.gh_etag("repos/example-org/app/tags?per_page=100"))


class Cycle(tf.Base):
    """The stream reads an idle PR once, then not again until its step is due; a refresh mark brings it back."""

    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.foundry("unit", "keys", "alpha", "--pr", "example-org/app#1")
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))
        self.addCleanup(watch.RATE.update, {"until": None, "said": None})
        watch.RATE.update({"until": None, "said": None})
        self.read = []

    def cycle(self):
        import prefs
        import review
        pr = {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [], "headRefOid": "abc", "headRefName": "b",
              "title": "T", "reviewRequests": [], "latestReviews": [], "mergeStateStatus": "CLEAN"}

        def gh_prs(refs):
            self.read += [r for r in refs]
            for r in refs:
                watch.PR_CACHE[r] = (watch.time.monotonic(), pr)
        with mock.patch.object(review, "refresh_others", return_value={}), \
                mock.patch.object(review, "read_auto", return_value=[]), \
                mock.patch.object(pollplan, "budget", return_value=None), \
                mock.patch.object(watch, "gh_prs", gh_prs), \
                mock.patch.object(watch.subprocess, "run",
                                  return_value=subprocess.CompletedProcess([], 1, "", "offline")):
            watchers.run_cycle("github", prefs.load())

    def tiers(self, data=None):
        path = os.path.join(self.dir, pollplan.TIERS)
        if data is not None:
            with open(path, "w") as f:
                json.dump(data, f)
        with open(path) as f:
            return json.load(f)

    def test_idle_pr_is_skipped_until_due_and_a_refresh_mark_reads_it(self):
        self.cycle()
        self.assertIn("example-org/app#1", self.read)
        tiers = self.tiers()
        tiers["example-org/app#1"]["changed"] = ago(cl.now(), 600)  # long idle
        self.tiers(tiers)
        self.read.clear()
        self.cycle()
        self.assertNotIn("example-org/app#1", self.read)
        pollplan.force("example-org/app#1")
        self.cycle()
        self.assertIn("example-org/app#1", self.read)
        self.assertEqual(self.tiers()["example-org/app#1"]["idle"], 0)


if __name__ == "__main__":
    unittest.main()
