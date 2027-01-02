"""0.1.204, widened in 0.1.207: in Slack quiet hours only a review ask or reminder, a post that calls anyone but the owner
and the bots of prefs slack.night_bots, a DM or group DM, and what the guard cannot read for certain wait. Every other post
goes out, in any channel or thread; scheduling, uploads, edits, dedup and the broadcast rule are unchanged."""

import json
import os
import sys
from unittest import mock

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import slackguard as sg  # noqa: E402

SERVER = "mcp__plugin_acme_acme-slack__slack_"
SEND, UPLOAD, EDIT, SCHEDULE = (SERVER + x for x in (
    "send_message", "complete_file_upload", "edit_message", "schedule_message"))
NIGHT = "2026-11-18T22:30:00+09:00"
DAY = "2026-11-18T12:00:00+09:00"
BOT, OWNER, PERSON, OWN = "U0BOT0001", "U0OWNER01", "U0PERSON1", "C0OWN0001"
GROUP_DM = "C0GROUPDM"  # Slack gives a group DM the same kind of id as a channel
PREFS = {"slack": {"footer": ":test-footer:", "night_bots": [BOT], "night_channels": [OWN],
                   "night_hold_channels": [GROUP_DM]}}


class NightBots(tf.Base):
    def setUp(self):
        super().setUp()
        self.env["FOUNDRY_NOW"] = NIGHT
        self.prefs(PREFS)
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({"owner_slack_user_id": OWNER}, f)

    def prefs(self, p):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump(p, f)

    def pre(self, ti, tool=SEND):
        return self.hook("PreToolUse", raw=True, tool_name=tool, tool_input=ti)

    def why(self, message, channel="C0TEAM001", tool=SEND, **extra):
        out = self.pre({"channel_id": channel, "message": message, **extra}, tool)
        return out["hookSpecificOutput"]["permissionDecisionReason"] if self.denied(out) else None

    def passes(self, message, **kw):
        self.assertIsNone(self.why(message, **kw), message)

    def waits(self, message, says="quiet hours", **kw):
        why = self.why(message, **kw)
        self.assertIsNotNone(why, message)
        self.assertIn(says, why, message)

    # what goes out
    def test_a_post_that_calls_nobody_goes_out_anywhere(self):
        for i, text in enumerate((
                "お知らせ: 更新しました", "アラート調査の結果: エラーが再度発生し、原因は設定でした", "배포 결과 공유합니다",
                "the review comments are fixed", "レビュー指摘を反映しました", "리뷰 반영해서 올렸습니다",
                f"<@{OWNER}> done", "see <https://example.com/a?b=1&c=2|the log> and <#C0TEAM002>", "`code` ok")):
            self.passes(text)
            self.passes(text, thread_ts=f"179544060{i}.000100")
        self.passes("done", channel="C0TEAM002", thread_ts="1795440600.000100", reply_broadcast=True)
        self.waits("再度ご確認お願いします", "reply_broadcast", thread_ts="1795440600.000100", reply_broadcast=True)

    def test_work_on_review_comments_with_a_bot_goes_out(self):
        self.passes(f"<@{BOT}> please fix the review comments")
        self.passes(f"<@{BOT}> レビュー指摘を直してください")
        self.passes(f"<@{BOT}> 리뷰 코멘트 반영해 주세요")

    def test_a_message_to_a_listed_bot_goes_out(self):
        self.passes(f"<@{BOT}> CI の失敗を直してください")
        self.passes(f"<@{BOT}|Bot> thread answer", thread_ts="1795440600.000100")
        self.passes(f"<@{BOT}|@Bot> <@{OWNER}> mail a@example.com, pin tool@1.2.3")

    def test_a_post_to_the_owners_own_channel_goes_out(self):
        self.passes("표시 시험", channel=OWN)
        self.passes(f"<@{OWNER}> 표시 시험", channel=OWN)
        self.assertFalse(self.denied(self.pre({"channel_id": OWN, "file_id": "F1", "title": "capture"}, UPLOAD)))

    def test_it_is_still_signed_and_deduplicated(self):
        ti = {"channel_id": "C0TEAM001", "message": f"<@{BOT}> go on"}
        out = self.pre(ti)
        self.assertTrue(out["hookSpecificOutput"]["updatedInput"]["message"].endswith(":test-footer:"))
        self.assertIn("Duplicate", self.pre(ti)["hookSpecificOutput"]["permissionDecisionReason"])

    # rule 1: nobody but the owner and listed bots
    def test_a_mention_of_anyone_else_waits(self):
        for who in (f"<@{PERSON}>", f"<@{PERSON}|Bot>", f"<@{PERSON.lower()}>", f"<@{BOT.lower()}>", "<!subteam^S0TEAM01>",
                    "<!subteam^S0TEAM01|@team>", "<@S0TEAM01>", "<!here>", "<!here|here>", "<!channel>", "<!everyone>",
                    "<!Channel>", "@here", "@channel", "@everyone", "@HERE", "@tanaka", "確認@tanaka", "@team-a", "＠here"):
            for channel in ("C0TEAM001", OWN):
                self.waits(f"<@{BOT}> {who} hello", "mentions someone", channel=channel)

    def test_a_hidden_mention_waits(self):
        for text in (f"[<@{PERSON}>](https://example.com)", "[@here](https://example.com)", f"<https://example.com|<@{PERSON}>>",
                     "<https://example.com|@here>", f"`<@{PERSON}>`", f"```\n<@{PERSON}>\n```", "`@here`",
                     f"<\u200b@{PERSON}>", "a\u200b@here", f"&lt;@{PERSON}&gt;", "&#64;here", "&amp;#64;here", "&amp;lt;!here&amp;gt;", "＆lt;!here>", f"<\\@{PERSON}>", "\\@here",
                     f"<@{BOT}|<@{PERSON}>>", f"<@{BOT}|x @here>"):
            self.waits(text, "mentions someone")

    def test_without_a_known_owner_his_mention_waits_too(self):
        os.remove(os.path.join(self.dir, "config.json"))
        self.waits(f"<@{BOT}> <@{OWNER}>", "mentions someone")

    # rule 2: no review ask or reminder
    def test_a_review_ask_or_reminder_waits(self):
        for text in ("レビューお願いします", "レビューをお願いします", "レビュー\nお願いします", "レビューしてください", "レビューいただけますか",
                     "ﾚﾋﾞｭｰお願いします", "承認をお願いします", "approve お願いします", "再度ご確認お願いします", "リマインドです",
                     "please review", "please\nreview this", "REVIEW REQUEST", "could you review it", "needs review", "PTAL",
                     "review this PR", "waiting for your review", "please approve", "reminder", "gentle ping",
                     "리뷰 부탁드립니다", "리뷰 해주세요", "리뷰 한번 봐 주실 수 있나요", "검토 부탁드려요", "승인 부탁드립니다", "리마인드입니다"):
            for message, channel in ((text, "C0TEAM001"), (f"<@{BOT}> {text}", "C0TEAM001"), (text, OWN)):
                self.waits(message, "review ask or reminder", channel=channel)

    def test_a_hidden_review_ask_waits(self):
        for text in ("レ\u200bビューお願いします", "レビ\ufe0fュー お願い", "レ**ビュー**お願いします", "リ\u00adマインド", "re\u200bminder",
                     "please\u200breview", "리\u3164뷰 부탁", "리&#8203;뷰 부탁", "&#12524;ビューお願いします", "pl&amp;#101;ase review",
                     "ｐｌｅａｓｅ ｒｅｖｉｅｗ", "`レビューお願いします`"):
            self.waits(text, "review ask or reminder")

    def test_a_queued_review_ask_waits_in_any_channel(self):
        ask = "PR 12 をご確認ください"
        ti = {"message": f"<@{BOT}> PR 12  をご確認ください\n\n:test-footer:"}
        outbox = {"o1": {"kind": "review-ask", "channel": "C0TEAM001", "text": ask, "to": [PERSON], "prs": []}}
        with self.state():
            for channel in ("C0TEAM001", OWN):
                self.assertIn("review ask", sg.night_hold(SEND, {**ti, "channel_id": channel}, {}, outbox))
                self.assertIsNone(sg.night_hold(SEND, {**ti, "channel_id": channel}, {}, {}))

    def test_the_hook_hands_the_outbox_over(self):
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.foundry("outbox", "add", "alpha", "--kind", "review-ask", "--channel", "C0TEAM001", "--text",
                     "PR 12 をご確認ください", "--pr", "example-org/webapp#12", "--to", PERSON)
        self.waits(f"<@{BOT}> PR 12 をご確認ください", "review ask or reminder")

    # rule 3: no direct message, and uploads only to a listed channel
    def test_a_direct_message_waits(self):
        for who in (PERSON, BOT, "D0PERSON1", "G0GROUP01", "#general", "general", "c0team001"):
            self.waits("hello", "direct message", channel=who)
        for text in ("hello", f"<@{BOT}> hello"):
            self.waits(text, "night_hold_channels", channel=GROUP_DM)

    def test_a_dm_to_the_owner_goes_out(self):
        self.passes("hello", channel=OWNER)

    def test_an_upload_elsewhere_waits(self):
        out = self.pre({"channel_id": "C0TEAM001", "file_id": "F1", "initial_comment": f"<@{BOT}> log"}, UPLOAD)
        self.assertIn("upload", out["hookSpecificOutput"]["permissionDecisionReason"])

    # fail closed
    def test_what_cannot_be_read_waits(self):
        ok = {"channel_id": OWN, "message": "test"}
        with self.state():
            self.assertIsNone(sg.night_hold(SEND, {**ok, "blocks": None}, {}, {}))
            for extra in ({"blocks": [{"type": "section"}]}, {"attachments": "x"}, {"message": ["test"]}, {"message": " "},
                          {"channel": "C0TEAM001"}, {"text": {"a": 1}}, {"message": "test", "text": "<!here>"}):
                self.assertTrue(sg.night_hold(SEND, {**ok, **extra}, {}, {}), extra)
            self.assertIn("outbox", sg.night_hold(SEND, ok, {}, None))

    def test_the_hook_refuses_blocks(self):
        self.waits("test", "blocks", channel=OWN, blocks=[{"type": "section"}])

    def test_without_the_prefs_a_bot_is_like_anyone_else(self):
        for i, slack in enumerate(({"footer": "f"}, {"footer": "f", "night_bots": [], "night_channels": []})):
            self.prefs({"slack": slack})
            self.waits(f"<@{BOT}> hi", "mentions someone")
            self.passes(f"test {i}")

    def test_the_prefs_hold_ids_only(self):
        import prefs
        shipped = prefs.defaults()["slack"]
        self.assertEqual([shipped[k] for k in ("night_bots", "night_channels", "night_hold_channels")], [[], [], []])
        self.assertEqual(prefs.validate(PREFS), [])
        for bad in ({"night_bots": ["bot"]}, {"night_bots": BOT}, {"night_bots": [OWN]}, {"night_channels": ["#own"]},
                    {"night_channels": [PERSON]}, {"night_channels": [["C1"]]}, {"night_hold_channels": [PERSON]}):
            self.assertTrue(prefs.validate({"slack": bad}), bad)

    # unchanged
    def test_edits_and_schedules_are_judged_as_before(self):
        self.waits(f"<@{BOT}> fixed", "edited text", tool=EDIT, message_ts="1795440600.000100")
        self.waits(f"<@{BOT}> hi", "Schedule it for", tool=SCHEDULE, post_at="1795021200")

    def test_the_day_and_the_owners_allow_now_are_as_before(self):
        self.foundry("send", "allow-now", "--channel", "C0TEAM001", "--reason", "owner: send it now")
        self.passes(f"<@{PERSON}> hello")
        self.env["FOUNDRY_NOW"] = DAY
        self.passes(f"<@{PERSON}> hello there", channel="C0TEAM002")

    def test_the_refusal_says_what_goes_out_and_not_to_reword(self):
        why = self.why(f"<@{PERSON}> お知らせ")
        for words in ("slack_schedule_message", "any other channel post", "Do not reword", "Only the owner"):
            self.assertIn(words, why)

    def state(self):
        return mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir})
