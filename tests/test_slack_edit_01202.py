"""0.1.202: an edited Slack message (slack_edit_message) and an upload's initial_comment are signed like a sent one, once.
An edit posts nothing new, so the broadcast and duplicate rules do not apply to it and nothing is recorded in the send
ledger; quiet hours apply only when the new text mentions someone (an added mention can notify). Plan mode and the
masked-token guard hold for it as for a send."""

import os
import re
import sys

import test_foundry as tf
from test_hook_routing import routed

sys.path.insert(0, tf.SCRIPTS)
import slackguard as sg  # noqa: E402

EDIT = "mcp__plugin_acme_acme-slack__slack_edit_message"
UPLOAD = "mcp__plugin_acme_acme-slack__slack_complete_file_upload"
SEND = "mcp__plugin_acme_acme-slack__slack_send_message"
FOOT = ":test-footer:"
NIGHT = "2026-11-18T22:30:00+09:00"
TS = "1795440600.000100"


class SlackEdit(tf.Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            f.write('{"slack": {"footer": "%s"}}' % FOOT)

    def pre(self, tool, ti, **who):
        return self.hook("PreToolUse", raw=True, tool_name=tool, tool_input=ti, **who)

    def edit(self, text, channel="C1", **who):
        return self.pre(EDIT, {"channel_id": channel, "message_ts": TS, "message": text}, **who)

    def updated(self, out):
        return ((out or {}).get("hookSpecificOutput") or {}).get("updatedInput")

    def test_the_hook_sees_an_edit_before_it_runs(self):
        for tool in (EDIT, "mcp__claude_ai_Slack__slack_edit_message"):
            self.assertTrue(routed("PreToolUse", tool), tool)
            self.assertTrue(sg.is_slack_edit(tool), tool)
            self.assertFalse(sg.is_slack_send(tool), tool)

    def test_an_edit_is_signed_without_a_permission_decision(self):
        out = self.edit("고친 본문\n")
        self.assertEqual(self.updated(out), {"channel_id": "C1", "message_ts": TS, "message": f"고친 본문\n\n{FOOT}"})
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    def test_a_signed_edit_is_left_alone(self):
        for text in (f"본문\n\n{FOOT}", f"본문\n{FOOT}\n", f"본문 {FOOT}", FOOT):
            self.assertIsNone(self.updated(self.edit(text)), text)

    def test_text_added_below_the_old_signature_keeps_one_signature(self):
        for text in (f"본문\n\n{FOOT}\n\n추가", f"본문\n\n{FOOT}\n\n추가\n\n{FOOT}"):
            self.assertEqual(self.updated(self.edit(text))["message"], f"본문\n\n추가\n\n{FOOT}")

    def test_an_edit_is_neither_a_duplicate_nor_recorded(self):
        ask = "<@U1> レビューお願いします https://github.com/example-org/webapp/pull/12"
        self.pre(SEND, {"channel_id": "C1", "message": ask})
        self.hook("PostToolUse", tool_name=SEND, tool_input={"channel_id": "C1", "message": ask},
                  tool_response={"ok": True})
        before = self.snap()["sends"]
        for _ in range(2):
            self.assertFalse(self.denied(self.edit(ask)))
        self.assertEqual(self.snap()["sends"], before)

    def test_quiet_hours_hold_only_an_edit_that_mentions_someone(self):
        self.env["FOUNDRY_NOW"] = NIGHT
        self.assertFalse(self.denied(self.edit("오타 수정")))
        for who in ("<@U1>", "<!subteam^S1>", "<!here>", "<!channel>"):
            out = self.edit(f"{who} 확인 부탁드립니다")
            self.assertTrue(self.denied(out), who)
            why = out["hookSpecificOutput"]["permissionDecisionReason"]
            self.assertIn("quiet hours", why)
            self.assertNotIn("slack_schedule_message", why)  # an edit cannot be scheduled
        self.foundry("send", "allow-now", "--channel", "C1", "--reason", "owner: edit it now")
        self.assertFalse(self.denied(self.edit("<@U1> 확인 부탁드립니다")))

    def test_plan_mode_denies_an_edit(self):
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha")
        self.record("unit.mode", id="alpha", mode="plan")
        out = self.edit("본문", **tf.LEAD)
        self.assertTrue(self.denied(out))
        self.assertIn("plan mode", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_an_upload_comment_is_signed_once(self):
        ti = {"channel_id": "C1", "file_id": "F1", "initial_comment": "자료입니다"}
        signed = self.updated(self.pre(UPLOAD, ti))
        self.assertEqual(signed, {**ti, "initial_comment": f"자료입니다\n\n{FOOT}"})
        self.assertEqual(sg.idempotency_keys(ti)[0], sg.idempotency_keys(
            {**ti, "initial_comment": f"자료입니다\n\n{sg._footer()}"})[0])  # signed or not, one ledger key
        self.assertIsNone(self.updated(self.pre(UPLOAD, {**signed, "file_id": "F2"})))

    def test_an_upload_without_a_comment_gets_none(self):
        for n, extra in enumerate(({}, {"initial_comment": ""}, {"initial_comment": "  "})):
            self.assertIsNone(self.updated(self.pre(UPLOAD, {"channel_id": "C1", "file_id": f"F{n}", **extra})))

    def test_an_edit_is_denied_when_its_guard_crashed(self):
        import hook
        self.assertTrue(hook.fail_closed({"tool_name": EDIT}))

    def test_only_the_edit_was_added_to_the_matchers(self):
        for event in ("PostToolUse", "PostToolUseFailure"):
            self.assertFalse(routed(event, EDIT), event)
        self.assertFalse(re.search(sg.EDIT_RE, "mcp__x__slack_delete_message"))
