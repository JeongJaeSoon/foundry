"""0.1.172: a quieter `all` stream.

Pressure prints one line per danger episode (3 danger samples in a row; the episode ends after 5 that are not), sync
one line per target per lag episode (a probe line every 45 min while its mcp-reconnect to-do is open, again when more
units lag, at most every 15 min), events and late scheduled asks once per foreman session (recorded by the stream that
holds its instance, whatever FOUNDRY_ROLE says), an auth resume failure once per reason. Lines about things already
done (wait repairs, drops, withdrawn merge requests, closed cards, a stall relaunch, `unit ready` with auto_launch on)
go to watch.log, and so do the events nobody acts on: a card foundry closed as moot, `unit.ready` after it while the
stream launches or resumes the unit, a report from a unit already done or cancelled. A unit left waiting on the owner
by a moot close gets its lead resumed by the sessions stream; it says so only when it cannot. `foundry up --check` adds
pending_events, late_asks and sync_lags. Per-kind streams print as before. merge.approval_waived_repos also matches the
merged PR's own owner/repo, so a registry entry without a slug is waived too. (The heartbeat is test_heartbeat_claimed.)"""

import contextlib
import datetime as dt
import io
import json
import os
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_0125 as t125
import test_lifecycle_01167 as t167
import test_lifecycle_01170 as t170

sys.path.insert(0, tf.SCRIPTS)
import aging  # noqa: E402
import foundrylib as cl  # noqa: E402
import launcher  # noqa: E402
import prefs  # noqa: E402
import sync  # noqa: E402
import watchers  # noqa: E402

OK = {"load_per_cpu": 0.1, "mem_reclaimable_pct": 50, "disk_free_gb": 500, "docker_cpu_pct": 0}
WARN = {**OK, "disk_free_gb": 40}
DANGER = {**OK, "disk_free_gb": 10}
DAY = dt.datetime(2026, 11, 18, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=9)))


class InProc(tf.Base):
    def at(self, minutes):
        self.env["FOUNDRY_NOW"] = (DAY + dt.timedelta(minutes=minutes)).isoformat()

    def env_on(self):
        return mock.patch.dict(os.environ, self.env)

    def cycle(self, kind, quiet=True, claimed=True):
        out = io.StringIO()
        with self.env_on(), contextlib.redirect_stdout(out):
            watchers.run_cycle(kind, prefs.load(), quiet=quiet, claimed=claimed)
        return out.getvalue().splitlines()

    def ops(self, op):
        return [r for r in self.journal() if r["op"] == op]

    def up_check(self):
        rc, out = self.foundry("up", "--check", ok=(0, 1))
        return out


class Pressure(InProc):
    def run_samples(self, samples, start=0, quiet=True):
        lines = []
        for i, s in enumerate(samples):
            self.at(start + i)
            with mock.patch.object(watchers, "sample", return_value=s):
                lines += self.cycle("pressure", quiet=quiet)
        return lines

    def test_flapping_prints_nothing_and_the_level_is_journaled_as_before(self):
        flaps = [DANGER, OK, WARN, DANGER, OK, WARN, DANGER, WARN]
        self.assertEqual(self.run_samples(flaps), [])
        self.assertEqual([r["level"] for r in self.ops("pressure")],
                         ["danger", "ok", "warn", "danger", "ok", "warn", "danger", "warn"])
        with open(os.path.join(self.dir, "watch.log")) as f:
            logged = [json.loads(x)["info"] for x in f if '"info"' in x]
        self.assertEqual(len(logged), 8)

    def test_sustained_danger_prints_once_per_episode(self):
        lines = self.run_samples([DANGER] * 6)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("[foundry pressure] pressure danger for 3+ samples in a row: disk: 10 GB"))
        self.assertIn("`foundry sweep pressure`", lines[0])
        self.assertEqual(self.run_samples([OK] * 4 + [DANGER] * 3, start=6), [])  # 4 calm samples: same episode
        lines = self.run_samples([OK] * 5 + [DANGER] * 2, start=13)
        self.assertEqual(lines, [])  # a new episode, but only 2 danger samples yet
        self.assertEqual(len(self.run_samples([DANGER], start=20)), 1)

    def test_a_per_kind_stream_prints_every_change_at_once(self):
        lines = self.run_samples([DANGER, DANGER, OK], quiet=False)
        self.assertEqual(lines, ["[foundry pressure] pressure danger: disk: 10 GB free",
                                 "[foundry pressure] pressure ok: back to normal"])


class SyncTargets(InProc):
    UNITS = ("u1", "u2", "u3", "u4", "u5")

    def setUp(self):
        super().setUp()
        for uid in self.UNITS:
            self.foundry("unit", "new", "--id", uid, "--title", uid.upper())
        self.queue(*self.UNITS, at=0)

    def queue(self, *uids, at):
        self.at(at)
        with self.env_on():
            for uid in uids:
                cl.append("sync.needed", unit=uid, target="obs", event="manual", text=f"{uid} news", key=f"k-{uid}")

    def todo(self):
        with self.env_on():
            cl.append("owner.todo", kind="mcp-reconnect", target="obs", tid="mcp-reconnect:obs", text="reconnect obs")

    def sync_at(self, minutes, quiet=True):
        self.at(minutes)
        return self.cycle("sync", quiet=quiet)

    # 0.1.174: the `all` stream prints a target's lag only past watchers.SYNC_PRINT_MIN (120), so these run later.
    def test_five_units_behind_on_one_target_are_one_line(self):
        self.assertEqual(self.sync_at(121), ["[foundry sync] sync obs: 5 unit(s) behind, max 121 min (> 30): "
                                             "u1, u2, u3, u4, u5"])
        self.assertEqual(self.sync_at(122), [])
        self.assertEqual(self.sync_at(190), [])
        out = self.up_check()
        self.assertEqual(out["sync_lags"], {"obs": {"units": list(self.UNITS), "max_min": 190}})

    def test_with_the_reconnect_todo_open_only_a_probe_line_every_45_minutes(self):
        self.todo()
        [line] = self.sync_at(40)
        self.assertIn("owner to-do mcp-reconnect:obs is open: drain once to probe the connection", line)
        self.assertEqual(self.sync_at(41) + self.sync_at(84), [])
        self.assertEqual(len(self.sync_at(85)), 1)
        # Reconnected: the probe's drain succeeds, the to-do closes, the queue empties, the stream stays silent.
        self.at(86)
        with self.env_on():
            for b in sync.drain():
                cl.append("sync.done", batch=b["batch"])
            self.assertTrue(all(td["closed"] for td in cl.load()["owner_todos"].values()))
        self.assertEqual(self.sync_at(87), [])
        with open(os.path.join(self.dir, "watch-sync-targets.json")) as f:
            self.assertEqual(json.load(f), {})

    def test_a_failed_drain_is_the_same_episode_and_more_units_are_said_again_rate_limited(self):
        self.assertEqual(len(self.sync_at(125)), 1)
        self.at(130)
        with self.env_on():
            batches = sync.drain()
        self.assertEqual(self.sync_at(131), [])  # in flight: not lagging, still queued
        with self.env_on():
            for b in batches:
                sync.fail(b["batch"], "cloud id not granted")  # an argument error: no to-do
        self.assertEqual(self.sync_at(135), [])  # the lag is back with the same units
        self.foundry("unit", "new", "--id", "u6", "--title", "U6")
        self.queue("u6", at=21)
        self.assertEqual(self.sync_at(136), [])  # u6 is new, but the target was said 11 min ago
        self.assertEqual(self.sync_at(141), ["[foundry sync] sync obs: 6 unit(s) behind, max 141 min (> 30): "
                                             "u1, u2, u3, u4, u5, u6"])
        self.assertEqual(self.sync_at(165), [])

    def test_the_per_kind_sync_stream_says_each_unit(self):
        lines = self.sync_at(40, quiet=False)
        self.assertEqual(lines, [f"[foundry sync] sync {u} obs: 40 min behind (> 30)" for u in self.UNITS])


class Events(t167.AllStream):
    def said_file(self):
        return os.path.join(self.dir, watchers.EVENTS_SAID)

    def test_the_same_events_across_streams_print_once_per_foreman_session(self):
        for eid, kind in (("ev-1", "report"), ("ev-2", "time")):
            self.record("event", eid=eid, unit="alpha", wid=None, kind=kind, ref=None, summary=f"{eid} happened")
        want = ["[foundry all] event alpha report: ev-1 happened", "[foundry all] event alpha time: ev-2 happened"]
        self.assertEqual(self.run_all()[0], want)
        self.assertEqual(self.run_all()[0], [])  # re-armed in the same foreman session
        _, out = self.foundry("watch", "stream", "--kind", "all", "--once")
        self.assertEqual(out.splitlines(), want)  # a one-off run says them, and records nothing
        with open(self.said_file()) as f:
            self.assertEqual(json.load(f), {"session": "S1", "eids": ["ev-1", "ev-2"]})
        self.record("event.consumed", eids=["ev-1"])
        self.record("foreman.current", session="S2", source="clear")
        self.assertEqual(self.run_all()[0], want[1:])  # a new foreman session hears what is still open
        with open(self.said_file()) as f:
            self.assertEqual(json.load(f), {"session": "S2", "eids": ["ev-2"]})

    def test_once_does_not_persist_and_up_check_lists_every_pending_event(self):
        with mock.patch.dict(os.environ, self.env):  # at FOUNDRY_NOW, as `up --check` reads the clock
            cl.append("event", eid="ev-1", unit="alpha", wid=None, kind="report", ref=None, summary="done")
        self.foundry("watch", "stream", "--kind", "all", "--once")
        self.assertFalse(os.path.exists(self.said_file()))
        self.assertEqual(len(self.run_all()[0]), 1)
        _, out = self.foundry("up", "--check", ok=(1,))
        self.assertEqual(out["pending_events"], [{"eid": "ev-1", "unit": "alpha", "kind": "report", "age_min": 0}])


class LateAsks(t125.WaitingPRs):
    def setUp(self):
        super().setUp()
        self.record("outbox.add", oid="ob-s", unit="alpha", channel="C1", thread=None, kind="review-ask",
                    text="review please", prs=[t125.REF], to=["U1"])
        self.record("outbox.done", oid="ob-s", sent_ts="Dr0CL3AN8TB2", post_at="2026-11-17T09:00:00+09:00")
        self.at("2026-11-18T12:00:00+09:00")

    def age(self, dedupe=True):
        with mock.patch.dict(os.environ, self.env):
            lines = aging.pr_cycle(prefs.load(), dedupe=dedupe)
            while watchers.AFTER_PRINT:
                watchers.AFTER_PRINT.pop(0)()
        return [x for x in lines if "scheduled ask" in x]

    def test_a_late_scheduled_ask_is_said_once_per_foreman_session(self):
        self.assertEqual(len(self.age()), 1)
        self.assertEqual(self.age(), [])
        self.assertEqual(len(self.age(dedupe=False)), 1)  # a per-kind stream or `foundry pr age`: as before
        self.record("foreman.current", session="S2", source="startup")
        self.assertEqual(len(self.age()), 1)
        _, out = self.foundry("up", "--check", ok=(1,))
        self.assertEqual(out["late_asks"], [{"oid": "ob-s", "prs": [t125.REF], "post_at": "2026-11-17T09:00:00+09:00"}])


class Stalls(InProc):
    def respond(self, found, st=None):
        with self.env_on():
            return watchers.respond("alpha", found, st or {}, cl.now(), prefs.load())

    def test_nudge_and_triage_print_a_relaunch_is_info(self):
        _, lines = self.respond(("no_progress", "no tool result or text for 20 min", 20))
        self.assertEqual([isinstance(x, watchers.Info) for x in lines], [False, False])
        self.assertIn("recover nudge", lines[1])
        _, lines = self.respond(("repeat_error", "denied", 3))
        self.assertIn("recover triage", lines[1])
        self.assertNotIsInstance(lines[1], watchers.Info)
        with mock.patch.object(launcher, "relaunch", return_value={"resumed": "lead-alpha"}):
            recs, lines = self.respond(("api_loop", "2 model requests", 2))
        self.assertIn(("relaunch", watchers.WRITE_IN_PARTS),
                      [(r["action"], r["note"]) for op, r in recs if op == "stall.recover"])
        self.assertEqual([isinstance(x, watchers.Info) for x in lines], [True, True])

    def test_an_auth_resume_failure_is_recorded_once_per_reason(self):
        st = {"active": True, "kind": "auth", "actions": [{"action": "owner_step"},
                                                          {"action": "resume_failed", "note": "worktree gone"}]}
        with mock.patch.object(launcher, "gateway_env", return_value=({}, [])), \
                mock.patch.object(launcher, "resume", return_value=(2, {"error": "worktree gone"})) as resume:
            recs, lines = self.respond(("auth", "401", 1), st)
            self.assertEqual((recs, lines), ([], []))
            resume.return_value = (6, {"held": {"reason": "cap: 8 working sessions"}})
            recs, lines = self.respond(("auth", "401", 1), st)
            self.assertEqual(resume.call_count, 2)  # retried every cycle
        self.assertEqual([r["note"] for _, r in recs], ["held: cap: 8 working sessions"])
        self.assertEqual(len(lines), 1)

    def test_unit_ready_is_info_only_with_auto_launch_on(self):
        def ready(auto):
            p = dict(prefs.load(), auto_launch=auto)
            with self.env_on(), mock.patch.object(launcher, "refresh", return_value=[]), \
                    mock.patch.object(watchers, "scan_due", return_value=False), \
                    mock.patch("graph.apply_resolve", return_value=[("unit.ready", {"unit": "alpha"})]):
                _, lines = watchers.cycle_sessions(cl.now(), p)
            return [x for x in lines if x.startswith("unit alpha ready")]
        self.assertIsInstance(ready(True)[0], watchers.Info)
        self.assertNotIsInstance(ready(False)[0], watchers.Info)

    def test_wait_repairs_drops_withdrawals_and_closed_cards_are_info(self):
        snap = {"units": {"alpha": {"status": "waiting_others", "waits": [
            {"wid": "ci:x", "kind": "ci", "ref": "o/r#5", "note": "ci at abcdef1"}]}}}
        pr = {"state": "OPEN", "headRefOid": "1234567" + "0" * 33, "reviewRequests": [{"login": "bob"}]}
        _, lines = aging.wait_repairs(snap, {"o/r#5": ("alpha", pr)})
        self.assertEqual(len(lines), 2)  # registered, re-pinned: cycle_github wraps them as Info
        with self.env_on(), mock.patch.object(aging, "card_drops", return_value=[("o/r#5", "d-1")]), \
                mock.patch.object(aging, "moot_merges", return_value=[("r-1", "o/r#5", "MERGED")]), \
                mock.patch("decide.moot_records", return_value=[("decide.close", {"id": "d-2", "moot": "pr merged"})]):
            lines = aging.pr_cycle(prefs.load())
        self.assertEqual([(x.split(":")[0], isinstance(x, watchers.Info)) for x in lines],
                         [("pr o/r#5", True), ("approval r-1", True), ("card d-2", True)])


class SaidByClaim(Events):
    def test_the_said_list_follows_the_claimed_stream_not_the_role(self):
        self.env.pop("FOUNDRY_ROLE", None)  # a foreman started by hand
        self.record("event", eid="ev-1", unit="alpha", wid=None, kind="report", ref=None, summary="news")
        self.assertEqual(len(self.run_all()[0]), 1)
        with open(self.said_file()) as f:
            self.assertEqual(json.load(f), {"session": "S1", "eids": ["ev-1"]})
        os.remove(self.said_file())
        self.env["FOUNDRY_ROLE"] = "foreman"  # the foreman's own one-off run still records nothing
        self.foundry("watch", "stream", "--kind", "all", "--once")
        self.assertFalse(os.path.exists(self.said_file()))


class MootQuiet(t167.AllStream):
    """A card on alpha hinges on o/r#5; the PR merges, foundry closes the card as moot, alpha is ready again and
    waits on the owner for nothing."""

    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="bg-1",
                    session_id="sid-1", cwd=self.dir)
        self.record("session.state", name="lead-alpha", state="stopped")
        self.record("unit.status", id="alpha", status="waiting_owner")
        self.record("decide.open", id="d-1", unit="alpha", question="merge or wait?", key="alpha:merge",
                    options=[{"key": "A", "label": "merge"}], refs=["pr:o/r#5"])
        self.record("unit.block", unit="alpha", refs=["decision:d-1"])

    def close(self, now, p, **_):
        if self.ran.count("github") == 1:
            import decide
            self.assertEqual(decide.close_moot(live={"o/r#5": "MERGED"}), ["d-1"])
        return [], []

    def flow(self, auto_launch=True, resume=(0, {"resumed": "lead-alpha"}), park=True):
        def sessions(now, p, **kw):
            return watchers.cycle_sessions(now, dict(p, auto_launch=auto_launch, park_waiting_leads=park), **kw)
        with mock.patch.dict(os.environ, self.env):
            p = dict(prefs.load(), auto_launch=auto_launch, park_waiting_leads=park)
        with mock.patch.object(watchers, "_p", return_value=p), \
                mock.patch.object(launcher, "refresh", return_value=[]), \
                mock.patch.object(watchers, "scan_due", return_value=False), \
                mock.patch.object(launcher, "stop_session", return_value={"stopped": "lead-alpha"}) as stop, \
                mock.patch.object(launcher, "resume", return_value=resume) as res:
            lines, _ = self.run_all({"github": self.close, "sessions": sessions})
        return lines, res, stop

    def logged(self):
        with open(os.path.join(self.dir, "watch.log")) as f:
            return [json.loads(x)["info"] for x in f if '"info"' in x]

    def test_the_moot_close_its_ready_event_and_the_resume_are_info(self):
        lines, res, stop = self.flow()
        self.assertEqual(lines, [])
        res.assert_called_once_with("alpha")
        stop.assert_not_called()  # the lead was stopped already
        logged = self.logged()
        self.assertTrue(any(x.startswith("event alpha decision.answered: d-1 answered moot") and "by foundry" in x
                            for x in logged), logged)
        self.assertIn("event alpha unit.ready: unit alpha is ready: its last blocker resolved", logged)
        self.assertIn("unit alpha waiting_owner: card d-1 closed moot: resumed lead-alpha", logged)
        snap = self.snap()
        self.assertEqual([i["iid"] for i in snap["units"]["alpha"]["inbox"]], ["mot-d-1"])
        # Logged, not consumed: a parked lead still wakes on them and its brief lists them.
        self.assertEqual(sorted(e["kind"] for e in snap["events"] if not e["consumed"]),
                         ["decision.answered", "unit.ready"])

    def test_an_idle_lead_is_stopped_first(self):
        self.record("session.state", name="lead-alpha", state="idle")
        lines, res, stop = self.flow()
        self.assertEqual(lines, [])
        stop.assert_called_once_with("lead-alpha", "card d-1 closed moot: resume")
        res.assert_called_once_with("alpha")

    def test_with_auto_launch_off_the_ready_event_prints(self):
        lines, _, _ = self.flow(auto_launch=False)
        self.assertEqual(lines, ["[foundry all] event alpha unit.ready: unit alpha is ready: its last blocker resolved"])

    def test_a_running_lead_is_not_resumed_and_its_line_waits_for_it(self):
        # 0.1.174: while the lead session is live the `all` stream logs the line instead (test_lifecycle_01174).
        self.record("session.bind", name="lead-alpha", session_id="sid-1")
        self.record("session.state", name="lead-alpha", state="running")
        lines, res, _ = self.flow()
        res.assert_not_called()
        self.assertEqual(lines, [])
        held = [x for x in self.logged() if "waits on nothing that will move it" in x]
        self.assertTrue(held, self.logged())
        self.assertIn("(card d-1 closed moot; resume not done: its lead lead-alpha is running: message it)", held[0])
        self.assertIn("[held: lead lead-alpha is running]", held[0])

    def test_without_park_waiting_leads_the_lead_is_not_resumed(self):
        lines, res, stop = self.flow(park=False)
        res.assert_not_called()
        stop.assert_not_called()
        self.assertEqual(len(lines), 1)
        self.assertIn("unit alpha waiting_owner waits on nothing that will move it", lines[0])

    def test_a_second_stuck_episode_for_the_same_card_is_said_not_resumed(self):
        _, res, _ = self.flow()
        res.assert_called_once_with("alpha")
        os.remove(os.path.join(self.dir, "watch-stuck.json"))  # the episode ended and a new one began
        with mock.patch.dict(os.environ, self.env), \
                mock.patch.object(launcher, "stop_session") as stop, \
                mock.patch.object(launcher, "resume", return_value=(0, {"resumed": "lead-alpha"})) as res2:
            lines = watchers.stuck_lines({"park_waiting_leads": True})
        res2.assert_not_called()
        stop.assert_not_called()
        self.assertEqual(len(lines), 1)
        self.assertIn("resume not done: already resumed once for card d-1", lines[0])

    def test_an_unrelated_later_unit_ready_is_not_swallowed(self):
        self.flow()
        snap = self.snap()
        ready = {"kind": "unit.ready", "unit": "alpha", "ts": "2000-01-01T00:00:00+00:00"}
        p = {"auto_launch": True}
        self.assertTrue(watchers.quiet_event(snap, dict(ready, ts="9999-01-01T00:00:00+00:00"), p))
        self.assertFalse(watchers.quiet_event(snap, ready, p))

    def test_a_held_resume_is_said(self):
        lines, res, _ = self.flow(resume=(6, {"held": {"reason": "cap: 8 working sessions"}}))
        res.assert_called_once_with("alpha")
        self.assertEqual(len(lines), 1)
        self.assertIn("resume not done: cap: 8 working sessions", lines[0])

    def test_a_per_kind_sessions_stream_prints_the_resume(self):
        import decide
        with mock.patch.dict(os.environ, self.env):
            decide.close_moot(live={"o/r#5": "MERGED"})
            p = prefs.load()
        with mock.patch.object(launcher, "refresh", return_value=[]), \
                mock.patch.object(watchers, "scan_due", return_value=False), \
                mock.patch.object(launcher, "resume", return_value=(0, {"resumed": "lead-alpha"})), \
                mock.patch.dict(os.environ, self.env), contextlib.redirect_stdout(io.StringIO()) as out:
            watchers.run_cycle("sessions", p, quiet=False)
        self.assertIn("[foundry sessions] unit alpha waiting_owner: card d-1 closed moot: resumed lead-alpha",
                      out.getvalue().splitlines())

    def test_an_owner_answer_still_prints(self):
        self.record("decide.answer", id="d-1", key="A", by="owner")
        lines, _ = self.run_all()
        self.assertEqual(lines, ["[foundry all] event alpha decision.answered: d-1 answered A (merge) by owner: "
                                 "merge or wait?"])


class ClosedReports(t167.AllStream):
    def test_a_report_from_a_closed_unit_is_info_and_an_open_ones_prints(self):
        for uid in ("alpha", "beta", "gamma"):
            self.foundry("unit", "new", "--id", uid, "--title", uid)
        self.record("unit.status", id="alpha", status="done")
        self.record("unit.status", id="gamma", status="cancelled")
        self.record("unit.report", id="alpha", text="Done after foreman verify", eid="ev-a")
        self.record("unit.report", id="gamma", text="Closed.", eid="ev-g")
        self.record("unit.report", id="beta", text="PR opened, waiting on review", eid="ev-b")
        lines, _ = self.run_all()
        self.assertEqual(lines, ["[foundry all] event beta report: PR opened, waiting on review"])
        with open(os.path.join(self.dir, "watch.log")) as f:
            logged = [json.loads(x)["info"] for x in f if '"info"' in x]
        self.assertEqual(logged, ["event alpha report: Done after foreman verify", "event gamma report: Closed."])
        _, out = self.foundry("up", "--check", ok=(0, 1))
        self.assertEqual(sorted(e["eid"] for e in out["pending_events"]), ["ev-a", "ev-b", "ev-g"])


class ReportOrder(t167.AllStream):
    def test_only_a_report_written_after_the_close_is_info(self):
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        with mock.patch.dict(os.environ, {"FOUNDRY_NOW": "2026-12-10T10:00:00+09:00"}):
            self.record("unit.report", id="alpha", text="Final findings", eid="ev-1")
        with mock.patch.dict(os.environ, {"FOUNDRY_NOW": "2026-12-10T10:05:00+09:00"}):
            self.record("unit.status", id="alpha", status="done")
        with mock.patch.dict(os.environ, {"FOUNDRY_NOW": "2026-12-10T10:10:00+09:00"}):
            self.record("unit.report", id="alpha", text="Confirmed done", eid="ev-2")
        lines, _ = self.run_all()
        self.assertEqual(lines, ["[foundry all] event alpha report: Final findings"])
        with open(os.path.join(self.dir, "watch.log")) as f:
            logged = [json.loads(x)["info"] for x in f if '"info"' in x]
        self.assertEqual(logged, ["event alpha report: Confirmed done"])


class WaivedSlug(t170.ApprovalWaiver):
    def test_a_registry_entry_without_a_slug_matches_by_the_prs_own_repo(self):
        with open(os.path.join(self.dir, "repos.json")) as f:
            repos = json.load(f)
        del repos["webapp"]["slug"]  # found through the name part of example-org/webapp
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump(repos, f)
        self.unwaived()
        self.waive("Example-Org/*")
        self.assertIsNone(self.merge())
        self.waive("Other-Org/*")
        self.assertIn("not approved", self.reason(self.merge()))


def load_tests(loader, tests, pattern):  # subclasses of other tests' bases: only their own tests, not the inherited ones
    suite = unittest.TestSuite()
    for cls in (Pressure, SyncTargets, Events, SaidByClaim, MootQuiet, ClosedReports, ReportOrder, LateAsks, Stalls, WaivedSlug):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
