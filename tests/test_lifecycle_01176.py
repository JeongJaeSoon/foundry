"""0.1.176: a Slack send another PreToolUse hook refused leaves no in-flight marker that blocks its retry or its
schedule. The proof is the call's own tool_result in the transcript (a hook reject); without it the marker blocks."""

import datetime as dt
import json
import os

import test_foundry as tf

SEND = "mcp__plugin_acme_acme-slack__slack_send_message"
SCHED = "mcp__plugin_acme_acme-slack__slack_schedule_message"
CH = "C0000000001"
MSG = "example-org/gateway#713 のレビューをお願いします"
EVENING = "2026-11-18T21:10:00+09:00"
LATER = "2026-11-18T21:10:07+09:00"
MORNING = str(int(dt.datetime.fromisoformat("2026-11-19T09:00:00+09:00").timestamp()))


class RefusedElsewhere(tf.Base):
    def setUp(self):
        super().setUp()
        self.at(EVENING)
        self.tx = os.path.join(self.dir, "S1.jsonl")

    def at(self, ts_):
        self.env["FOUNDRY_NOW"] = ts_
        os.environ["FOUNDRY_NOW"] = ts_

    def tearDown(self):
        os.environ.pop("FOUNDRY_NOW", None)
        super().tearDown()

    def pre(self, tool, tid, agent=None, **extra):
        inp = {"tool_name": tool, "tool_use_id": tid, "transcript_path": self.tx,
               "tool_input": {"channel_id": CH, "message": MSG, **extra}}
        if agent:
            inp["agent_id"] = agent
        return self.hook("PreToolUse", raw=True, **inp)

    def result(self, tid, path=None, reject=True):
        rec = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": tid, "is_error": reject,
             "content": "PreToolUse hook error: outside hours" if reject else "ok"}]}}
        if reject:
            rec["permissionDecision"] = {"decision": "reject", "source": "hook", "reasonCode": "hook:PreToolUse"}
        path = path or self.tx
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")

    def states(self):
        return sorted(r["state"] for r in self.snap()["sends"].values())

    def test_a_schedule_after_another_hook_refused_the_send_passes(self):
        self.assertFalse(self.denied(self.pre(SEND, "toolu_A")))
        self.result("toolu_A")
        self.at(LATER)
        self.assertFalse(self.denied(self.pre(SCHED, "toolu_B", post_at=MORNING)))
        sends = self.snap()["sends"].values()
        self.assertTrue(all(r["tool"] == SCHED for r in sends), sends)

    def test_an_immediate_retry_after_another_hook_refused_the_send_passes(self):
        self.pre(SEND, "toolu_A")
        self.result("toolu_A")
        self.at(LATER)
        self.assertFalse(self.denied(self.pre(SEND, "toolu_B")))

    def test_a_call_that_ran_keeps_blocking(self):
        self.pre(SEND, "toolu_A")
        self.result("toolu_A", reject=False)
        self.at(LATER)
        out = self.pre(SCHED, "toolu_B", post_at=MORNING)
        self.assertTrue(self.denied(out))
        self.assertIn("being sent right now", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_no_transcript_entry_keeps_blocking(self):
        self.pre(SEND, "toolu_A")
        self.at(LATER)
        self.assertTrue(self.denied(self.pre(SCHED, "toolu_B", post_at=MORNING)))
        self.assertEqual(set(self.states()), {"pending"})

    def test_a_subagent_refusal_is_read_from_its_own_transcript(self):
        self.pre(SEND, "toolu_A", agent="agent01")
        self.result("toolu_A", path=os.path.join(self.dir, "S1", "subagents", "agent-agent01.jsonl"))
        self.at(LATER)
        self.assertFalse(self.denied(self.pre(SCHED, "toolu_B", agent="agent01", post_at=MORNING)))

    def test_a_refused_retry_still_frees_the_marker(self):
        self.pre(SEND, "toolu_A")
        self.result("toolu_A")
        self.at("2026-11-18T22:01:00+09:00")  # foundry's own quiet hours refuse this retry
        self.assertTrue(self.denied(self.pre(SEND, "toolu_B")))
        self.assertNotIn("pending", self.states())
