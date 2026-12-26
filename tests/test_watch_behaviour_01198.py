"""0.1.198: docs/watch-behaviour.md lists what the foreman's stream does and the test that holds each part. This file checks
the list against the suite and holds the parts no other test did."""

import glob
import os
import re
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01167 as t167
import test_lifecycle_01172 as t172

sys.path.insert(0, tf.SCRIPTS)
import battery  # noqa: E402
import foundrylib as cl  # noqa: E402
import maintenance  # noqa: E402
import prefs  # noqa: E402
import watchers  # noqa: E402

ROW = re.compile(r"`(test_\w+\.py)::(test_\w+)`")


class TheList(unittest.TestCase):
    def test_every_row_names_a_test_that_exists(self):
        with open(os.path.join(tf.ROOT, "docs", "watch-behaviour.md"), encoding="utf-8") as f:
            listed = f.read().split("## What it changes outside")[0]  # the table after it names steps, not tests
        rows = [x for x in listed.splitlines() if x.startswith("| ") and not x.startswith(("| What", "| Pref |", "| ---"))]
        self.assertGreater(len(rows), 30)
        for row in rows:
            named = ROW.findall(row)
            self.assertTrue(named, row)
            for name, test in named:
                with open(os.path.join(tf.ROOT, "tests", name), encoding="utf-8") as f:
                    self.assertIn(f"def {test}(", f.read(), f"{name}::{test}")

    def test_every_cycle_has_a_section(self):
        with open(os.path.join(tf.ROOT, "docs", "watch-behaviour.md"), encoding="utf-8") as f:
            heads = " ".join(x for x in f if x.startswith("## "))
        for kind in watchers.KINDS:
            self.assertIn(kind, heads)


class Loop(t167.AllStream):
    def test_a_pass_runs_every_kind_in_order(self):
        self.run_all(max_minutes=2.3)
        self.assertEqual(self.ran, ["pressure", "github", "sessions", "sync", "stalls"])

    def test_once_holds_nothing(self):
        self.record("event", eid="ev-1", unit="alpha", wid=None, kind="report", ref=None, summary="done")
        for _ in range(2):  # it does not remember that it said this
            self.assertIn("event alpha report: done", self.foundry("watch", "stream", "--kind", "all", "--once")[1])
        self.assertFalse([r for r in self.journal() if r["op"] == "foreman.state"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, watchers.EVENTS_SAID)))
        self.assertFalse(glob.glob(os.path.join(self.streams, "all*")))
        with mock.patch.dict(os.environ, self.env), mock.patch.object(battery, "keep_awake") as awake:
            watchers.cycle_pressure(cl.now(), prefs.load(), quiet=True, claimed=False)
            self.assertFalse(awake.called)
            watchers.cycle_pressure(cl.now(), prefs.load(), quiet=True, claimed=True)
            self.assertTrue(awake.called)


class Pass(t172.InProc):
    def test_the_board_file_follows_a_pass(self):
        path = os.path.join(self.dir, "board.json")
        os.remove(path)  # the foreman's session start wrote one
        with mock.patch.dict(watchers.CYCLES, {"sync": lambda *a, **k: ([], [])}):
            self.cycle("sync", claimed=False)
            self.assertFalse(os.path.exists(path))  # nothing recorded or said
            self.cycle("sync", claimed=True)  # the heartbeat
        self.assertTrue(os.path.exists(path))

    def test_maintenance_skipped_for_a_battery_stop_is_said_when_it_ends(self):
        with self.env_on():
            cl.append("battery", hold=True, pct=20, ac=False)
            cl.append("maintenance.skipped", week=maintenance.week_of(cl.now()))
        self.env["FOUNDRY_BATTERY_FAKE"] = '{"pct": 22, "ac": true}'
        said = [x for x in self.cycle("pressure") if "maintenance was skipped" in x]
        self.assertEqual(len(said), 1)
        self.assertEqual([x for x in self.cycle("pressure") if "maintenance" in x], [])


def load_tests(loader, tests, pattern):  # only this file's own tests, not the inherited ones
    suite = unittest.TestSuite()
    for cls in (TheList, Loop, Pass):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
