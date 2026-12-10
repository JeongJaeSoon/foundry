"""0.1.167: one foreman stream, `foundry watch stream --kind all`.

It runs every kind in one process on its own interval, claims `all`, the five kinds and `events-wait`, skips a kind
another live process took over and takes it back once that owner is dead or gone. It prints each unconsumed journal
event once (0.1.172: once per foreman session, see test_lifecycle_01172), drops the cycles' own `event ...` lines, and logs Info lines (nothing to
act on) to watch.log; a per-kind stream still prints them. A tick gap of 10+ min prints `slept <n> min`. `foundry up`
arms that one stream and `up --check` lists only `all`."""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01162 as t62

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import launcher  # noqa: E402
import prefs  # noqa: E402
import watchers  # noqa: E402

SLEPT = ("[foundry all] slept {n} min: run `foundry up --check`, re-arm what it lists, then read `foundry events "
         "pending` and the board before acting on anything older")


def quiet(now, p, **_):
    return [], []


class Clock:
    """watchers.time on a fake wall clock: each sleep moves it, plus a jump on the given sleeps (the PC slept)."""

    def __init__(self, jumps=None):
        self.t = self.start = 1_000_000.0
        self.jumps = jumps or {}
        self.sleeps = 0

    def time(self):
        return self.t

    monotonic = time

    def sleep(self, s):
        self.sleeps += 1
        self.t += s + self.jumps.get(self.sleeps, 0)


class AllStream(tf.Base):
    def setUp(self):
        super().setUp()
        self.ran = []
        self.streams = os.path.join(self.dir, "streams")

    def run_all(self, cycles=None, max_minutes=3, clock=None):
        clock = clock or Clock()

        def tracked(kind, fn):
            def run(now, p, **kw):
                self.ran.append(kind)
                return fn(now, p, **kw)
            return run
        stubs = {k: tracked(k, (cycles or {}).get(k, quiet)) for k in watchers.KINDS}
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.dict(watchers.CYCLES, stubs), \
                mock.patch.object(watchers, "time", clock), contextlib.redirect_stdout(out):
            self.assertEqual(watchers.stream("all", max_minutes=max_minutes), 0)
        return out.getvalue().splitlines(), clock

    def owner(self, kind):
        with open(os.path.join(self.streams, f"{kind}.json")) as f:
            return json.load(f)["pid"]

    def take(self, kind, pid):
        """Another process takes `kind` over, as a per-kind stream an older foreman re-armed does."""
        with open(os.path.join(self.streams, f"{kind}.json"), "w") as f:
            json.dump({"kind": kind, "pid": pid, "version": "0.1.166"}, f)

    def mine(self):
        return sorted(n for n in os.listdir(self.streams) if f".{os.getpid()}." in n)

    def dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", ""])
        p.wait()
        return p.pid

    # ---- claims ----

    def test_it_claims_every_kind_and_skips_one_a_live_process_took_over(self):
        other = os.getppid()

        def sessions(now, p, **_):
            if self.ran.count("sessions") == 1:
                self.take("github", other)
            return [], []
        lines, clock = self.run_all({"sessions": sessions}, max_minutes=5)
        self.assertEqual(self.ran.count("github"), 1)  # due again at 120 s, but a live per-kind stream owns it
        self.assertEqual(self.ran.count("stalls"), 4)  # the rest keep running: no exit, no ping-pong
        self.assertEqual(self.owner("github"), other)
        for k in ("all", "sessions", "pressure", "sync", "stalls", "events-wait"):
            self.assertEqual(self.owner(k), os.getpid(), k)
        self.assertEqual(self.mine(), [])  # every running record released on exit
        self.assertEqual(lines, [])
        self.assertLessEqual(clock.t - clock.start, 5 * 60 - watchers.CYCLE_ROOM_S)  # a tick boundary, before the cap

    def test_a_kind_whose_owner_died_or_vanished_is_taken_back(self):
        dead = self.dead_pid()

        def sessions(now, p, **_):
            if self.ran.count("sessions") == 1:
                self.take("github", dead)
                os.remove(os.path.join(self.streams, "stalls.json"))
            return [], []
        self.run_all({"sessions": sessions}, max_minutes=5)
        self.assertEqual(self.ran.count("github"), 2)
        self.assertEqual(self.ran.count("stalls"), 4)
        self.assertEqual((self.owner("github"), self.owner("stalls")), (os.getpid(), os.getpid()))

    def test_it_exits_on_its_next_tick_once_another_all_stream_starts(self):
        def stalls(now, p, **_):
            self.take("all", os.getppid())
            return [], []
        lines, _ = self.run_all({"stalls": stalls}, max_minutes=5)
        self.assertEqual(lines, ["[foundry all] superseded by a newer all stream: exiting"])
        self.assertEqual(self.ran.count("stalls"), 1)
        self.assertEqual(self.mine(), [])

    # ---- events ----

    def test_an_unconsumed_event_is_printed_once_per_foreman_session(self):
        self.record("event", eid="ev-r1", unit="alpha", wid=None, kind="report", ref=None,
                    summary="lead done:\n  PR opened")
        want = ["[foundry all] event alpha report: lead done:… (foundry unit show alpha)"]  # 0.1.174: one line
        self.assertEqual(self.run_all()[0], want)  # five ticks, one line
        self.assertEqual(self.run_all()[0], [])  # 0.1.172: a re-armed stream does not repeat it to the same foreman
        self.record("foreman.current", session="S2", source="clear")
        self.assertEqual(self.run_all()[0], want)  # a new foreman session hears it again
        self.record("event.consumed", eids=["ev-r1"])
        self.assertEqual(self.run_all()[0], [])

    def test_a_cycle_event_line_is_printed_once_by_the_journal_poll(self):
        ev = {"eid": "ev-c1", "unit": "alpha", "wid": "ci:o/r#5", "kind": "ci", "ref": "o/r#5", "summary": "CI green"}

        def github(now, p, **_):
            if self.ran.count("github") == 1:
                return [("event", ev)], ["event alpha ci: CI green", "github: rate limit, PR reads paused"]
            return [], []
        lines, _ = self.run_all({"github": github})
        self.assertEqual(lines, ["[foundry github] github: rate limit, PR reads paused",
                                 "[foundry all] event alpha ci: CI green"])

    # ---- Info lines ----

    def test_info_lines_go_to_watch_log_in_all_mode_and_still_print_per_kind(self):
        info = watchers.Info("session lead-alpha (alpha): launching -> running")

        def sessions(now, p, **_):
            return [], [info, "session lead-beta (beta): running -> lost"]
        lines, _ = self.run_all({"sessions": sessions})
        self.assertEqual(lines, ["[foundry sessions] session lead-beta (beta): running -> lost"])
        with open(os.path.join(self.dir, "watch.log")) as f:
            logged = [json.loads(x) for x in f]
        self.assertEqual([(r["stream"], r["info"]) for r in logged if "info" in r], [("sessions", info)])
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.dict(watchers.CYCLES, {"sessions": sessions}), \
                contextlib.redirect_stdout(out):
            watchers.run_cycle("sessions", prefs.load())
        self.assertEqual(out.getvalue().splitlines(), ["[foundry sessions] " + info,
                                                       "[foundry sessions] session lead-beta (beta): running -> lost"])

    def test_session_park_resume_stall_and_conflict_lines_are_info(self):
        changes = [{"name": "lead-alpha", "unit": "alpha", "from": a, "to": b}
                   for a, b in (("launching", "running"), ("running", "idle"), ("stopped", "launching"),
                                ("running", "lost"), ("idle", "done"), ("running", "stopped"))]
        with mock.patch.dict(os.environ, self.env):
            with mock.patch.object(launcher, "refresh", return_value=changes), \
                    mock.patch.object(watchers, "scan_due", return_value=False):
                _, lines = watchers.cycle_sessions(cl.now(), prefs.load())
            self.assertEqual([isinstance(x, watchers.Info) for x in lines if x.startswith("session ")],
                             [True, True, True, False, False, False])
            with mock.patch.object(launcher, "unparkable", return_value=[("alpha", "wait cleared"), ("beta", "x")]), \
                    mock.patch.object(launcher, "resume", side_effect=[(0, {"resumed": "lead-alpha"}),
                                                                       (1, {"error": "no worktree"})]), \
                    mock.patch.object(launcher, "parkable", return_value=[("gamma", "lead-gamma", "ci"),
                                                                          ("delta", "lead-delta", "ci")]), \
                    mock.patch.object(launcher, "park", side_effect=[{"parked": "gamma"}, {"error": "busy"}]):
                lines = watchers.park_lines({"park_waiting_leads": True})
            self.assertEqual([(x.split()[0], isinstance(x, watchers.Info)) for x in lines],
                             [("resumed", True), ("resume", False), ("parked", True), ("park", False)])
            self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
            self.start_lead("alpha")
            self.record("unit.stalled", unit="alpha", kind="api_loop", detail="x", count=2)
            os.environ["FOUNDRY_TRANSCRIPTS"] = os.path.join(self.dir, "transcripts")
            _, lines = watchers.cycle_stalls(cl.now(), prefs.load())
            [cleared] = [x for x in lines if "cleared" in x]
            self.assertIsInstance(cleared, watchers.Info)
        snap = {"events": [], "units": {"alpha": {"id": "alpha", "status": "in_progress", "inbox": []}}}
        recs, lines = watchers.conflict_records(snap, {"o/r#5": ("alpha", {"state": "OPEN", "mergeStateStatus": "DIRTY",
                                                                            "headRefOid": "a" * 40})})
        self.assertIsInstance(lines[0], watchers.Info)
        self.assertIn("lead woken", lines[0])
        self.assertEqual([op for op, _ in recs].count("event"), 1)  # the journal poll prints that one

    def test_released_in_a_tag_goes_to_the_log_in_all_mode(self):
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="MERGED")
        tags = [{"name": "v1.9.0"}, {"name": "v1.10.0"}, {"name": "nightly"}]
        self.gh({"o/r#5": {"mergeCommit": {"oid": "abc"}}, "api repos/o/r/tags?per_page=100": tags,
                 "api repos/o/r/compare/abc...v1.10.0": {"status": "behind"}})
        self.foundry("watch", "stream", "--kind", "github", "--once")
        self.gh({"o/r#5": {"mergeCommit": {"oid": "abc"}}, "api repos/o/r/tags?per_page=100": tags + [{"name": "v1.11.0"}],
                 "api repos/o/r/compare/abc...v1.11.0": {"status": "ahead"}})
        self.env["FOUNDRY_NOW"] = "2026-11-18T12:00:00+09:00"
        _, out = self.foundry("watch", "stream", "--kind", "all", "--once")
        self.assertNotIn("released in", out or "")
        with open(os.path.join(self.dir, "watch.log")) as f:
            logged = [json.loads(x) for x in f]
        self.assertIn({"stream": "github", "info": "pr o/r#5 (alpha): released in v1.11.0"},
                      [{k: r[k] for k in ("stream", "info")} for r in logged if "info" in r])
        self.assertEqual(len([r for r in self.journal() if r["op"] == "pr.released"]), 1)

    # ---- sleep ----

    def test_a_long_tick_gap_says_the_machine_slept(self):
        lines, _ = self.run_all(max_minutes=14, clock=Clock({1: 11 * 60}))
        self.assertEqual(lines, [SLEPT.format(n=11)])

    def test_waking_past_the_deadline_says_so_and_exits_without_a_cycle(self):
        lines, _ = self.run_all(max_minutes=30, clock=Clock({1: 40 * 60}))
        self.assertEqual(lines, [SLEPT.format(n=40)])
        self.assertEqual(len(self.ran), 5)  # the first tick only

    # ---- foundry up ----

    def test_up_arms_one_stream_and_check_lists_only_all(self):
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            f.write("{}")
        _, plan = self.foundry("up")
        self.assertEqual(plan["streams"], [{"tool": "Monitor", "description": "foundry stream",
                                            "command": "foundry watch stream --kind all", "timeout_ms": 1800000,
                                            "rearm": "on expiry or exit"}])
        self.assertIn("no separate `foundry events wait`", plan["steps"][0])
        _, out = self.foundry("up", "--check", ok=(1,))
        self.assertEqual([(x["kind"], x["line"], x["command"]) for x in out["rearm"]],
                         [("all", "re-arm: all", "foundry watch stream --kind all")])
        with mock.patch.dict(os.environ, self.env):
            cl.claim_instance("all")  # this test process runs it
            try:
                _, out = self.foundry("up", "--check")
            finally:
                cl.release_instance("all")
        self.assertEqual(out["rearm"], [])


def pending(node, status="IN_PROGRESS", conclusion=None):
    node["commits"]["nodes"][0]["commit"]["statusCheckRollup"]["contexts"]["nodes"] = [
        {"__typename": "CheckRun", "name": "test", "status": status, "conclusion": conclusion}]
    return node


class GithubLines(t62.Feedback):
    def pr_line(self, lines):
        [line] = [x for x in lines if x.startswith(f"pr {t62.OWN} (alpha): OPEN")]
        return line

    def test_a_pr_line_is_info_only_while_state_review_and_draft_hold_and_ci_waits(self):
        self.cycle({t62.OWN: pending(t62.gql())})
        line = self.pr_line(self.cycle({t62.OWN: pending(t62.gql(head=t62.HEAD_B))}))  # a push, CI running again
        self.assertIsInstance(line, watchers.Info)
        line = self.pr_line(self.cycle({t62.OWN: pending(t62.gql(head=t62.HEAD_B, decision="APPROVED"))}))
        self.assertNotIsInstance(line, watchers.Info)  # a review change while CI is pending is still printed
        self.assertIn("review=APPROVED ci=pending", line)
        line = self.pr_line(self.cycle({t62.OWN: pending(t62.gql(head=t62.HEAD_B, decision="APPROVED"),
                                                         "COMPLETED", "SUCCESS")}))
        self.assertNotIsInstance(line, watchers.Info)  # CI finished

    def test_review_feedback_and_rereview_wake_lines_are_info(self):
        self.cycle({t62.OWN: t62.gql()}, batch=False)
        lines = self.cycle({t62.OWN: t62.gql(decision="CHANGES_REQUESTED",
                                             reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")])},
                           batch=False)
        [woke] = [x for x in lines if "lead woken to address it" in x]
        self.assertIsInstance(woke, watchers.Info)
        self.assertEqual(len(self.events("pr-feedback")), 1)
        self.cycle({t62.RV: t62.gql(author="someone")}, batch=False)
        lines = self.cycle({t62.RV: t62.gql(head=t62.HEAD_B, author="someone")}, batch=False)
        [woke] = [x for x in lines if "lead woken to re-review" in x]
        self.assertIsInstance(woke, watchers.Info)
        self.assertEqual(len(self.events("pr-rereview")), 1)


def load_tests(loader, tests, pattern):  # GithubLines: only its own tests, not the inherited 0.1.162 ones
    suite = unittest.TestSuite()
    for cls in (AllStream, GithubLines):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
