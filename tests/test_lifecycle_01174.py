"""0.1.174: the `all` stream prints a line only when the foreman must act on it now; the rest goes to watch.log.

Pressure level changes stay in watch.log (one line per danger episode prints). A PR change line prints only when it
is a real change (merged or closed, CI failed, changes requested) and nothing else will say it: no open wait on the
PR and no feedback wake for it; CI green or pending, review_gate and workflow_approval are logged. `waits on nothing
that will move it` is held (logged, not marked said) while the unit's lead session is live or it reported or had a
PR merge within 30 min. An outbox event prints only while the foreman has a send to do: a sent, scheduled, dropped or
unsent item and a review ask held in a batch that is not due are logged. Sync prints a target's lag only past 120 min
(the mcp-reconnect probe line is unchanged). A report event prints as one line of at most 160 characters. Per-kind
streams and the journal are unchanged."""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01167 as t167
import test_lifecycle_01172 as t172

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import launcher  # noqa: E402
import prefs  # noqa: E402
import review  # noqa: E402
import watch  # noqa: E402
import watchers  # noqa: E402

REF = "example-org/app#1"


def logged(d):
    path = os.path.join(d, "watch.log")
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(x)["info"] for x in f if '"info"' in x]


class PressureLevels(t172.Pressure):
    def test_level_changes_are_logged_and_a_danger_episode_prints(self):
        self.assertEqual(self.run_samples([t172.WARN, t172.OK, t172.WARN]), [])
        self.assertEqual(logged(self.dir), ["pressure warn: disk: 40 GB free", "pressure ok: back to normal",
                                            "pressure warn: disk: 40 GB free"])
        lines = self.run_samples([t172.DANGER] * 3, start=3)
        self.assertEqual(len(lines), 1)
        self.assertIn("pressure danger for 3+ samples in a row", lines[0])


class PrLines(tf.Base):
    """alpha holds REF; each cycle reads the PR as `pr` says, through the batch cache (gh itself is offline)."""

    BASE = {"state": "OPEN", "reviewDecision": "REVIEW_REQUIRED", "statusCheckRollup": [{"status": "IN_PROGRESS"}],
            "headRefOid": "a" * 40, "headRefName": "b", "title": "T", "reviewRequests": [], "latestReviews": [],
            "mergeStateStatus": "BLOCKED"}

    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.record("unit.keys", id="alpha", pr=[REF])
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))
        self.addCleanup(watch.RATE.update, {"until": None, "said": None})
        watch.RATE.update({"until": None, "said": None})

    def cycle(self, pr, quiet=True):
        def gh_prs(refs):
            for r in refs:
                watch.PR_CACHE[r] = (watch.time.monotonic(), dict(self.BASE, **pr))
        offline = lambda a, **k: subprocess.CompletedProcess(a, 1, "", "offline")  # noqa: E731
        out = io.StringIO()
        with mock.patch.object(review, "refresh_others", return_value={}), \
                mock.patch.object(review, "read_auto", return_value=[]), \
                mock.patch.object(watch, "gh_prs", gh_prs), \
                mock.patch.object(watch.subprocess, "run", side_effect=offline), \
                contextlib.redirect_stdout(out):
            watchers.run_cycle("github", prefs.load(), quiet=quiet, claimed=quiet)
        return [x for x in out.getvalue().splitlines() if f"pr {REF}" in x]

    def test_green_ci_and_an_approval_are_logged(self):
        self.assertEqual(self.cycle({}), [])  # the baseline
        self.assertEqual(self.cycle({"reviewDecision": "APPROVED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}),
                         [])
        self.assertIn(f"pr {REF} (alpha): OPEN review=APPROVED ci=success", logged(self.dir))

    def test_a_human_only_ci_state_is_logged_and_a_failure_prints(self):
        self.cycle({})
        self.assertEqual(self.cycle({"statusCheckRollup": [{"name": "build", "conclusion": "ACTION_REQUIRED"}]}), [])
        self.assertIn(f"pr {REF} (alpha): OPEN review=REVIEW_REQUIRED ci=workflow_approval", logged(self.dir))
        self.assertEqual(self.cycle({"statusCheckRollup": [{"name": "build", "conclusion": "FAILURE"}]}),
                         [f"[foundry github] pr {REF} (alpha): OPEN review=REVIEW_REQUIRED ci=failure"])

    def test_a_merge_with_no_wait_prints(self):
        self.cycle({})
        self.assertEqual(self.cycle({"state": "MERGED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}),
                         [f"[foundry github] pr {REF} (alpha): MERGED review=REVIEW_REQUIRED ci=success"])

    def test_a_merge_a_wait_is_on_is_left_to_the_waits_event(self):
        self.record("wait.add", id="alpha", wid="w1", kind="pr-merge", ref=REF, note="merge")
        self.cycle({})
        self.assertEqual(self.cycle({"state": "MERGED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}), [])
        self.assertIn(f"pr {REF} (alpha): MERGED review=REVIEW_REQUIRED ci=success", logged(self.dir))
        self.assertIn(("pr-merge", f"{REF} is MERGED"), [(e["kind"], e["summary"]) for e in self.snap()["events"]])

    def test_a_ci_failure_prints_when_only_a_review_wait_is_on_the_pr(self):
        self.record("wait.add", id="alpha", wid="w1", kind="pr-review", ref=REF, note="review")
        self.cycle({})
        self.assertEqual(self.cycle({"statusCheckRollup": [{"name": "build", "conclusion": "FAILURE"}]}),
                         [f"[foundry github] pr {REF} (alpha): OPEN review=REVIEW_REQUIRED ci=failure"])

    def test_a_ci_failure_a_ci_wait_is_on_is_left_to_the_waits_event(self):
        self.record("wait.add", id="alpha", wid="w1", kind="ci", ref=REF, note="ci")
        self.cycle({})
        self.assertEqual(self.cycle({"statusCheckRollup": [{"name": "build", "conclusion": "FAILURE"}]}), [])
        self.assertIn(f"pr {REF} (alpha): OPEN review=REVIEW_REQUIRED ci=failure", logged(self.dir))
        self.assertIn("ci", [e["kind"] for e in self.snap()["events"] if "failure" in e["summary"]])

    def test_a_merge_with_a_review_wait_still_on_its_first_look_prints(self):
        self.cycle({})
        self.record("wait.add", id="alpha", wid="w1", kind="pr-review", ref=REF, note="review")
        self.assertEqual(self.cycle({"state": "MERGED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]}),
                         [f"[foundry github] pr {REF} (alpha): MERGED review=REVIEW_REQUIRED ci=success"])

    def test_a_per_kind_stream_prints_as_before(self):
        self.cycle({}, quiet=False)
        self.assertEqual(self.cycle({"reviewDecision": "APPROVED", "statusCheckRollup": [{"conclusion": "SUCCESS"}]},
                                    quiet=False),
                         [f"[foundry github] pr {REF} (alpha): OPEN review=APPROVED ci=success"])


class Stuck(t172.InProc):
    """alpha waits on others with no wait at all: nothing will move it."""

    def setUp(self):
        super().setUp()
        self.at(0)
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        with self.env_on():
            cl.append("unit.status", id="alpha", status="waiting_others")

    def sessions(self, quiet=True):
        with self.env_on():
            p = dict(prefs.load(), park_waiting_leads=False, auto_launch=False)
        with mock.patch.object(launcher, "refresh", return_value=[]), \
                mock.patch.object(watchers, "scan_due", return_value=False):
            return [x for x in self.cycle_p("sessions", p, quiet) if "waits on nothing" in x]

    def cycle_p(self, kind, p, quiet):
        out = io.StringIO()
        with self.env_on(), contextlib.redirect_stdout(out):
            watchers.run_cycle(kind, p, quiet=quiet, claimed=quiet)
        return out.getvalue().splitlines()

    def said(self):
        with open(os.path.join(self.dir, "watch-stuck.json")) as f:
            return json.load(f)

    def held(self):
        return [x for x in logged(self.dir) if "waits on nothing" in x]

    def test_a_live_lead_holds_the_line_until_it_stops(self):
        with self.env_on():
            cl.append("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="bg-1",
                      session_id="sid-1", cwd=self.dir)
            cl.append("session.state", name="lead-alpha", state="idle")
        self.assertEqual(self.sessions(), [])
        self.assertIn("[held: lead lead-alpha is idle]", self.held()[0])
        self.assertEqual(self.said(), [])  # not marked said: it can print later
        self.assertEqual(len(self.sessions(quiet=False)), 1)  # a per-kind stream prints as before
        os.remove(os.path.join(self.dir, "watch-stuck.json"))
        with self.env_on():
            cl.append("session.state", name="lead-alpha", state="stopped")
        [line] = self.sessions()
        self.assertIn("unit alpha waiting_others waits on nothing that will move it", line)
        self.assertEqual(self.said(), ["alpha:waiting_others"])
        self.assertEqual(self.sessions(), [])  # said once

    def test_a_recent_report_holds_the_line_for_30_minutes(self):
        with self.env_on():
            cl.append("unit.report", id="alpha", text="PR opened, waiting on review", eid="ev-r")
        self.at(29)
        self.assertEqual(self.sessions(), [])
        self.assertIn("[held: reported within 30 min]", self.held()[0])
        self.at(31)
        self.assertEqual(len(self.sessions()), 1)

    def test_a_recent_merge_holds_the_line_for_30_minutes(self):
        with self.env_on():
            cl.append("pr.state", unit="alpha", ref="o/r#5", repo="o/r", number=5, state="MERGED")
        self.at(10)
        self.assertEqual(self.sessions(), [])
        self.assertIn("[held: a PR merged within 30 min]", self.held()[0])
        self.at(30)
        self.assertEqual(len(self.sessions()), 1)


class OutboxEvents(t167.AllStream):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")

    def add(self, oid, kind="review-ask", to=("U1",), text=None):
        with mock.patch.dict(os.environ, self.env):
            cl.append("outbox.add", oid=oid, unit="alpha", channel="C1", thread=None, kind=kind,
                      text=text or f"{oid} please", prs=[], to=list(to))

    def test_a_sent_or_scheduled_item_and_a_held_ask_are_logged(self):
        self.add("ob-1", kind="message")
        self.record("outbox.done", oid="ob-1", sent_ts="1731900000.123456")
        self.add("ob-2", to=("U2",))
        self.record("outbox.done", oid="ob-2", sent_ts="Q123SCHEDULED", post_at="2026-11-18T08:00:00+09:00")
        self.add("ob-3", to=("U3",))  # one ask for U3: its batch holds (batch_min 2, batch_wait_min 120)
        lines, _ = self.run_all()
        self.assertEqual(lines, [])
        self.assertEqual(sorted(x.split(":")[0] for x in logged(self.dir)),
                         ["event alpha outbox", "event alpha outbox", "event alpha outbox"])
        self.assertEqual(sorted(e["eid"] for e in self.snap()["events"] if not e["consumed"]),
                         ["ev-ob-1", "ev-ob-2", "ev-ob-3"])  # logged, still pending to consume

    def test_a_send_to_do_and_a_failed_send_print(self):
        self.add("ob-m", kind="message", text="deploy note")
        self.add("ob-a", to=("U1",))
        self.add("ob-b", to=("U1",))  # two asks for U1: the batch is due
        self.add("ob-f", kind="message", text="failed note")
        self.record("outbox.failed", oid="ob-f", error="channel_not_found")
        lines, _ = self.run_all()
        self.assertEqual(sorted(x.split(": ", 2)[1] for x in lines),
                         ["Slack message to C1", "Slack message to C1", "Slack review-ask to C1",
                          "Slack review-ask to C1"])


class SyncThreshold(t172.SyncTargets):
    def test_a_lag_under_120_minutes_is_logged_once_per_15_and_starts_no_episode(self):
        self.assertEqual(self.sync_at(40), [])
        self.assertEqual(self.sync_at(50), [])
        self.assertEqual(logged(self.dir), ["sync obs: 5 unit(s) behind, max 40 min (> 30): u1, u2, u3, u4, u5"])
        self.assertEqual(self.sync_at(120), [])
        self.assertEqual(self.sync_at(121), ["[foundry sync] sync obs: 5 unit(s) behind, max 121 min (> 30): "
                                             "u1, u2, u3, u4, u5"])
        self.assertEqual(self.sync_at(140), [])


class ReportLines(t167.AllStream):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")

    def test_a_report_prints_as_one_line_of_at_most_160_characters(self):
        long = "Merged the fix and verified it in dev " + "x" * 200
        self.record("unit.report", id="alpha", text="Short and done", eid="ev-1")
        self.record("unit.report", id="alpha", text="Summary line\n\n- detail one\n- detail two", eid="ev-2")
        self.record("unit.report", id="alpha", text=long, eid="ev-3")
        lines, _ = self.run_all()
        head = "[foundry all] event alpha report: "
        self.assertEqual(lines[:2], [head + "Short and done", head + "Summary line… (foundry unit show alpha)"])
        cut = lines[2][len(head):]
        self.assertEqual(cut, long[:159] + "… (foundry unit show alpha)")
        self.assertEqual(len(cut.split("… (")[0]) + 1, 160)
        ev = {e["eid"]: e for e in self.snap()["events"]}
        self.assertEqual(ev["ev-2"]["text"], "Summary line\n\n- detail one\n- detail two")  # the event is unchanged
        self.assertEqual(ev["ev-3"]["text"], long)


def load_tests(loader, tests, pattern):  # subclasses of other tests' bases: only their own tests, not the inherited ones
    suite = unittest.TestSuite()
    for cls in (PressureLevels, PrLines, Stuck, OutboxEvents, SyncThreshold, ReportLines):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
