"""A send quiet hours refuse leaves no in-flight marker that blocks the schedule of the same message, real duplicates
stay blocked, and outbox batches say `schedule <window end>`, never `now`, inside quiet hours."""

import datetime as dt
import os

import test_foundry as tf

SEND = "mcp__plugin_acme_acme-slack__slack_send_message"
SCHED = "mcp__plugin_acme_acme-slack__slack_schedule_message"
CH = "C0000000001"
MSG = "example-org/gateway#713 のデプロイが完了しました"
DAY = "2026-11-18T10:00:00+09:00"
BEFORE_QUIET = "2026-11-18T21:59:00+09:00"
QUIET = "2026-11-18T22:01:00+09:00"
MORNING = str(int(dt.datetime.fromisoformat("2026-11-19T09:00:00+09:00").timestamp()))


class InflightQuiet(tf.Base):
    def at(self, ts_):
        self.env["FOUNDRY_NOW"] = ts_
        os.environ["FOUNDRY_NOW"] = ts_

    def tearDown(self):
        os.environ.pop("FOUNDRY_NOW", None)
        super().tearDown()

    def pre(self, tool, **extra):
        return self.hook("PreToolUse", raw=True, tool_name=tool, tool_input={"channel_id": CH, "message": MSG, **extra})

    def pending(self):
        return [r for r in self.snap()["sends"].values() if r["state"] == "pending"]

    def test_a_quiet_refused_send_leaves_no_marker_and_the_schedule_passes(self):
        self.at(QUIET)
        self.assertTrue(self.denied(self.pre(SEND)))
        self.assertEqual(self.pending(), [])
        self.assertFalse(self.denied(self.pre(SCHED, post_at=MORNING)))

    def test_the_quiet_refusal_of_a_retry_frees_the_marker_of_the_attempt_that_never_landed(self):
        self.at(BEFORE_QUIET)
        self.assertFalse(self.denied(self.pre(SEND)))  # passes the hook, then is dropped: no PostToolUse ever comes
        self.assertEqual(len(self.pending()), 1)
        self.at(QUIET)
        self.assertTrue(self.denied(self.pre(SEND)))
        self.assertEqual(self.pending(), [])
        self.assertFalse(self.denied(self.pre(SCHED, post_at=MORNING)))

    def test_a_real_in_flight_duplicate_is_still_refused(self):
        self.at(DAY)
        self.assertFalse(self.denied(self.pre(SEND)))
        self.assertTrue(self.denied(self.pre(SEND)))
        out = self.pre(SCHED, post_at=MORNING)
        self.assertTrue(self.denied(out))
        self.assertIn("being sent right now", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_a_sent_message_still_blocks_its_resend_after_a_quiet_refusal(self):
        self.at(BEFORE_QUIET)
        self.pre(SEND)
        self.hook("PostToolUse", tool_name=SEND, tool_input={"channel_id": CH, "message": MSG},
                  tool_response={"ok": True, "ts": "1795440600.000100"})
        self.at(QUIET)
        self.assertTrue(self.denied(self.pre(SEND)))
        self.assertTrue(self.denied(self.pre(SCHED, post_at=MORNING)))

    def test_outbox_batches_schedule_instead_of_now_in_quiet_hours(self):
        self.at(DAY)
        self.foundry("unit", "new", "--id", "docs", "--title", "Docs", "--repo", "app")
        for n in (713, 714):
            self.foundry("outbox", "add", "docs", "--channel", CH, "--kind", "review-ask", "--to", "U0000000001",
                         "--pr", f"example-org/gateway#{n}", "--text", f"example-org/gateway#{n} のレビューをお願いします")
        _, b = self.foundry("outbox", "batches")
        self.assertEqual(b[0]["send"], "now")
        self.at(QUIET)
        _, b = self.foundry("outbox", "batches")
        self.assertTrue(b[0]["send"].startswith("schedule 2026-11-19T08:00"), b)
