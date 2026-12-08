import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRITES = ("createConfluencePage", "updateConfluencePage", "createConfluenceFooterComment",
          "createConfluenceInlineComment")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def tools(agent):
    return [t.strip() for t in read("agents", agent).split("\ntools:", 1)[1].split("\n", 1)[0].split(",")]


class ConfluenceWriteTools(unittest.TestCase):
    def test_line_lead_and_dispatcher_can_write_confluence(self):
        for agent in ("line-lead.md", "dispatcher.md"):
            for name in WRITES:
                self.assertIn(f"mcp__atlassian__{name}", tools(agent), (agent, name))

    def test_tool_missing_rule_is_documented(self):
        for path in (("skills", "foundry-lead-loop", "SKILL.md"), ("agents", "line-lead.md"),
                     ("agents", "shop-boss.md"), ("agents", "foreman.md")):
            self.assertIn("tool missing:", read(*path), path)

    def test_foreman_proposes_a_pr_and_keeps_owner_only_tools_a_card(self):
        text = read("agents", "foreman.md")
        self.assertIn("PR to the foundry repo", text)
        self.assertIn("owner-only (prod, secrets, logins)", text)


if __name__ == "__main__":
    unittest.main()
