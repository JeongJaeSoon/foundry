"""0.1.202: a second session with the foreman's role never takes the recorded foreman's place while that one runs, on any
start but /clear (0.1.135 kept off a resume only). A `claude -p` run from the foreman's shell inherits FOUNDRY_ROLE:
recorded as current, it made the real foreman stale, and an idle one was stopped by the prune of that same start."""

import json
import os
import unittest

import test_lifecycle_01119 as t119
from test_lifecycle_01119 import agent

import foundrylib as cl

SECOND = "S9"


class SecondForeman(t119.Prune):
    def start(self, source="startup", sid=SECOND, **inp):
        """A session that is the foreman's by the inherited variable alone, unless inp names an agent."""
        old = dict(self.env)
        self.env["FOUNDRY_ROLE"] = "foreman"
        try:
            self.hook("SessionStart", session_id=sid, source=source, **inp)
        finally:
            self.env = old

    def current(self):
        return self.snap()["foreman_current"]["session"]

    def defs(self):
        return len([r for r in self.journal() if r.get("op") == "foreman.def"])

    def no_listing(self):
        with open(self.data, "w") as f:
            json.dump({"agents_fail_dirs": [os.environ.get("CLAUDE_CONFIG_DIR") or ""]}, f)

    def runs_as(self, sid, proc):
        """The recorded process of a foreman session."""
        self.record("session.foundry", session=sid, source="startup", role="foreman", unit=None, proc=proc)

    def own_process(self, pid=None):
        """A process that is alive for the whole test: this one, or its parent."""
        pid = pid or os.getpid()
        return [pid, " ".join(cl._ps(pid, "lstart=").split())]

    def test_an_inherited_role_never_takes_over_or_stops_a_live_foreman(self):
        for state in ("idle", "busy"):
            for name in ("foreman", "x"):
                for source in ("startup", "resume", "compact"):
                    self.listing([agent("S1", state), agent(SECOND, "busy", name=name)])
                    defs = self.defs()
                    self.start(source)
                    self.assertEqual((self.current(), self.stops()), ("S1", []), (state, name, source))
                    self.assertEqual(self.defs(), defs)

    def test_a_later_prune_leaves_the_live_foreman_alone(self):
        self.listing([agent("S1", "idle"), agent(SECOND, "busy")])
        self.start()
        out = self.cli("foreman", "prune")
        self.assertEqual((self.current(), self.stops()), ("S1", []))
        self.assertEqual([x["session"] for x in out["stale"]], [SECOND])  # the second one is the stale one
        self.listing([agent("S1", "idle"), agent(SECOND, "idle")])
        self.cli("foreman", "prune")
        self.assertEqual(self.stops(), [["stop", SECOND]])

    def test_agent_foreman_started_twice_keeps_the_first(self):
        self.listing([agent("S1", "idle"), agent(SECOND, "busy")])
        self.start(agent_type="foundry:foreman")
        self.assertEqual((self.current(), self.stops()), ("S1", []))

    def test_a_new_start_takes_over_when_no_foreman_is_alive(self):
        for listing in ([agent(SECOND, "busy")], [agent("S1", state="stopped"), agent(SECOND, "busy")]):
            self.record("foreman.current", session="S1")
            self.listing(listing)
            defs = self.defs()
            self.start(agent_type="foundry:foreman")
            self.assertEqual((self.current(), self.defs()), (SECOND, defs + 1))
        self.assertEqual(self.stops(), [])

    def test_clear_still_takes_over(self):
        self.listing([agent("S1", "idle"), agent("S5", "busy")])
        self.start("clear", sid="S5", agent_type="foundry:foreman")
        self.assertEqual((self.current(), self.stops()), ("S5", [["stop", "S1"]]))

    def test_a_clear_is_told_by_its_process(self):
        foreman, other = self.own_process(), self.own_process(os.getppid())
        self.runs_as("S1", foreman)
        self.listing([agent("S1", "idle"), agent(SECOND, "busy")])
        self.env["FOUNDRY_TEST_ANCESTORS"] = json.dumps([other])  # the second session clears itself
        self.start("clear")
        self.assertEqual((self.current(), self.stops()), ("S1", []))
        self.listing([agent("S5", "idle")])
        self.env["FOUNDRY_TEST_ANCESTORS"] = json.dumps([foreman])  # the foreman clears itself: same process, new id
        self.start("clear", sid="S5")
        self.assertEqual(self.current(), "S5")

    def test_without_a_listing_the_recorded_process_tells(self):
        self.no_listing()
        self.runs_as("S1", self.own_process())
        self.start()
        self.assertEqual(self.current(), "S1")
        self.runs_as("S1", [99999999, "Mon Jan  1 00:00:00 2001"])  # that process is gone
        self.start()
        self.assertEqual(self.current(), SECOND)

    def test_a_live_foreman_missing_from_the_listing_keeps_its_place(self):
        self.runs_as("S1", self.own_process())
        self.listing([agent(SECOND, "busy")])
        self.start()
        self.assertEqual((self.current(), self.stops()), ("S1", []))

    def test_the_foremans_own_process_may_move_to_another_conversation(self):
        proc = self.own_process()
        self.runs_as("S1", proc)
        self.listing([agent(SECOND, "busy")])
        self.env["FOUNDRY_TEST_ANCESTORS"] = json.dumps([proc])
        self.start("resume")
        self.assertEqual(self.current(), SECOND)


def load_tests(loader, tests, pattern):
    # Only this file's methods: test_lifecycle_01119's own tests are not run again through SecondForeman.
    return unittest.TestSuite(SecondForeman(n) for n in sorted(vars(SecondForeman)) if n.startswith("test_"))
