"""0.1.195: the battery stop. Work goes on when the cord is out; below battery.stop_pct nothing starts, running leads park
at a safe point, the owner is told once, and AC power or battery.resume_pct brings everything back."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import test_launcher
from test_foundry import SCRIPTS, Base

sys.path.insert(0, SCRIPTS)
import battery  # noqa: E402
import prefs  # noqa: E402

CONF = {"enabled": True, "stop_pct": 30, "resume_pct": 40, "keep_awake": True}


class Rule(unittest.TestCase):
    def test_stop_and_resume_levels(self):
        def ev(held, pct, ac=False):
            return battery.evaluate(held, {"pct": pct, "ac": ac}, CONF)
        self.assertFalse(ev(False, 100))
        self.assertFalse(ev(False, 30))  # below 30, not at it
        self.assertTrue(ev(False, 29))
        self.assertTrue(ev(True, 39))
        self.assertFalse(ev(True, 40))
        self.assertFalse(ev(True, 5, ac=True))
        self.assertFalse(ev(False, 5, ac=True))

    def test_an_unreadable_battery_changes_nothing_and_off_means_off(self):
        self.assertTrue(battery.evaluate(True, None, CONF))
        self.assertFalse(battery.evaluate(False, None, CONF))
        self.assertFalse(battery.evaluate(True, {"pct": 3, "ac": False}, CONF | {"enabled": False}))

    def test_pmset_output(self):
        def read(text):
            done = subprocess.CompletedProcess([], 0, text, "")
            with mock.patch.dict(os.environ, {"FOUNDRY_BATTERY_FAKE": ""}), mock.patch.object(sys, "platform", "darwin"), \
                    mock.patch.object(subprocess, "run", return_value=done):
                return battery.read()
        line = " -InternalBattery-0 (id=1)\t{}%; {}; 3:10 remaining present: true\n"
        self.assertEqual(read("Now drawing from 'Battery Power'\n" + line.format(28, "discharging")),
                         {"pct": 28, "ac": False})
        self.assertEqual(read("Now drawing from 'AC Power'\n" + line.format(9, "charging")), {"pct": 9, "ac": True})
        self.assertIsNone(read("Now drawing from 'AC Power'\n"))  # a desktop: no battery line

    def test_prefs_refuse_levels_that_cannot_work(self):
        self.assertEqual(prefs.validate({"battery": {"stop_pct": 20}}), [])
        self.assertTrue(prefs.validate({"battery": {"stop_pct": 40}}))
        self.assertTrue(prefs.validate({"battery": {"resume_pct": 101}}))


class Stop(test_launcher.Launcher):
    """alpha has a running lead; beta is queued."""

    for _name in [n for n in dir(test_launcher.Launcher) if n.startswith("test_")]:
        locals()[_name] = None  # the harness only

    def setUp(self):
        super().setUp()
        self.notes = os.path.join(self.dir, "notes.txt")
        script = os.path.join(self.dir, "notify.py")
        with open(script, "w") as f:
            f.write(f"import sys\nopen({self.notes!r}, 'a').write(sys.argv[-1] + '\\n')\n")
        self.env["FOUNDRY_NOTIFY_CMD"] = f"{sys.executable} {script}"
        self.agent("busy")
        self.foundry("unit", "launch", "alpha")
        self.lead = {"FOUNDRY_ROLE": "line-lead", "FOUNDRY_UNIT": "alpha"}

    def agent(self, status):
        self.claude({"bg_id": "a1b2", "resume_id": "a1b2",
                     "agents": [{"id": "a1b2", "name": "lead-alpha", "kind": "bg", "sessionId": "S-alpha",
                                 "status": status}]})

    def power(self, pct, ac=False):
        self.env["FOUNDRY_BATTERY_FAKE"] = json.dumps({"pct": pct, "ac": ac})
        return self.foundry("watch", "stream", "--kind", "pressure", "--once")[1] or ""

    def sessions(self):
        return self.foundry("watch", "stream", "--kind", "sessions", "--once")[1] or ""

    def tool(self, name, **ti):
        with mock.patch.dict(self.env, self.lead):
            return self.hook("PreToolUse", session_id="S-alpha", agent_type="foundry:line-lead", tool_name=name,
                             tool_input=ti)

    def told(self):
        if not os.path.exists(self.notes):
            return []
        with open(self.notes) as f:
            return f.read().splitlines()

    def test_unplugged_above_the_level_nothing_changes(self):
        self.power(31)
        self.assertFalse(self.snap()["battery"]["hold"])
        self.assertEqual(self.foundry("next", "--json")[1][0]["unit"], "beta")
        self.assertIsNone(self.tool("Read", file_path="/x"))

    def test_the_stop_holds_launches_and_tells_the_owner_once(self):
        self.power(29)
        self.power(28)
        self.power(35)  # not back at the resume level
        self.assertEqual(len(self.told()), 1)
        self.assertEqual(self.foundry("next", "--json")[1], [])
        _, out = self.foundry("unit", "launch", "beta", ok=(6,))
        self.assertIn("battery stop: 35%", out["held"]["reason"])
        self.env["FOUNDRY_BATTERY_FAKE"] = json.dumps({"pct": 35, "ac": True})
        self.foundry("unit", "launch", "beta")  # the cord went in: measured again, not refused on the old record

    def test_a_running_lead_is_told_and_starts_nothing_new(self):
        self.power(20)
        said = self.tool("Read", file_path="/x")["hookSpecificOutput"]
        self.assertNotIn("permissionDecision", said)
        self.assertIn("wait add alpha --kind battery", said["additionalContext"])
        self.assertIsNone(self.tool("Read", file_path="/x"))  # not on every call
        for name, ti in (("Agent", {"subagent_type": "foundry:hand", "prompt": "KIND: impl\nx"}),
                         ("Bash", {"command": "gh pr merge 5 -R example-org/app --match-head-commit abc1234"})):
            out = self.tool(name, **ti)["hookSpecificOutput"]
            self.assertEqual(out["permissionDecision"], "deny")
            self.assertIn("battery stop", out["permissionDecisionReason"])

    def test_no_stop_in_the_middle_of_a_deploy_or_a_check(self):
        self.power(20)
        self.record("lock.take", name="argo:app-prod", unit="alpha")
        self.foundry("wait", "add", "alpha", "--kind", "battery", ok=(2,))
        self.record("lock.release", name="argo:app-prod", unit="alpha")
        self.record("wait.monitor", unit="alpha", what="dev check", until="2026-11-18T10:20:00+09:00")
        self.foundry("wait", "add", "alpha", "--kind", "battery", ok=(2,))
        self.record("wait.monitor", unit="alpha", what="dev check", until="2026-11-18T09:20:00+09:00")
        self.foundry("wait", "add", "alpha", "--kind", "battery")
        self.record("lock.take", name="argo:app-prod", unit="alpha")  # taken after: still not stopped
        self.agent("idle")
        self.sessions()
        self.assertEqual(self.snap()["sessions"]["lead-alpha"]["state"], "idle")

    def test_park_and_come_back(self):
        self.power(20)
        self.foundry("wait", "add", "alpha", "--kind", "battery")
        self.agent("idle")
        self.sessions()
        s = self.snap()
        self.assertEqual(s["sessions"]["lead-alpha"]["state"], "stopped")
        self.assertIsNotNone(s["units"]["alpha"]["handoff"]["ts"])
        n = len(self.bg_calls())
        self.sessions()
        self.assertEqual(len(self.bg_calls()), n)  # nothing resumes while it holds
        self.power(40)
        u = self.snap()["units"]["alpha"]
        self.assertEqual(u["waits"], [])
        self.assertTrue(u["inbox"][-1]["iid"].startswith("bat-"))
        self.agent("idle")
        self.sessions()
        self.assertGreater(len(self.bg_calls()), n)
        self.assertEqual(len(self.told()), 1)

    def test_no_battery_wait_without_a_stop(self):
        self.foundry("wait", "add", "alpha", "--kind", "battery", ok=(2,))

    def test_the_board_says_it_everywhere(self):
        self.power(20)
        _, m = self.foundry("board", "--format", "json")
        self.assertTrue(m["battery"]["hold"])
        self.assertIn(m["battery"]["text"], self.foundry("board")[1])
        with open(self.foundry("board", "--format", "html")[1].strip()) as f:
            self.assertIn("20%", f.read())


class Awake(Base):
    def snap_with(self, state, hold=False, monitor=None):
        return {"battery": {"hold": hold}, "units": {"a": {"id": "a", "monitor_wait": monitor}},
                "sessions": {"lead-a": {"unit": "a", "state": state, "bg_id": "b"}}}

    def test_only_while_leads_work_and_nothing_stops_them(self):
        p = {"battery": CONF}
        self.assertTrue(battery.wants_awake(self.snap_with("running"), p))
        self.assertFalse(battery.wants_awake(self.snap_with("idle"), p))
        self.assertTrue(battery.wants_awake(self.snap_with("idle", monitor={"until": "2999-01-01T00:00:00+09:00"}), p))
        self.assertFalse(battery.wants_awake(self.snap_with("stopped"), p))
        self.assertFalse(battery.wants_awake(self.snap_with("running", hold=True), p))
        self.assertFalse(battery.wants_awake(self.snap_with("running"), {"battery": CONF | {"keep_awake": False}}))

    def test_one_process_started_and_released(self):
        cmd = f"{sys.executable} -c 'import time; time.sleep(60)'"
        with mock.patch.dict(os.environ, {"FOUNDRY_CAFFEINATE": cmd}):
            self.assertTrue(battery.keep_awake(self.snap_with("running"), {"battery": CONF}))
            proc = battery._AWAKE["proc"]
            self.addCleanup(lambda: proc.poll() is None and proc.kill())
            self.assertEqual(proc.args[-3:], ["-i", "-w", str(os.getpid())])
            self.assertTrue(battery.keep_awake(self.snap_with("running"), {"battery": CONF}))
            self.assertIs(battery._AWAKE["proc"], proc)
            self.assertFalse(battery.keep_awake(self.snap_with("running", hold=True), {"battery": CONF}))
        self.assertIsNotNone(proc.poll())


if __name__ == "__main__":
    unittest.main()
