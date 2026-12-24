"""0.1.195: the role prompts hold what a role may decide; procedures live in skills. The owner's rules stay in them."""

import os
import re
import unittest

import test_foundry as tf

AGENTS = os.path.join(tf.ROOT, "agents")
SKILLS = os.path.join(tf.ROOT, "skills")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as f:
        return f.read()


class Prompts(unittest.TestCase):
    def test_the_role_prompts_stay_short(self):
        for name, most in (("foreman.md", 2600), ("line-lead.md", 1700)):
            self.assertLess(len(read(AGENTS, name).split()), most, name + ": put a procedure in a skill")

    def test_every_skill_a_prompt_names_exists(self):
        for name in os.listdir(AGENTS):
            for skill in re.findall(r"\b(foundry-[a-z-]+) skill", read(AGENTS, name)):
                self.assertTrue(os.path.exists(os.path.join(SKILLS, skill, "SKILL.md")), f"{name}: {skill}")

    def test_what_stays_the_owners_is_in_the_prompt_itself(self):
        foreman, lead = read(AGENTS, "foreman.md"), read(AGENTS, "line-lead.md")
        for words in ("a tier-3 allow, prod Argo Sync, prune and rollback, logins and secrets, prefs `merge` / `release` / "
                      "`auto_trust_worktrees`", "never allow it; relay it", "change production without the owner's explicit order",
                      "delete uncommitted files without his words", "Words you only infer are not a quote",
                      "security controls and audit logs, IAM and network rules, irreversible deletions, messages to other "
                      "teams and approvals with his account are never low risk"):
            self.assertIn(words, foreman)
        for words in ("Production changes only on the owner's explicit order", "Prod Argo Sync, prune and rollback stay the owner's",
                      "never record the order yourself", "never re-run it in another form",
                      "Never read pod or container environment or key settings",
                      "never push to, commit on or merge that PR", "a secret or personal data is always removed"):
            self.assertIn(words, lead)


class ReleaseLead(tf.Base):
    def test_a_release_lead_is_pointed_at_its_skill_and_others_are_not(self):
        for uid, told in (("release-app-1", True), ("alpha", False)):
            self.record("unit.new", id=uid, title=uid, kind="project", status="queue")
            out = self.start_lead(uid, sid="S-" + uid)
            self.assertEqual("read the foundry-release skill first" in out["hookSpecificOutput"]["additionalContext"], told)


if __name__ == "__main__":
    unittest.main()
