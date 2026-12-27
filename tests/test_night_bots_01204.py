"""0.1.204: in Slack quiet hours a post that calls no person, is no review ask or reminder, and either mentions a bot of
prefs slack.night_bots in a channel or goes to one of slack.night_channels goes out. Everything else, and whatever the
guard cannot read for certain, waits as before; scheduling, edits, dedup and the broadcast rule are unchanged."""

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
PREFS = {"slack": {"footer": ":test-footer:", "night_bots": [BOT], "night_channels": [OWN]}}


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
                     f"<\u200b@{PERSON}>", "a\u200b@here", f"&lt;@{PERSON}&gt;", "&#64;here", f"<\\@{PERSON}>", "\\@here",
                     f"<@{BOT}|<@{PERSON}>>", f"<@{BOT}|x @here>"):
            self.waits(f"<@{BOT}> {text}", "mentions someone")

    def test_without_a_known_owner_his_mention_waits_too(self):
        os.remove(os.path.join(self.dir, "config.json"))
        self.waits(f"<@{BOT}> <@{OWNER}>", "mentions someone")

    # rule 2: no review ask or reminder
    def test_a_review_ask_or_reminder_waits(self):
        for text in ("レビューお願いします", "please review", "REVIEW REQUEST", "리뷰 부탁드립니다", "リマインドです", "reminder"):
            for channel in ("C0TEAM001", OWN):
                self.waits(f"<@{BOT}> {text}", "review ask or reminder", channel=channel)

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

    # rule 3: a listed bot, or an owner-listed channel
    def test_everything_else_waits(self):
        self.waits("お知らせ: 更新しました", "no bot")
        self.waits("回答です", "no bot", thread_ts="1795440600.000100")
        for who in (PERSON, "D0PERSON1", "G0GROUP01", BOT):
            self.waits(f"<@{BOT}> hello", "direct message", channel=who)
        out = self.pre({"channel_id": "C0TEAM001", "file_id": "F1", "initial_comment": f"<@{BOT}> log"}, UPLOAD)
        self.assertIn("upload", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_a_bot_mention_that_calls_no_bot_does_not_count(self):
        for text in (f"`<@{BOT}>`", f"``<@{BOT}>``", f"```\n<@{BOT}>\n```", f"```\n<@{BOT}>", f"~~~\n<@{BOT}>\n~~~",
                     f"    <@{BOT}>", f"\\<@{BOT}>", f"&lt;@{BOT}&gt;"):
            self.waits(f"team notice\n\n{text}", "no bot")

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

    def test_without_the_prefs_everything_waits(self):
        for slack in ({"footer": "f"}, {"footer": "f", "night_bots": [], "night_channels": []}):
            self.prefs({"slack": slack})
            self.waits(f"<@{BOT}> hi", "mentions someone")
            self.waits("test", "no bot", channel=OWN)

    def test_the_prefs_hold_ids_only(self):
        import prefs
        shipped = prefs.defaults()["slack"]
        self.assertEqual((shipped["night_bots"], shipped["night_channels"]), ([], []))
        self.assertEqual(prefs.validate(PREFS), [])
        for bad in ({"night_bots": ["bot"]}, {"night_bots": BOT}, {"night_bots": [OWN]}, {"night_channels": ["#own"]},
                    {"night_channels": [PERSON]}, {"night_channels": [["C1"]]}):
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
        why = self.why("お知らせ")
        for words in ("slack_schedule_message", "listed bot", "do not reword", "Only the owner"):
            self.assertIn(words, why)

    def state(self):
        return mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir})
