"""0.1.201: prefs `wake.mode` exit: the `all` stream runs as a background command and ends after the first pass that printed
anything, so its exit wakes the foreman; quiet hours cost no turn. Both ways run the same cycles, so over the same day they
must print the same lines, each once. The default stays the re-armed Monitor. Also the trial, prefs `wake.compare`."""

import contextlib
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01167 as t167

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import prefs  # noqa: E402
import wake  # noqa: E402
import watchers  # noqa: E402

UNTIL = "foundry watch stream --kind all --until-line"


class Day(t167.AllStream):
    """A scripted day: at given minutes a kind has a line, an event or an Info line for whoever asks next."""

    # minute -> [(kind, "line" | "event" | "info", text)]; two in one pass, one just before a Monitor's deadline (28 min),
    # one while nobody runs, a long quiet stretch, one late
    SCRIPT = {3: [("github", "line", "ci red")], 4: [("sessions", "line", "lost a"), ("sync", "event", "report b")],
              27.6: [("stalls", "line", "stall c")], 28.4: [("sessions", "line", "lost d")], 40: [("github", "info", "green")],
              200: [("pressure", "line", "danger"), ("stalls", "event", "stall e")], 200.1: [("github", "line", "merged f")],
              330: [("sync", "event", "report g")]}
    HOURS = 7

    def play(self, until_line, turn_s=40):
        """Arm, collect, take a turn of turn_s, arm again, for HOURS. Returns (printed lines, wakes, quiet wakes)."""
        clock = t167.Clock()
        start, pending = clock.t, sorted((m, x) for m, xs in self.SCRIPT.items() for x in xs)
        lines, wakes, quiet = [], 0, 0

        def cycle(kind):
            def run(now, p, **_):
                recs, out = [], []
                for item in [i for i in pending if i[1][0] == kind and clock.t - start >= i[0] * 60]:
                    pending.remove(item)
                    _, how, text = item[1]
                    if how == "event":
                        recs.append(("event", {"eid": "ev-" + text, "unit": "u", "wid": None, "kind": "ci", "ref": None,
                                               "summary": text}))
                    out.append(watchers.Info(text) if how == "info" else ("event " if how == "event" else "") + text)
                return recs, out
            return run
        stubs = {k: cycle(k) for k in watchers.KINDS}
        with mock.patch.dict(os.environ, self.env), mock.patch.dict(watchers.CYCLES, stubs), \
                mock.patch.object(watchers, "time", clock):
            while clock.t - start < self.HOURS * 3600:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(watchers.stream("all", until_line=until_line), 0)
                got = out.getvalue().splitlines()
                lines += got
                wakes, quiet = wakes + 1, quiet + (not got)
                clock.t += turn_s
        self.assertEqual(pending, [])
        return lines, wakes, quiet

    def test_the_same_day_gives_the_same_lines_each_once(self):
        old, _, old_quiet = self.play(until_line=False)
        self.record("foreman.current", session="S2", source="clear")  # a new session: the events are unsaid again
        new, wakes, quiet = self.play(until_line=True)
        want = sorted(x[2] for xs in self.SCRIPT.values() for x in xs if x[1] != "info")

        def texts(lines):
            return sorted(next(w for w in want if x.endswith(w)) for x in lines)
        self.assertEqual(texts(old), want)
        self.assertEqual(texts(new), want)
        self.assertGreaterEqual(old_quiet, 10)  # a turn each half hour with nothing to say
        self.assertLessEqual(quiet, 1)  # only the end of max_hours
        self.assertLessEqual(wakes, len(want) + 1)

    def test_a_long_foreman_turn_between_two_armings_loses_nothing(self):
        new, _, _ = self.play(until_line=True, turn_s=50 * 60)
        self.assertEqual(len(new), sum(x[1] != "info" for xs in self.SCRIPT.values() for x in xs))

    def test_every_line_of_the_pass_comes_before_the_exit(self):
        def first(now, p, **_):
            return [], ["one"]

        def last(now, p, **_):
            return [("event", {"eid": "ev-z", "unit": "u", "wid": None, "kind": "ci", "ref": None, "summary": "three"})], ["two"]
        with mock.patch.object(watchers, "stream_all", wraps=watchers.stream_all) as run:
            lines, clock = self.until({"pressure": first, "stalls": last})
            self.assertTrue(run.called)
        self.assertEqual([x.split("] ", 1)[1] for x in lines], ["one", "two", "event u ci: three"])
        self.assertEqual((self.ran, clock.sleeps), (["pressure", "github", "sessions", "sync", "stalls"], 0))

    def until(self, cycles=None, max_minutes=None, clock=None):
        real = watchers.stream
        with mock.patch.object(watchers, "stream", lambda kind, max_minutes=None: real(kind, None, None, max_minutes, True)):
            return self.run_all(cycles, max_minutes, clock)

    def test_a_logged_line_wakes_nobody_and_the_quiet_stream_ends_at_max_hours(self):
        lines, clock = self.until({"github": lambda now, p, **_: ([], [watchers.Info("green")])})
        self.assertEqual(lines, [])
        self.assertAlmostEqual((clock.t - clock.start) / 3600, prefs.defaults()["wake"]["max_hours"], delta=0.02)
        self.assertGreater(self.ran.count("stalls"), 400)  # it kept working all the time

    def test_the_sleep_notice_is_a_line(self):
        lines, clock = self.until(clock=t167.Clock({3: 20 * 60}))
        self.assertEqual(lines, [t167.SLEPT.format(n=20)])
        self.assertEqual(clock.sleeps, 3)

    def test_a_prefs_change_reaches_the_running_stream(self):
        seen = []

        def sync(now, p, **_):
            seen.append(p["auto_launch"])
            if len(seen) == 1:
                with open(os.path.join(self.dir, "prefs.json"), "w") as f:
                    json.dump({"auto_launch": False}, f)
            return [], []
        self.until({"sync": sync}, max_minutes=12)
        self.assertEqual(seen[:2], [True, False])


class Arming(tf.Base):
    def prefs(self, **wk):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"wake": wk}, f)

    def armed(self):
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            f.write("{}")
        _, plan = self.foundry("up")
        _, out = self.foundry("up", "--check", ok=(1,))
        return plan["streams"], out["rearm"], plan["steps"][0]

    def test_the_default_is_the_monitor(self):
        self.assertEqual(prefs.defaults()["wake"], {"mode": "monitor", "max_hours": 8, "compare": False})
        [stream], [again], step = self.armed()
        self.assertEqual((stream["tool"], stream["timeout_ms"], again["tool"]), ("Monitor", 1800000, "Monitor"))
        self.assertNotIn("run_in_background", stream)
        self.assertIn("Monitor tool", step)

    def test_mode_exit_arms_a_background_command_and_back(self):
        self.prefs(mode="exit")
        [stream], [again], step = self.armed()
        for x in (stream, again):
            self.assertEqual((x["tool"], x["command"], x["run_in_background"]), ("Bash", UNTIL, True))
            self.assertNotIn("timeout_ms", x)
        self.assertIn("run_in_background", step)
        self.prefs(mode="monitor")
        self.assertEqual(self.armed()[0][0]["tool"], "Monitor")

    def test_values_and_flags(self):
        self.assertEqual(prefs.validate({"wake": {"mode": "exit", "max_hours": 12, "compare": True}}), [])
        for bad in ({"mode": "push"}, {"max_hours": 0}, {"max_hours": 48}, {"compare": "yes"}):
            self.assertTrue(prefs.validate({"wake": bad}), bad)
        self.foundry("watch", "stream", "--kind", "sync", "--until-line", ok=(2,))
        self.foundry("watch", "stream", "--kind", "all", "--once", "--until-line", ok=(2,))


class Trial(t167.AllStream):
    def setUp(self):
        super().setUp()
        self.on(True)

    def on(self, compare):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"wake": {"compare": compare}}, f)

    def shadow(self, max_hours=8):
        clock, out = t167.Clock(), io.StringIO()
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wake, "time", clock), contextlib.redirect_stdout(out):
            self.assertEqual(wake.shadow(max_hours), 0)
        return out.getvalue().splitlines()

    def compare(self, at=None):
        with mock.patch.dict(os.environ, self.env | ({"FOUNDRY_NOW": at} if at else {})):
            return wake.compare()

    def speak(self, *texts):
        said = list(texts)
        lines, _ = self.run_all({"sessions": lambda now, p, **_: ([], [said.pop(0)] if said else [])}, max_minutes=2 + 2 * len(texts))
        return lines

    def test_off_keeps_nothing(self):
        self.on(False)
        self.speak("one")
        self.assertFalse(os.path.exists(os.path.join(self.dir, wake.LEDGER)))
        _, out = self.foundry("up", "--check", ok=(1,))
        self.assertEqual([x["kind"] for x in out["rearm"]], ["all"])

    def test_the_shadow_hands_over_each_line_once_and_changes_nothing_else(self):
        _, out = self.foundry("up", "--check", ok=(1,))
        self.assertEqual([(x["kind"], x["command"]) for x in out["rearm"]],
                         [("all", "foundry watch stream --kind all"), ("shadow", "foundry watch shadow")])
        self.assertEqual(self.shadow(max_hours=1), [])  # armed first: the trial starts here
        printed = self.speak("one", "two")
        self.assertEqual(len(printed), 2)
        before = self.journal()
        got = self.shadow()
        self.assertEqual([x.split("] ", 1)[1] for x in got[:-1]], printed)
        self.assertIn("trial copy", got[-1])
        self.assertEqual(self.journal(), before)
        self.assertEqual(self.shadow(max_hours=1), [])
        self.speak("three")
        self.assertEqual(len(self.shadow()), 2)
        res = self.compare()
        self.assertEqual((res["lines_printed"], res["handed_over"], res["missed"], res["shadow_wakes"], res["shadow_quiet_wakes"]),
                         (3, 3, [], 4, 2))

    def test_a_line_nobody_handed_over_is_reported(self):
        self.shadow(max_hours=1)
        self.speak("one")
        self.assertEqual((self.compare()["missed"], self.compare()["not_yet"]), ([], 1))  # just printed
        res = self.compare("2026-11-18T10:20:00+09:00")
        self.assertEqual([x["n"] for x in res["missed"]], [1])
        self.foundry("watch", "compare")  # by this test's clock it is not late yet
        self.env["FOUNDRY_NOW"] = "2026-11-18T10:20:00+09:00"
        self.foundry("watch", "compare", ok=(1,))

    def test_a_one_off_pass_is_not_part_of_the_trial(self):
        self.record("event", eid="ev-1", unit="alpha", wid=None, kind="report", ref=None, summary="done")
        self.foundry("watch", "stream", "--kind", "all", "--once")
        self.assertFalse(os.path.exists(os.path.join(self.dir, wake.LEDGER)))

    def test_the_ledger_is_cut_and_its_numbers_go_on(self):
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wake, "KEEP_ROWS", 10):
            for i in range(25):
                wake.keep(f"x{i}")
            got = wake.rows()
        self.assertLessEqual(len(got), 11)
        self.assertEqual([r["n"] for r in got], list(range(26 - len(got), 26)))

    def test_a_newer_shadow_takes_over(self):
        def sleep(s):
            with open(os.path.join(self.streams, "shadow.json"), "w") as f:
                json.dump({"kind": "shadow", "pid": os.getppid()}, f)
        with mock.patch.dict(os.environ, self.env), mock.patch.object(wake, "time", mock.Mock(time=time.time, sleep=sleep)):
            self.assertEqual(wake.shadow(1), 0)


class Real(tf.Base):
    def test_the_command_ends_by_itself_with_the_line_and_leaves_no_instance(self):
        self.record("event", eid="ev-1", unit="alpha", wid=None, kind="report", ref=None, summary="done")
        t = time.time()
        _, out = self.foundry("watch", "stream", "--kind", "all", "--until-line")
        self.assertLess(time.time() - t, 60)
        self.assertIn("[foundry all] event alpha report: done", out)
        with mock.patch.dict(os.environ, self.env):
            self.assertFalse([k for k, v in cl.instances().items() if v["running"]])


def load_tests(loader, tests, pattern):  # only this file's own tests, not the inherited 0.1.167 ones
    suite = unittest.TestSuite()
    for cls in (Day, Arming, Trial, Real):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
