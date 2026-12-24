"""0.1.87: the Slack hook appends prefs slack.footer to every message (send, schedule, draft) through the PreToolUse
updatedInput, so no prompt, skill or lint asks anyone for it. Since 0.1.197 a thread reply gets it too; a reply draft
does not."""

import os
import re

import test_foundry as tf

ROOT = os.path.dirname(tf.SCRIPTS)
SEND = "mcp__plugin_acme_acme-slack__slack_send_message"
SCHED = "mcp__plugin_acme_acme-slack__slack_schedule_message"
DRAFT = "mcp__plugin_acme_acme-slack__slack_send_message_draft"
FOOT = "🤖 test footer"
BODY = ":kyouyuu-1:\n\n\n**[foundry] 일보**\n\n가동 라인 2"


class Footer(tf.Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            f.write('{"slack": {"footer": "%s"}}' % FOOT)

    def pre(self, tool, ti):
        return self.hook("PreToolUse", raw=True, tool_name=tool, tool_input=ti)

    def updated(self, out):
        return ((out or {}).get("hookSpecificOutput") or {}).get("updatedInput")

    def test_missing_footer_is_appended_without_a_permission_decision(self):
        for ch, tool, extra in (("C1", SEND, {}), ("C6", SCHED, {"post_at": "1795172400"}), ("C7", DRAFT, {})):
            out = self.pre(tool, {"channel_id": ch, "message": BODY, **extra})
            self.assertEqual(self.updated(out)["message"], f"{BODY}\n\n{FOOT}", tool)
            self.assertNotIn("permissionDecision", out["hookSpecificOutput"], tool)

    def test_a_present_footer_is_not_doubled(self):
        for n, extra in enumerate(({}, {"thread_ts": "1.2"})):
            for m, text in enumerate((f"{BODY}\n\n{FOOT}", f"{BODY}\n{FOOT}\n", f"고맙습니다 {FOOT}", FOOT)):
                ti = {"channel_id": f"C2{n}{m}", "message": text, **extra}
                self.assertIsNone(self.updated(self.pre(SEND, ti)), text)

    def test_a_thread_reply_gets_it_on_its_own_line(self):
        for n, (tool, extra) in enumerate(((SEND, {}), (SEND, {"reply_broadcast": False}), (SCHED, {"post_at": "1795172400"}))):
            for m, text in enumerate(("확인했습니다", "정리:\n- 하나\n- 둘\n", "- 하나\n  - 안쪽")):
                ti = {"channel_id": f"C3{n}{m}", "thread_ts": "1.2", "message": text, **extra}
                self.assertEqual(self.updated(self.pre(tool, ti)), {**ti, "message": f"{text.rstrip()}\n\n{FOOT}"})

    def test_a_reply_draft_is_left_as_it_is(self):
        self.assertIsNone(self.updated(self.pre(DRAFT, {"channel_id": "C8", "thread_ts": "1.2", "message": "확인했습니다"})))

    def test_owner_footer_from_prefs(self):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            f.write('{"slack": {"footer": "— owner footer"}}')
        out = self.pre(SEND, {"channel_id": "C4", "message": "<@U0000000001> 확인 부탁드립니다"})
        self.assertTrue(self.updated(out)["message"].endswith("\n\n— owner footer"))

    def test_the_ledger_key_ignores_the_footer(self):
        self.pre(SEND, {"channel_id": "C5", "message": BODY})
        self.hook("PostToolUse", tool_name=SEND, tool_input={"channel_id": "C5", "message": f"{BODY}\n\n{FOOT}"},
                  tool_response={"ok": True, "ts": "1795440600.000100"})
        self.assertTrue(self.denied(self.pre(SEND, {"channel_id": "C5", "message": BODY})))  # a resend is a duplicate

    def test_a_signed_reply_is_the_same_message_as_an_unsigned_one(self):
        ti = {"channel_id": "C9", "thread_ts": "1.2", "message": "확인했습니다"}
        signed = self.updated(self.pre(SEND, ti))
        self.hook("PostToolUse", tool_name=SEND, tool_input=signed, tool_response={"ok": True, "ts": "1795440600.000200"})
        self.assertTrue(self.denied(self.pre(SEND, ti)))
        self.assertTrue(self.denied(self.pre(SEND, signed)))

    def test_no_prompt_mentions_the_slack_footer(self):
        rx = re.compile(r"slack\.footer|signature|が作成|서명|署名", re.I)
        hits = []
        for top in ("agents", "skills"):
            for d, _, files in os.walk(os.path.join(ROOT, top)):
                for n in files:
                    if n.endswith(".md"):
                        with open(os.path.join(d, n), encoding="utf-8") as f:
                            hits += [f"{n}:{i}" for i, ln in enumerate(f, 1) if rx.search(ln)]
        self.assertEqual(hits, [])
