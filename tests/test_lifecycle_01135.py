"""0.1.135: the current foreman stays the one that runs. An old foreman conversation opened again (SessionStart
source resume) while the recorded foreman is listed as live neither becomes current nor records its definition, so
the running foreman is never counted stale. When the recorded current foreman is not listed as live and exactly one
foreman foundry started is, a prune records that one as current (source "reclaimed"); with several it chooses none.
A prune that cannot tell clears the board's stale count, and the sessions stream refreshes it without stopping."""

import sys
from unittest import TestCase, mock

from test_foundry import ORCH, SCRIPTS
import test_lifecycle_01119 as t119
from test_lifecycle_01119 import agent

sys.path.insert(0, SCRIPTS)
import launcher  # noqa: E402


def snap(current="S1", sessions=("S0", "S1", "S2")):
    return {"foreman_current": {"session": current} if current else None,
            "foreman_sessions": {s: "t" for s in sessions}, "foundry_sessions": {}}


class Pure(TestCase):
    def test_a_resume_keeps_off_only_while_the_recorded_foreman_is_live(self):
        live = [agent("S1", "busy"), agent("S0", "idle")]
        self.assertTrue(launcher.keeps_current(snap(), "S0", live))
        self.assertFalse(launcher.keeps_current(snap(), "S1", live))  # the current one resumed itself
        self.assertFalse(launcher.keeps_current(snap(), "S0", [agent("S0", "idle")]))  # recorded one not listed
        self.assertFalse(launcher.keeps_current(snap(), "S0", [agent("S1", state="stopped")]))
        self.assertFalse(launcher.keeps_current(snap(), "S0", None))
        self.assertFalse(launcher.keeps_current(snap(current=None), "S0", live))

    def test_reclaim_picks_the_only_live_foreman_and_never_one_of_several(self):
        self.assertEqual(launcher.reclaim_current(snap(), [agent("S2", "busy"), agent("X9", "idle")]), "S2")
        self.assertIsNone(launcher.reclaim_current(snap(), [agent("S2", "busy"), agent("S0", "idle")]))
        self.assertIsNone(launcher.reclaim_current(snap(), [agent("S1", "busy"), agent("S2", "busy")]))
        self.assertIsNone(launcher.reclaim_current(snap(), [agent("S2", "busy", name="lead-x")]))
        self.assertIsNone(launcher.reclaim_current(snap(), None))
        self.assertEqual(launcher.reclaim_current(snap(), [agent("S1", state="stopped"), agent("S2", "idle")]), "S2")

    def test_the_sessions_stream_prune_stops_nothing(self):
        state = snap()
        listing = [agent("S1", "busy"), agent("S0", "idle")]
        appended = []
        with mock.patch.object(launcher, "list_agents", return_value=listing), \
                mock.patch.object(launcher.cl, "load", return_value=state), \
                mock.patch.object(launcher.cl, "append", side_effect=lambda op, **f: appended.append((op, f)) or state), \
                mock.patch.object(launcher, "run", side_effect=AssertionError("claude stop ran")):
            out = launcher.prune_foremen(by="sessions", stop=False)
        self.assertEqual(out["stopped"], [])
        self.assertEqual([(x["session"], x["action"]) for x in out["stale"]], [("S0", "stop")])
        self.assertEqual([op for op, _ in appended], ["foreman.prune"])


class Live(t119.Prune):
    def test_an_old_foreman_resumed_while_the_current_runs_stays_off(self):
        self.listing([agent("S1", "idle"), agent("S0", "idle")])
        defs = len([r for r in self.journal() if r.get("op") == "foreman.def"])
        self.hook("SessionStart", session_id="S0", source="resume", **ORCH)
        self.assertEqual(self.snap()["foreman_current"]["session"], "S1")
        self.assertEqual(len([r for r in self.journal() if r.get("op") == "foreman.def"]), defs)
        self.assertEqual(self.stops(), [])

    def test_a_resume_takes_over_when_the_recorded_foreman_is_gone(self):
        self.listing([agent("S0", "busy")])
        self.hook("SessionStart", session_id="S0", source="resume", **ORCH)
        self.assertEqual(self.snap()["foreman_current"]["session"], "S0")

    def test_prune_reclaims_the_only_live_foreman_and_the_board_clears(self):
        self.listing([agent("S1", "busy"), agent("S2", "busy")])
        self.cli("foreman", "prune")
        _, m = self.foundry("board", "--format", "json")
        self.assertEqual(m["stale_foremen"], 1)  # S2 busy: waits
        self.listing([agent("S2", "busy")])  # S1 ended; S2 is the one left running
        self.cli("foreman", "prune")
        cur = self.snap()["foreman_current"]
        self.assertEqual((cur["session"], cur["source"]), ("S2", "reclaimed"))
        _, m = self.foundry("board", "--format", "json")
        self.assertEqual(m["stale_foremen"], 0)
        self.assertEqual(self.stops(), [])

    def test_a_prune_that_cannot_tell_clears_the_stale_count_and_stops_nothing(self):
        self.listing([agent("S1", "busy"), agent("S2", "busy")])
        self.cli("foreman", "prune")
        self.listing([agent("S2", "busy"), agent("S0", "busy")])  # S1 gone, two live: none is chosen
        out = self.cli("foreman", "prune")
        self.assertIn("skipped", out)
        self.assertEqual(self.snap()["foreman_current"]["session"], "S1")
        _, m = self.foundry("board", "--format", "json")
        self.assertEqual(m["stale_foremen"], 0)
        self.assertEqual(self.stops(), [])
