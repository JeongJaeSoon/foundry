"""Every stream that holds its instance (not `--once`) is the foreman heartbeat, whatever FOUNDRY_ROLE says, and a
live `all` stream owner keeps the foreman alive (board, band, owner notice) and `up --check` free of slept_min."""

import contextlib
import datetime as dt
import io
import os
import sys
import unittest
from unittest import mock

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import prefs  # noqa: E402
import watchers  # noqa: E402

DAY = dt.datetime(2026, 11, 18, 10, 0, tzinfo=dt.timezone(dt.timedelta(hours=9)))


class Heartbeat(tf.Base):
    def at(self, minutes):
        self.env["FOUNDRY_NOW"] = (DAY + dt.timedelta(minutes=minutes)).isoformat()

    def env_on(self):
        return mock.patch.dict(os.environ, self.env)

    def cycle(self, kind, claimed):
        with self.env_on(), contextlib.redirect_stdout(io.StringIO()):
            watchers.run_cycle(kind, prefs.load(), claimed=claimed)

    def ops(self, op):
        return [r for r in self.journal() if r["op"] == op]

    def test_a_claimed_stream_beats_without_the_role_and_once_does_not(self):
        self.assertNotIn("FOUNDRY_ROLE", self.env)
        self.cycle("sync", claimed=False)
        self.assertEqual(self.ops("foreman.state"), [])
        self.cycle("sync", claimed=True)
        self.assertEqual(len(self.ops("foreman.state")), 1)
        self.env["FOUNDRY_ROLE"] = "foreman"
        self.foundry("watch", "stream", "--kind", "sync", "--once")
        self.assertEqual(len(self.ops("foreman.state")), 1)

    def test_a_live_all_owner_keeps_the_foreman_alive(self):
        self.at(0)
        with self.env_on():
            cl.append("foreman.state", alive=True)
        self.at(120)  # the last beat is two hours old
        with self.env_on():
            snap = cl.load()
            self.assertFalse(watchers.foreman_alive(snap))
            self.assertEqual(watchers.stream_health(snap)["slept_min"], 120)
            cl.claim_instance("all")  # this test process runs it
            try:
                self.assertTrue(watchers.foreman_alive(snap))
                self.assertIsNone(watchers.stream_health(snap)["slept_min"])
                _, m = self.foundry("board", "--format", "json")
                self.assertTrue(m["foreman"]["alive"])
                self.assertIsNone(watchers.owner_notice(snap))
            finally:
                cl.release_instance("all")
            self.assertFalse(watchers.foreman_alive(snap))


if __name__ == "__main__":
    unittest.main()
