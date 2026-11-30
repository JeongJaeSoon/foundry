"""0.1.146: `foundry outbox unsent` — the owner deleted a send in Slack, so it stops counting as asked and may go again."""

import os
import unittest
from unittest import mock

import test_foundry as tf

CH = "C0123456789"
PR = "example-org/app#7"
WHO = "U0FAKEREV01"


class Unsent(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.oid = self.foundry("outbox", "add", "alpha", "--channel", CH, "--kind", "review-ask", "--pr", PR,
                                "--to", WHO, "--text", f"<@{WHO}> review please {PR}")[1]["oid"]
        self.foundry("outbox", "done", self.oid, "--ts", "Q0SCHEDULED1", "--post-at", "2099-01-01T09:00:00+09:00")
        self.rule = f"review-ask-rule|{PR}|{WHO}|"
        self.msg = f"{CH}||{PR}||{WHO}|review-ask|abc123def456"
        self.other = f"C0OTHER0001||{PR}||{WHO}|review-ask|abc123def456"
        clock = {k: v for k, v in self.env.items() if k == "FOUNDRY_NOW"}
        for key, ch in ((self.rule, CH), (self.msg, CH), (self.other, "C0OTHER0001")):
            with mock.patch.dict(os.environ, clock):  # the ledger records on the same clock as the CLI
                self.record("send.record", key=key, state="sent", channel=ch, kind="review-ask",
                            tool="slack_schedule_message")

    def test_the_owner_unsends_and_the_ask_is_released(self):
        _, out = self.foundry("outbox", "unsent", self.oid, "--by", "owner", "--quote", "예약 지웠어")
        self.assertEqual(out, {"unsent": self.oid, "released_keys": 2})
        s = self.snap()
        self.assertEqual(s["outbox"][self.oid]["state"], "unsent")
        self.assertEqual(s["sends"][self.rule]["state"], "released")
        self.assertEqual(s["sends"][self.msg]["state"], "released")
        self.assertEqual(s["sends"][self.other]["state"], "sent")  # another channel's send is not this item's
        self.foundry("outbox", "unsent", self.oid, "--by", "owner", "--quote", "again", ok=(2,))  # not sent anymore

    def test_only_the_owner_or_the_foreman_with_the_owners_words(self):
        self.foundry("outbox", "unsent", self.oid, "--by", "owner", ok=(2,))  # --quote is required
        self.foundry("outbox", "unsent", self.oid, "--by", "foreman", ok=(2,))
        _, out = self.foundry("outbox", "unsent", self.oid, "--by", "foreman", "--quote", "그 예약 내가 지웠어")
        self.assertEqual(out["unsent"], self.oid)
        o = self.snap()["outbox"][self.oid]
        self.assertEqual((o["unsent_by"], o["unsent_quote"]), ("foreman", "그 예약 내가 지웠어"))

    def test_a_pending_item_is_not_unsent(self):
        oid = self.foundry("outbox", "add", "alpha", "--channel", CH, "--kind", "message", "--text", "hello")[1]["oid"]
        self.foundry("outbox", "unsent", oid, "--by", "owner", "--quote", "x", ok=(2,))


if __name__ == "__main__":
    unittest.main()
