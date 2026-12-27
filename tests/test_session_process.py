"""Which process stands for a session. A background session runs as `claude bg-spare` under `claude bg-pty-host`, under
one daemon all of them share. Until 0.1.202 the daemon was recorded as the session's process: once it was replaced, a
running foreman looked gone, and a second foreman-role session marked its live subagents lost."""

import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import test_foreman_current_01202 as t202
import test_foundry as tf
from test_lifecycle_01119 import agent

import foundrylib as cl
import hook

START = "Sun Dec 27 18:28:05 2026"
GONE = [99999999, "Mon Jan  1 00:00:00 2001"]
SPARE, HOST, DAEMON = [300, START], [200, START], [100, START]


def table(rows):
    """A fake cl._ps over {pid: (ppid, comm, args)}."""
    def ps(pid, fields):
        if int(pid) not in rows:
            return ""
        ppid, comm, args = rows[int(pid)]
        return {"ppid=,lstart=,comm=": f"{ppid} {START} {comm}", "lstart=": START, "args=": args}[fields]
    return ps


ROWS = {100: (1, "/u/bin/claude", "/u/bin/claude daemon run --origin transient"),
        200: (100, "claude bg-pty-host", "claude bg-pty-host --bg-pty-host /tmp/a.sock"),
        300: (200, "claude bg-spare", "claude bg-spare --bg-spare /tmp/a.sock"),
        400: (300, "/bin/zsh", "/bin/zsh -c x"),
        500: (400, "/u/bin/claude", "/u/bin/claude -p hi"),
        600: (1, "/Applications/Claude.app/Contents/MacOS/Claude", "Claude")}


class Ancestors(unittest.TestCase):
    def ancestors(self, parent):
        rows = {**ROWS, os.getpid(): (parent, "python3", "python3 hook.py")}
        with mock.patch.object(cl, "_ps", table(rows)), mock.patch.dict(os.environ):
            os.environ.pop("FOUNDRY_TEST_ANCESTORS", None)
            return cl.claude_ancestors()

    def test_a_background_session_is_its_own_process_not_the_daemon(self):
        self.assertEqual(self.ancestors(400), [SPARE, HOST, DAEMON])

    def test_a_session_started_from_a_session_comes_first(self):
        self.assertEqual(self.ancestors(500)[:2], [[500, START], SPARE])

    def test_another_program_is_no_session(self):
        self.assertEqual(self.ancestors(600), [])

    def test_only_the_daemon_is_the_daemon(self):
        with mock.patch.object(cl, "_ps", table(ROWS)):
            self.assertEqual([p for p in (*ROWS, 999) if cl.is_claude_daemon(p)], [100])

    def test_a_start_time_reads_the_same_under_any_locale(self):
        plain = cl._ps(os.getpid(), "lstart=")
        with mock.patch.dict(os.environ, {"LC_ALL": "ja_JP.UTF-8", "LANG": "ja_JP.UTF-8"}):
            self.assertEqual(cl._ps(os.getpid(), "lstart="), plain)
            self.assertFalse(hook.proc_gone([os.getpid(), " ".join(plain.split())]))


class ForemanRunning(unittest.TestCase):
    def running(self, procs, own=None):
        snap = {"foreman_current": {"session": "S1"}, "foundry_sessions": {"S1": {"procs": procs}}}
        with mock.patch.object(cl, "_ps", table(ROWS)):
            return hook.foreman_running(snap, "S9", own)

    def test_a_recorded_daemon_says_nothing_about_the_foreman(self):
        self.assertTrue(self.running([SPARE, HOST, DAEMON]))
        self.assertFalse(self.running([DAEMON]))  # recorded by 0.1.202 or before
        self.assertFalse(self.running([DAEMON], own=SPARE))  # so that foreman's own /clear still takes over
        self.assertFalse(self.running([GONE, HOST, DAEMON]))  # the foreman ended, the daemon runs on

    def test_two_background_sessions_are_told_apart(self):
        self.assertTrue(self.running([SPARE, HOST, DAEMON], own=[301, START]))
        self.assertFalse(self.running([SPARE, HOST, DAEMON], own=SPARE))


class SecondSession(t202.SecondForeman):
    def dispatcher(self):
        self.spawn("foundry:dispatcher", **tf.ORCH)
        self.hook("SubagentStart", session_id="S1", agent_id="D1", agent_type="foundry:dispatcher")

    def spawn(self, target, **who):
        return self.hook("PreToolUse", tool_name="Agent", tool_input={"subagent_type": target, "prompt": "x"}, **who)

    def status(self):
        return self.snap()["agents"]["D1"]["status"]

    def test_a_second_session_never_marks_the_live_foremans_subagents_lost(self):
        self.dispatcher()
        self.runs_as("S1", GONE)  # the recorded process is a daemon that was replaced; the foreman runs on
        self.listing([agent("S1", "busy"), agent(t202.SECOND, "busy")])
        for source in ("startup", "resume"):
            self.start(source)
            self.assertEqual((self.current(), self.status()), ("S1", "running"), source)
        self.assertEqual([e for e in self.snap()["events"] if e["kind"] == "agent.lost"], [])

    def test_a_real_new_foreman_still_marks_them(self):
        self.dispatcher()
        self.runs_as("S1", GONE)
        self.listing([agent(t202.SECOND, "busy")])
        self.start()
        self.assertEqual((self.current(), self.status()), (t202.SECOND, "lost"))

    def test_the_owner_check_still_knows_every_claude_process_above_a_session(self):
        self.env["FOUNDRY_TEST_ANCESTORS"] = json.dumps([SPARE, HOST, DAEMON])
        self.start(sid="S7")
        self.assertEqual(self.snap()["foundry_sessions"]["S7"]["procs"], [SPARE, HOST, DAEMON])
        code = "import foundrylib as cl; print(cl.in_foundry_session())"
        for above, want in (([SPARE], "True"), ([DAEMON], "True"), ([[42, START]], "False")):
            r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tf.SCRIPTS,
                               env={**{k: v for k, v in self.env.items() if k != "CLAUDE_CODE_SESSION_ID"},
                                    "FOUNDRY_TEST_ANCESTORS": json.dumps(above)})
            self.assertEqual(r.stdout.strip(), want, r.stderr)


def load_tests(loader, tests, pattern):
    # Only this file's methods: SecondForeman's own tests are not run again through SecondSession.
    return unittest.TestSuite(c(n) for c in (Ancestors, ForemanRunning, SecondSession)
                              for n in sorted(vars(c)) if n.startswith("test_"))
