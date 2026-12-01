"""0.1.147: `foundry send allow-broadcast` — the owner lets one threaded review ask go to the channel as well."""

import os
import subprocess
import sys
import tempfile
import unittest

import test_foundry as tf

SLACK = tf.SLACK
CH = "C0123456789"
TH = "1796108710.646269"
ASK = {"channel_id": CH, "thread_ts": TH, "reply_broadcast": True,
       "message": "<@U0FAKEREV01>\n\nexample-org/infra#5853 のレビューをお願いします"}


class AllowBroadcast(tf.Base):
    def pre(self, ti):
        return self.hook("PreToolUse", tool_name=SLACK, tool_input=ti)

    def allow(self, *extra):
        return self.foundry("send", "allow-broadcast", "--channel", CH, "--thread", TH, "--reason",
                            "스레드에서 리뷰의뢰하고 채널게시해줘", *extra)[1]

    def test_without_the_owner_the_hook_refuses_and_names_the_command(self):
        out = self.pre(ASK)
        self.assertTrue(self.denied(out))
        self.assertIn("foundry send allow-broadcast", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_one_broadcast_then_the_rule_is_back(self):
        oid = self.allow()["broadcast_override"]
        self.assertIsNone(self.pre(ASK))
        self.assertNotIn(oid, [o.get("id") for o in self.snap()["send_overrides"]])  # consumed
        again = dict(ASK, message=ASK["message"] + " (2)")
        self.assertTrue(self.denied(self.pre(again)))

    def test_only_that_thread_and_only_until_it_expires(self):
        self.allow("--minutes", "5")
        self.assertTrue(self.denied(self.pre(dict(ASK, thread_ts="1796108710.000001"))))
        self.assertTrue(self.denied(self.pre(dict(ASK, channel_id="C0OTHER0001"))))
        self.env["FOUNDRY_NOW"] = "2026-11-18T10:06:00+09:00"
        self.assertTrue(self.denied(self.pre(ASK)))

    def test_a_non_broadcast_send_does_not_use_it_up(self):
        oid = self.allow()["broadcast_override"]
        self.assertIsNone(self.pre(dict(ASK, reply_broadcast=False)))
        self.assertIn(oid, [o.get("id") for o in self.snap()["send_overrides"]])

    def test_it_never_lifts_quiet_hours(self):
        self.env["FOUNDRY_NOW"] = "2026-11-18T22:30:00+09:00"
        self.allow()
        out = self.pre(ASK)
        self.assertTrue(self.denied(out))
        self.assertIn("quiet", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_the_outbox_shows_the_allowed_item(self):
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.foundry("outbox", "add", "alpha", "--channel", CH, "--thread", TH, "--kind", "review-ask",
                     "--pr", "example-org/infra#5853", "--to", "U0FAKEREV01", "--text", ASK["message"])
        self.assertNotIn("broadcast", self.foundry("outbox", "list")[1][0])
        self.assertIn("reply_broadcast false", self.foundry("outbox", "batches")[1][0]["how"])
        self.allow()
        self.assertTrue(self.foundry("outbox", "list")[1][0]["broadcast"])
        self.assertIn("reply_broadcast true", self.foundry("outbox", "batches")[1][0]["how"])

    def test_bad_ids_are_refused(self):
        r = self.foundry("send", "allow-broadcast", "--channel", "#general", "--thread", TH, "--reason", "x", ok=(2,))
        self.assertEqual(r[0], 2)
        self.assertEqual(self.snap()["send_overrides"], [])

    def test_a_foundry_session_cannot_allow_it(self):
        env = dict(os.environ, FOUNDRY_ROLE="foreman", FOUNDRY_STATE_DIR=tempfile.mkdtemp(), HOME=tempfile.mkdtemp())
        r = subprocess.run([sys.executable, os.path.join(tf.SCRIPTS, "foundry.py"), "send", "allow-broadcast",
                            "--channel", CH, "--thread", TH, "--reason", "owner said so"],
                           env=env, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2, r.stdout)
        self.assertIn("owner's act", r.stderr)


if __name__ == "__main__":
    unittest.main()
