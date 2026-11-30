"""0.1.140: the review-ask repeat guard keys on the PRs an outbox item asks about. Another PR its text mentions as
background is not a second ask, so a reviewer asked about PR A earlier can be asked about PR B whose text names A. A
message the outbox does not hold still counts every PR it names."""

import sys

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)

SLACK = "mcp__plugin_acme_acme-slack__slack_send_message"
REVIEWER = "U0FAKEREV01"
OLD = {"channel_id": "C1", "message": f"<@{REVIEWER}>\n\nexample-org/ops#100 のレビューをお願いします"}
NEW = {"channel_id": "C1", "message": (f"<@{REVIEWER}>\n\n先日の example-org/ops#100 で入れたトークンを渡す変更です。"
                                       "example-org/ops#200 のレビューをお願いします")}


class ReviewAskKeys(tf.Base):
    def pre(self, msg):
        return self.hook("PreToolUse", tool_name=SLACK, tool_input=msg)

    def send(self, msg):
        self.assertIsNone(self.pre(msg))
        self.hook("PostToolUse", tool_name=SLACK, tool_input=msg, tool_response={"ok": True, "ts": "1796000000.000100"})

    def blocked(self, out):
        return "Review ask blocked" in str(out)

    def test_an_outbox_item_is_keyed_on_its_own_prs(self):
        import slackguard
        item = {"ob-1": {"oid": "ob-1", "channel": "C1", "kind": "review-ask", "text": NEW["message"],
                         "prs": ["example-org/ops#200"]}}
        keys, kind = slackguard.idempotency_keys(NEW, item)
        rule = [k for k in keys if k.startswith(slackguard.REVIEW_ASK_RULE)]
        self.assertEqual((kind, rule), ("review-ask", [f"{slackguard.REVIEW_ASK_RULE}|example-org/ops#200|{REVIEWER}|"]))
        keys, _ = slackguard.idempotency_keys(NEW)  # not an outbox item: every PR it names
        self.assertEqual(len([k for k in keys if k.startswith(slackguard.REVIEW_ASK_RULE)]), 2)

    def test_background_mention_of_an_asked_pr_does_not_block_the_new_ask(self):
        self.send(OLD)
        self.record("outbox.add", oid="ob-new", unit=None, channel="C1", thread=None, kind="review-ask",
                    text=NEW["message"], prs=["example-org/ops#200"], to=[REVIEWER])
        self.assertFalse(self.blocked(self.pre(NEW)), self.pre(NEW))

    def test_a_message_outside_the_outbox_still_counts_every_pr(self):
        self.send(OLD)
        self.assertTrue(self.blocked(self.pre(NEW)))

    def test_the_same_ask_again_is_still_blocked(self):
        self.record("outbox.add", oid="ob-old", unit=None, channel="C1", thread=None, kind="review-ask",
                    text=OLD["message"], prs=["example-org/ops#100"], to=[REVIEWER])
        self.send(OLD)
        again = dict(OLD, channel_id="C2")
        self.assertTrue(self.blocked(self.pre(again)))
