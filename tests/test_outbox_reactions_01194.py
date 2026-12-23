"""0.1.194: a sent review ask gets one reaction once every PR its message names is merged or closed
(prefs `review.settled_emoji`), recorded once per Slack message."""

import json
import os
import re
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import slackguard as sg  # noqa: E402

CH = "C0123456789"
WHO = "U0FAKEREV01"
TS = "1795440600.000100"
SID = "Dr0FAKE00001"
WORDS = ("--by", "foreman", "--quote", "그 메시지 내가 지웠어")


class Reactions(tf.Base):
    def setUp(self):
        super().setUp()
        self.emoji(merged="shipped", closed=":shut:")
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")

    def emoji(self, **names):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"review": {"settled_emoji": names}}, f)

    def record(self, op, **r):
        old = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        try:
            cl.append(op, **r)
        finally:
            os.environ.pop("FOUNDRY_STATE_DIR") if old is None else os.environ.update(FOUNDRY_STATE_DIR=old)

    def pr(self, n, state):
        self.record("pr.state", unit="alpha", ref=f"example-org/app#{n}", repo="example-org/app", number=n, state=state)

    def ask(self, *ns, ts=TS, kind="review-ask", thread=()):
        prs = [f"example-org/app#{n}" for n in ns]
        _, o = self.foundry("outbox", "add", "alpha", "--channel", CH, "--kind", kind, "--to", WHO, *thread,
                            "--text", f"<@{WHO}> {kind} {' '.join(prs)}", *[x for p in prs for x in ("--pr", p)])
        if ts:
            self.foundry("outbox", "done", o["oid"], "--ts", ts)
        return o["oid"]

    def due(self):
        return self.foundry("outbox", "reactions")[1]

    def test_waits_for_every_pr_of_the_message(self):
        self.ask(7, 8)
        self.pr(7, "MERGED")
        self.assertEqual(self.due(), [])  # 8 is not known yet
        self.pr(8, "OPEN")
        self.assertEqual(self.due(), [])
        self.pr(8, "MERGED")
        (x,) = self.due()
        self.assertEqual((x["channel_id"], x["message_ts"], x["emoji"]), (CH, TS, ["shipped"]))

    def test_closed_and_mixed(self):
        self.ask(7)
        self.ask(7, 8, ts="1795440600.000200")
        self.pr(7, "CLOSED")
        self.pr(8, "MERGED")
        self.assertEqual({x["message_ts"]: x["emoji"] for x in self.due()},
                         {TS: ["shut"], "1795440600.000200": ["shipped", "shut"]})

    def test_a_batch_sent_as_one_message_is_one_reaction_recorded_once(self):
        first, second = self.ask(7), self.ask(8)
        self.pr(7, "MERGED")
        self.assertEqual(self.due(), [])
        self.foundry("outbox", "reacted", first, ok=(2,))
        self.pr(8, "MERGED")
        self.assertEqual(len(self.due()), 1)
        events = len(self.snap()["events"])
        _, out = self.foundry("outbox", "reacted", second)
        self.assertEqual(out["emoji"], ["shipped"])
        self.assertEqual(self.due(), [])
        self.foundry("outbox", "reacted", first, ok=(2,))
        self.assertEqual(len(self.snap()["events"]), events)  # nothing wakes the foreman

    def test_a_message_slack_no_longer_has_is_not_retried(self):
        oid = self.ask(7)
        self.pr(7, "MERGED")
        self.foundry("outbox", "reacted", oid, "--gone")
        self.assertEqual(self.due(), [])
        self.assertTrue(self.snap()["outbox"][oid]["reacted"]["gone"])

    def test_only_an_ask_that_is_in_slack(self):
        self.pr(7, "MERGED")
        pending = self.ask(7, ts=None)
        self.assertEqual(self.due(), [])
        self.foundry("outbox", "done", pending, "--ts", SID, "--post-at", "2026-11-18T09:00:00+09:00")
        self.assertEqual(self.due(), [])  # scheduled: no message ts yet
        self.foundry("outbox", "posted", pending, "--ts", TS)
        self.assertEqual(len(self.due()), 1)
        self.foundry("outbox", "unsent", pending, *WORDS)
        self.assertEqual(self.due(), [])

    def test_the_reply_is_reacted_to_and_a_reminder_is_not(self):
        self.pr(7, "MERGED")
        parent = ("--thread", "1795440000.000100")
        self.ask(7, thread=parent)
        self.ask(7, ts="1795440600.000300", kind="review-remind", thread=parent)
        self.assertEqual([x["message_ts"] for x in self.due()], [TS])

    def test_an_ask_sent_before_this_version_is_left_alone(self):
        oid = self.ask(7, ts=None)
        self.pr(7, "MERGED")
        self.record("outbox.done", oid=oid, sent_ts=TS)  # the record an older version wrote
        self.assertEqual(self.due(), [])

    def test_off_without_a_name(self):
        self.ask(7)
        self.pr(7, "CLOSED")
        self.emoji(merged="shipped")
        self.assertEqual(self.due(), [])
        self.emoji()
        self.assertEqual(self.due(), [])


class Guard(unittest.TestCase):
    def test_a_reaction_is_no_send(self):
        tool = "mcp__plugin_acme_acme-slack__slack_add_reaction"
        self.assertFalse(sg.is_slack_send(tool) or sg.is_slack_draft(tool))
        with open(os.path.join(os.path.dirname(tf.SCRIPTS), "hooks", "hooks.json")) as f:
            groups = [g for gs in json.load(f)["hooks"].values() for g in gs]
        slack = [g["matcher"] for g in groups if "send_message" in (g.get("matcher") or "")]
        self.assertTrue(slack)
        self.assertFalse([m for m in slack if re.search(m, tool)])


if __name__ == "__main__":
    unittest.main()
