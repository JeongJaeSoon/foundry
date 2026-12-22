"""0.1.190: `outbox unsent` takes a Slack scheduled-message id, for a message scheduled with no outbox item and for
one several items share; `--undo` counts the message as sent again, from the time it first went. (The worktree half
of the release, gitignored files, is in test_lifecycle_0128.Reclaim.)"""

import datetime as dt
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import slackguard as sg  # noqa: E402

SCHED = "mcp__plugin_acme_acme-slack__slack_schedule_message"
CH = "C0123456789"
PR = "example-org/app#7"
WHO = "U0FAKEREV01"
SID = "Dr0FAKE00001"
WORDS = ("--by", "foreman", "--quote", "그 예약 내가 지웠어")
BACK = ("--by", "foreman", "--quote", "확인해 보니 올라가 있었어")
POST_AT = int(dt.datetime.fromisoformat("2026-11-19T10:00:00+09:00").timestamp())


class Direct(tf.Base):
    """A review ask scheduled with the Slack tool and no outbox item."""

    def setUp(self):
        super().setUp()
        self.msg = {"channel_id": CH, "message": f"<@{WHO}> {PR} のレビューをお願いします", "post_at": POST_AT}

    def schedule(self, msg=None, sid=SID):
        msg = msg or self.msg
        out = self.hook("PreToolUse", tool_name=SCHED, tool_input=msg)
        if not self.denied(out):
            self.hook("PostToolUse", tool_name=SCHED, tool_input=msg, tool_response={
                "content": [{"type": "text", "text": '{"ok": true, "scheduled_message_id": "%s"}' % sid}]})
        return self.denied(out)

    def test_the_corrected_message_goes_after_unsent_by_the_scheduled_id(self):
        self.assertFalse(self.schedule())
        fixed = dict(self.msg, message=self.msg["message"] + "（説明を直しました）")
        self.assertTrue(self.schedule(fixed))  # the 24-hour rule
        self.foundry("outbox", "unsent", SID, "--by", "foreman", ok=(2,))  # the owner's words are required
        self.foundry("outbox", "unsent", "Dr0FAKE99999", *WORDS, ok=(2,))  # another message's id
        self.assertTrue(self.schedule(fixed))
        _, out = self.foundry("outbox", "unsent", SID, *WORDS)
        self.assertEqual((out["unsent"], out["released_keys"], out["items"]), (SID, 2, []))
        self.assertEqual(self.snap()["unsent_sends"][SID]["quote"], WORDS[-1])
        self.assertFalse(self.schedule(fixed, sid="Dr0FAKE00002"))

    def test_undo_blocks_the_resend_again_from_the_first_send(self):
        self.schedule()
        before = self.snap()["sends"]
        self.foundry("outbox", "unsent", SID, *WORDS)
        self.env["FOUNDRY_NOW"] = "2026-11-18T12:00:00+09:00"
        self.foundry("outbox", "unsent", SID, "--undo", "--by", "foreman", ok=(2,))
        _, out = self.foundry("outbox", "unsent", SID, "--undo", *BACK)
        self.assertEqual((out["undone"], out["restored_keys"]), (SID, 2))
        self.assertEqual(self.snap()["sends"], before)
        self.assertTrue(self.schedule())
        self.foundry("outbox", "unsent", SID, "--undo", *BACK, ok=(2,))  # nothing left to undo
        self.foundry("outbox", "unsent", SID, *WORDS)  # and it can be marked again

    def test_undo_leaves_a_newer_send_alone(self):
        self.schedule()
        self.foundry("outbox", "unsent", SID, *WORDS)
        self.schedule(dict(self.msg, message=self.msg["message"] + "（説明を直しました）"), sid="Dr0FAKE00002")
        _, out = self.foundry("outbox", "unsent", SID, "--undo", *BACK)
        self.assertEqual(out["restored_keys"], 1)  # the first message's own key; the rule key is the newer send's
        rule = next(v for k, v in self.snap()["sends"].items() if k.startswith("review-ask-rule|"))
        self.assertEqual(rule["scheduled_id"], "Dr0FAKE00002")


class Items(tf.Base):
    """One scheduled message that carried two outbox items."""

    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.oids = []
        for n in (7, 8):
            _, o = self.foundry("outbox", "add", "alpha", "--channel", CH, "--kind", "review-ask", "--pr",
                                f"example-org/app#{n}", "--to", WHO, "--text", f"<@{WHO}> review please example-org/app#{n}")
            self.oids.append(o["oid"])
        for oid, sid in zip(self.oids, (SID, "scheduled:" + SID)):
            self.foundry("outbox", "done", oid, "--ts", sid, "--post-at", "2026-11-19T10:00:00+09:00")

    def states(self):
        s = self.snap()["outbox"]
        return [s[o]["state"] for o in self.oids]

    def test_the_shared_id_marks_every_item_and_undo_brings_them_back(self):
        _, out = self.foundry("outbox", "unsent", SID, *WORDS)
        self.assertEqual(sorted(out["items"]), sorted(self.oids))
        self.assertEqual(self.states(), ["unsent", "unsent"])
        self.foundry("outbox", "unsent", SID, "--undo", *BACK)
        self.assertEqual(self.states(), ["sent", "sent"])
        o = self.snap()["outbox"][self.oids[0]]
        self.assertEqual((o["unsent_undone_by"], o["unsent_undone_quote"]), ("foreman", BACK[-1]))
        self.assertNotIn("unsent_by", o)
        self.foundry("outbox", "posted", self.oids[0], "--ts", "1795061530.355009")  # refused while it was unsent

    def test_an_outbox_id_marks_that_item_alone(self):
        self.foundry("outbox", "unsent", self.oids[0], *WORDS)
        self.assertEqual(self.states(), ["unsent", "sent"])
        self.foundry("outbox", "unsent", self.oids[0], "--undo", *BACK)
        self.assertEqual(self.states(), ["sent", "sent"])


class ScheduledId(unittest.TestCase):
    def test_read_from_every_shape_of_a_reply(self):
        for resp in ({"ok": True, "scheduled_message_id": SID}, f"Message scheduled (scheduled:{SID})",
                     [{"type": "text", "text": '{"scheduled_message_id":"%s"}' % SID}]):
            self.assertEqual(sg.scheduled_id(resp), SID, resp)
        self.assertIsNone(sg.scheduled_id({"ok": True, "ts": "1795440600.000100", "channel": CH}))


if __name__ == "__main__":
    unittest.main()
