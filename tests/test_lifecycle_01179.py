"""0.1.179: the self-imposed tracker write limits are lifted (description, field and posted-comment edits on request);
the one guard left is the mask guard: a Jira/Confluence write or a gh comment/edit body carrying PII-mask tokens from
a masked MCP read is refused."""

import json
import os
import re
import sys
import unittest

import test_foundry as tf

ROOT = os.path.dirname(tf.SCRIPTS)
sys.path.insert(0, tf.SCRIPTS)
import maskguard  # noqa: E402

P = "mcp__plugin_acme_acme-atlassian__"
WRITES = ["addOrEditJiraIssueComment", "editJiraIssue", "createJiraIssue", "createConfluenceContent",
          "updateConfluenceContent", "createConfluenceComment", "updateConfluenceComment"]


def read(*parts):
    with open(os.path.join(ROOT, *parts)) as f:
        return f.read()


class Tokens(unittest.TestCase):
    def test_finds_the_masked_shapes(self):
        self.assertEqual(maskguard.tokens("a <PERSON> b <ORGANIZATION> c <PERSON>"), ["PERSON", "ORGANIZATION"])
        self.assertEqual(maskguard.tokens("<EMAIL_ADDRESS_2> &lt;LOCATION&gt; \\u003cIP_ADDRESS\\u003e"),
                         ["EMAIL_ADDRESS", "LOCATION", "IP_ADDRESS"])

    def test_placeholders_and_slack_markup_pass(self):
        for text in ("<KEY>", "<unit>", "<@U123>", "<https://x.y/p|x>", "<Person>", "`<owner/repo#n>`", "<PR>"):
            self.assertEqual(maskguard.tokens(text), [], text)


class Decision(unittest.TestCase):
    def test_every_tracker_write_with_a_token_is_refused(self):
        for name in WRITES:
            why = maskguard.decision(P + name, {"cloudId": "c", "body": "owner: <PERSON>"})
            self.assertIn("<PERSON>", why or "", name)
            self.assertIn("source text you hold", why)

    def test_nested_description_and_comment_edit_are_scanned(self):
        ti = {"issueIdOrKey": "PROJ-1", "fields": {"description": {"type": "doc", "content": [
            {"type": "text", "text": "team <ORGANIZATION>"}]}}}
        self.assertIn("<ORGANIZATION>", maskguard.decision(P + "editJiraIssue", ti))
        self.assertTrue(maskguard.decision(P + "addOrEditJiraIssueComment",
                                           {"commentId": "9", "commentBody": "hi <PERSON>"}))

    def test_clean_writes_reads_and_slack_pass(self):
        self.assertIsNone(maskguard.decision(P + "editJiraIssue", {"fields": {"description": "## 背景\n- <KEY>"}}))
        self.assertIsNone(maskguard.decision(P + "getJiraIssue", {"x": "<PERSON>"}))
        self.assertIsNone(maskguard.decision("mcp__s__slack_send_message", {"message": "<PERSON>"}))

    def test_gh_bodies_inline_and_from_file(self):
        self.assertTrue(maskguard.decision("Bash", {"command": "gh pr comment 3 -R o/r --body 'x <PERSON>'"}))
        self.assertIsNone(maskguard.decision("Bash", {"command": "gh pr view 3 -R o/r --json body"}))
        path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "foundry-mask-test01179.md")
        try:
            with open(path, "w") as f:
                f.write("from the read: <LOCATION>\n")
            self.assertTrue(maskguard.decision("Bash", {"command": f"gh issue edit 7 -R o/r --body-file {path}"}))
            with open(path, "w") as f:
                f.write("clean body\n")
            self.assertIsNone(maskguard.decision("Bash", {"command": f"gh issue comment 7 -R o/r --body-file {path}"}))
        finally:
            os.remove(path)


class Hook(tf.Base):
    def pre(self, tool, ti):
        return self.hook("PreToolUse", raw=True, tool_name=tool, tool_input=ti)

    def test_hook_denies_a_masked_description_edit_and_signs_a_clean_comment(self):
        out = self.pre(P + "editJiraIssue", {"issueIdOrKey": "PROJ-1", "fields": {"description": "by <PERSON>"}})
        self.assertTrue(self.denied(out), out)
        out = self.pre(P + "addOrEditJiraIssueComment", {"issueIdOrKey": "PROJ-1", "commentBody": "- done"})
        self.assertFalse(self.denied(out), out)

    def test_matcher_routes_the_write_tools_to_the_hook(self):
        hooks = json.loads(read("hooks", "hooks.json"))["hooks"]["PreToolUse"]
        rx = re.compile(hooks[0]["matcher"])
        for name in WRITES:
            self.assertTrue(rx.search(P + name), name)


class Text(unittest.TestCase):
    def test_bans_are_gone_and_the_mask_line_is_there(self):
        d = read("agents", "dispatcher.md")
        for gone in ("Never edit an issue description", "never edit fields or the description",
                     "Comments only, never a description edit"):
            self.assertNotIn(gone, d)
        self.assertIn("PII-mask tokens", d)
        for name in ("hand.md", "hand-light.md", "hand-heavy.md"):
            self.assertNotIn("Jira description", read("agents", name), name)
        self.assertNotIn("description edits |", read("docs", "concepts.md"))
        self.assertNotIn("Jira description edits, or", read("docs", "recommended-automode.md"))


if __name__ == "__main__":
    unittest.main()
