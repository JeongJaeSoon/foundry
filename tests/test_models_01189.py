"""0.1.189: (1) the model-selection skill names the model behind every alias; (2) prompts agree with what the code
does: a reviewer is asked together with the same assignee, no heredoc advice, no script-path form in the auto mode
rules, production stays out of the pinned-merge rule, and the PR-ready rule stops at the draft state; (3) prices and
cost are gone, and a journal that still holds `cost` records from an earlier version replays without them; (4) every
path a session must ask before editing has an Edit(path) rule, the only form Claude Code matches, for Write too."""
import json
import os
import re
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import foundrylib  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def prompts():
    """Every agent and skill file, by relative path."""
    out = {f"agents/{n}": read("agents", n) for n in sorted(os.listdir(os.path.join(ROOT, "agents")))}
    for n in sorted(os.listdir(os.path.join(ROOT, "skills"))):
        out[f"skills/{n}/SKILL.md"] = read("skills", n, "SKILL.md")
    return out


class Models(unittest.TestCase):
    def test_the_skill_names_a_model_for_every_alias_foundry_spawns(self):
        used = set(re.findall(r'"model": "([a-z]+)"', json.dumps(json.loads(read("defaults", "models.json")))))
        self.assertTrue(used)
        skill = read("skills", "model-selection", "SKILL.md")
        for alias in used:
            self.assertRegex(skill, rf"\(`{alias}`, `claude-{alias}-[0-9-]+`\)")


class PromptsMatchTheCode(unittest.TestCase):
    def test_a_reviewer_is_never_added_without_the_assignee(self):
        # review.py refuses the form without --add-assignee
        texts = {**prompts(), "scripts/watchers.py": read("scripts", "watchers.py")}
        for path, text in texts.items():
            for m in re.finditer(r"--add-reviewer <login>", text):
                self.assertTrue(text[m.end():].startswith(" --add-assignee <login>"), f"{path}: {m.group()}")

    def test_no_text_advises_a_heredoc(self):
        for path, text in {**prompts(), "scripts/sync.py": read("scripts", "sync.py")}.items():
            self.assertNotIn("<<'EOF'", text, path)
            self.assertNotIn("(a heredoc)", text, path)

    def test_automode_rules_name_the_commands_sessions_run(self):
        doc = read("docs", "recommended-automode.md")
        self.assertNotRegex(doc, r"scripts/(foundry|housekeep)\.py")
        self.assertNotIn("night window", doc)

    def test_the_pinned_merge_rule_leaves_production_to_the_owner(self):
        line = next(l for l in read("docs", "recommended-automode.md").splitlines() if '"Foundry pinned merge:' in l)
        excluded = line.split("Not covered:")[1]
        for word in ("--admin", "owner_only", "merge.owner_repos", "merge.owner_paths", "--match-head-commit"):
            self.assertIn(word, excluded)

    def test_the_pr_ready_rule_never_reaches_a_merge_or_a_review(self):
        line = next(l for l in read("docs", "recommended-automode.md").splitlines() if '"Foundry PR ready:' in l)
        granted, excluded = line.split("Not covered:")
        self.assertIn("own unit", granted)
        self.assertIn("owner has approved", granted)
        for word in ("merging", "approving", "another person"):
            self.assertNotIn(word, granted)
            self.assertIn(word, excluded)


class AskRules(unittest.TestCase):
    def test_protected_paths_ask_through_edit_rules_only(self):
        rules = foundrylib.load_config()["lead_ask_rules"]
        for path in ("~/.claude/**", "~/.claude.json", "**/.claude/settings*.json", "~/.local/state/foundry/**"):
            self.assertIn(f"Edit({path})", rules)
        self.assertEqual([r for r in rules if re.match(r"(Write|NotebookEdit|MultiEdit|Glob|Grep)\(", r)], [])


class NoCost(tf.Base):
    def test_no_price_table_or_dollar_amounts(self):
        self.assertFalse(os.path.exists(os.path.join(ROOT, "defaults", "prices.json")))
        for path, text in prompts().items():
            self.assertNotRegex(text, r"\$\d", path)

    def test_an_old_cost_record_is_ignored(self):
        self.foundry("unit", "new", "--id", "u1", "--title", "A")
        with open(os.path.join(self.dir, "journal.jsonl"), "a") as f:
            f.write(json.dumps({"ts": "2026-11-18T09:00:00+09:00", "op": "cost", "unit": "u1", "usd": 1.5,
                                "by_model": {}}) + "\n")
        _, m = self.foundry("board", "--format", "json")
        self.assertIn("u1", [r["id"] for s in m["sections"] for r in s["rows"]])
        self.assertNotIn("cost_usd", json.dumps(m))
        _, out = self.foundry("report", "handover", "--json")
        self.assertNotIn("1.50", out["text"])


if __name__ == "__main__":
    unittest.main()
