"""0.1.189: (1) Opus 5.6 and Sonnet 5.6 are priced and the aliases point at them; (2) prompts agree with what the
code does: a reviewer is asked together with the same assignee, no heredoc advice, no script-path form in the
auto mode rules, and production stays out of the pinned-merge rule."""
import json
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import factory  # noqa: E402


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def prompts():
    """Every agent and skill file, by relative path."""
    out = {f"agents/{n}": read("agents", n) for n in sorted(os.listdir(os.path.join(ROOT, "agents")))}
    for n in sorted(os.listdir(os.path.join(ROOT, "skills"))):
        out[f"skills/{n}/SKILL.md"] = read("skills", n, "SKILL.md")
    return out


class Prices(unittest.TestCase):
    def setUp(self):
        self.prices = json.loads(read("defaults", "prices.json"))

    def test_5_6_models_are_priced(self):
        for model, want in (("claude-opus-5-6", (4.0, 20.0)), ("claude-sonnet-5-6", (2.0, 10.0))):
            name, price = factory._price(model, self.prices)
            self.assertEqual(name, model)
            self.assertEqual((price["input"], price["output"]), want)

    def test_earlier_models_stay_priced(self):
        # transcripts of sessions that ran before the switch are still counted
        for model in ("claude-opus-5-5", "claude-sonnet-5-5"):
            self.assertEqual(factory._price(model, self.prices)[0], model)

    def test_every_alias_foundry_spawns_has_a_price(self):
        table = json.loads(read("defaults", "models.json"))
        used = set(re.findall(r'"model": "([a-z]+)"', json.dumps(table)))
        self.assertTrue(used)
        for alias in used:
            self.assertIn(self.prices["aliases"][alias], self.prices["models"])

    def test_the_skill_names_the_models_the_aliases_run(self):
        skill = read("skills", "model-selection", "SKILL.md")
        for alias, model in self.prices["aliases"].items():
            self.assertIn(f"(`{alias}`, `{model}`)", skill)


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


if __name__ == "__main__":
    unittest.main()
