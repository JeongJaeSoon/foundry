"""0.1.141: a send laid out for Slack (a mention line, <url|label> links, the footer) is still recognised as its outbox
item: when the text differs, the items in the channel whose recipients are all mentioned and whose PRs are all named
in the message are its item, if they agree on kind and PRs. So the review-ask guard keys on that item's PRs."""

import sys

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)

SLACK = "mcp__plugin_acme_acme-slack__slack_send_message"
WHO = "U0FAKEREV01"
ITEM_TEXT = ("先日の example-org/ops#100 で入れたトークンを渡す変更です。レビューをお願いします。 "
             "https://github.com/example-org/ops/pull/200")
SENT = {"channel_id": "C1", "message": (
    f"<@{WHO}>\n\n先日の example-org/ops#100 で入れたトークンを渡す変更です。レビューをお願いします\n"
    "<https://github.com/example-org/ops/pull/200|github.com/example-org/ops/pull/200>\n\n"
    "🤖 Claude Code が作成")}
OLD = {"channel_id": "C1", "message": f"<@{WHO}>\n\nexample-org/ops#100 のレビューをお願いします"}


class SlackLayout(tf.Base):
    def item(self, oid, text, kind="review-ask", prs=("example-org/ops#200",), to=(WHO,)):
        self.record("outbox.add", oid=oid, unit=None, channel="C1", thread=None, kind=kind, text=text,
                    prs=list(prs), to=list(to))

    def pre(self, msg):
        return self.hook("PreToolUse", tool_name=SLACK, tool_input=msg)

    def test_the_laid_out_send_is_its_item(self):
        import slackguard
        self.item("ob-new", ITEM_TEXT)
        it = slackguard.outbox_item(SENT, self.snap()["outbox"])
        self.assertEqual((it or {}).get("oid"), "ob-new")

    def test_the_review_ask_guard_uses_the_items_prs(self):
        self.assertIsNone(self.pre(OLD))
        self.hook("PostToolUse", tool_name=SLACK, tool_input=OLD, tool_response={"ok": True, "ts": "1796000000.000100"})
        self.item("ob-new", ITEM_TEXT)
        self.assertNotIn("Review ask blocked", str(self.pre(SENT)))

    def test_items_that_disagree_or_name_no_recipient_match_nothing(self):
        import slackguard
        self.item("ob-a", "a", prs=("example-org/ops#200",))
        self.item("ob-b", "b", prs=("example-org/ops#100",))
        self.assertIsNone(slackguard.outbox_item(SENT, self.snap()["outbox"]))  # two different asks fit: none
        report = {"ob-r": {"oid": "ob-r", "channel": "C1", "kind": "report", "text": "x",
                           "prs": ["example-org/ops#200"], "to": []}}
        self.assertIsNone(slackguard.outbox_item(SENT, report))  # no recipients: only an exact text match counts

    def test_an_unmentioned_recipient_is_not_its_item(self):
        import slackguard
        self.item("ob-x", ITEM_TEXT, to=("U0FAKEOTHER",))
        self.assertIsNone(slackguard.outbox_item(SENT, self.snap()["outbox"]))
