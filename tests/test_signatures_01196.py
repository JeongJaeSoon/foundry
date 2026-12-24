"""0.1.196: GitHub and Jira/Confluence comments have their own signatures (sync.github.footer, sync.jira.footer,
sync.jira.footer_html) over sync.comment_footer, never two on one comment; a new stream reads the battery first."""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import battery  # noqa: E402
import prefs  # noqa: E402
import sync  # noqa: E402
import watchers  # noqa: E402

JIRA = "mcp__plugin_acme_acme-atlassian__addOrEditJiraIssueComment"
PAGE = "mcp__plugin_acme_acme-atlassian__createConfluenceComment"
TEXT = "🤖 made by a test"
IMG = "![made by a test](https://example.com/sig.png)"
EMOJI = '<span data-type="emoji" data-shortname=":sig:" data-emoji-id="e-1" data-emoji-text=":sig:">:sig:</span>'


class Signatures(tf.Base):
    def prefs(self, github="", jira="", jira_html=""):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"sync": {"comment_footer": TEXT, "github": {"footer": github},
                                "jira": {"footer": jira, "footer_html": jira_html}}}, f)

    def jira(self, body, **ti):
        out = self.hook("PreToolUse", raw=True, tool_name=JIRA,
                        tool_input={"cloudId": "c", "issueIdOrKey": "PROJ-1", "commentBody": body, **ti})
        return out and out["hookSpecificOutput"]["updatedInput"]["commentBody"]

    def page(self, fmt, value):
        out = self.hook("PreToolUse", raw=True, tool_name=PAGE,
                        tool_input={"cloudId": "c", "contentId": "1", "body": {"format": fmt, "value": value}})
        return out and out["hookSpecificOutput"]["updatedInput"]["body"]

    def github(self, body):
        fd, path = tempfile.mkstemp(prefix="foundry-sb-", suffix=".md", dir="/tmp")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(body)
            self.env["FOUNDRY_ROLE"] = "foreman"
            out = self.hook("PreToolUse", raw=True, tool_name="Bash",
                            tool_input={"command": f"gh issue comment 7 -R o/r --body-file {path}"})
            new = out["hookSpecificOutput"]["updatedInput"]["command"].split()[-1] if out else path
            with open(new) as f:
                return f.read()
        finally:
            os.remove(path)

    def test_each_target_reads_its_own(self):
        self.prefs(github=IMG, jira=":sig:", jira_html=EMOJI)
        self.assertEqual(self.github("done"), f"done\n\n{IMG}\n")
        self.assertEqual(self.jira("done"), "done\n\n:sig:")
        self.assertEqual(self.jira("<p>done</p>", contentFormat="html"), f"<p>done</p><p>{EMOJI}</p>")
        self.assertEqual(self.page("html", "<p>done</p>"), {"format": "html", "value": f"<p>done</p><p>{EMOJI}</p>"})
        self.assertEqual(self.page("markdown", "done"), {"format": "markdown", "value": "done\n\n:sig:"})

    def test_empty_ones_fall_back_to_the_common_text(self):
        self.prefs()
        self.assertEqual(self.github("done"), f"done\n\n{TEXT}\n")
        self.assertEqual(self.jira("done"), f"done\n\n{TEXT}")
        self.assertEqual(self.jira("<p>done</p>", contentFormat="html"), f"<p>done</p><p>{TEXT}</p>")
        self.prefs(jira_html=EMOJI)  # the emoji only works in HTML: markdown keeps the text
        self.assertEqual(self.jira("done"), f"done\n\n{TEXT}")

    def test_no_second_signature_whichever_form_is_there(self):
        self.prefs(github=IMG, jira_html=EMOJI)
        for sig in (TEXT, IMG):
            self.assertEqual(self.github(f"done\n\n{sig}\n"), f"done\n\n{sig}\n")
            self.assertIsNone(self.jira(f"done\n\n{sig}"))
        self.assertIsNone(self.jira("done\n\n:sig:"))
        for sig in (TEXT, EMOJI, EMOJI.replace("<span ", '<span data-local-id="a1" ')):
            for body in (f"<p>done</p><p>{sig}</p>\n", f"<p>done<br>{sig}</p>"):
                self.assertIsNone(self.jira(body, contentFormat="html"), body)
        self.assertIsNotNone(self.jira(f"{TEXT} is how it ends, not here"))

    def test_what_is_left_alone(self):
        self.prefs(jira_html=EMOJI)
        self.assertIsNone(self.jira("", contentFormat="html"))  # media only
        self.assertIsNone(self.page("markdown", "x" * 4090))  # over the tool's limit once signed
        self.assertIsNone(self.page("markdown", None))

    def test_a_jira_item_asks_for_html_only_when_the_signature_needs_it(self):
        base = prefs.defaults()
        self.assertNotIn("contentFormat", sync.instructions("jira", base))
        p = prefs.merge(base, {"sync": {"jira": {"footer_html": EMOJI}}})
        self.assertIn("contentFormat: html", sync.instructions("jira", p))
        self.assertNotIn("contentFormat", sync.instructions("linear", p))

    def test_the_defaults_are_neutral_and_validate(self):
        d = prefs.defaults()["sync"]
        self.assertEqual((d["github"]["footer"], d["jira"]["footer"], d["jira"]["footer_html"]), ("", "", ""))
        self.assertTrue(prefs.validate({"sync": {"github": {"footer": 3}}}))
        self.assertEqual(sync.footer({"sync": {"jira": {"footer": "x"}, "comment_footer": TEXT}}), TEXT)  # Linear


class BatteryFirst(tf.Base):
    def test_a_new_stream_reads_the_battery_before_any_other_work(self):
        ran = []

        def step(name, ret):
            def run(*_a, **_k):
                ran.append(name)
                return ret
            return run
        others = {k: step(k, ([], [])) for k in watchers.KINDS if k != "pressure"}
        with mock.patch.dict(os.environ, self.env), mock.patch.dict(watchers.CYCLES, others), \
                mock.patch.object(battery, "cycle", step("battery", ([], []))), \
                mock.patch.object(watchers, "sample", step("sample", {})):
            watchers.stream("all", once=True)
        self.assertEqual(ran[:3], ["battery", "sample", "github"])


if __name__ == "__main__":
    unittest.main()
