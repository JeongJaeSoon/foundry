"""0.1.186: a new unit's id never holds a word a settings path deny rule matches (the id names `.foundry-<unit>/`).
Derived ids leave the word out, explicit ids are refused with a usable one, existing units keep theirs."""

import json
import os
import sys
import unittest
from unittest import mock

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import intake  # noqa: E402
import release  # noqa: E402
import unitids  # noqa: E402

RULES = ["Read(**/*token*)", "Edit(**/*token*)", "Write(**/*secret*)", "Edit(**/*.key)", "Read(**/.env*)"]


def globs(*rules):
    return [(g, r) for r in rules for g in [unitids._name_glob(r)] if g]


class Clean(unittest.TestCase):
    def test_only_the_matched_words_go(self):
        r = globs(*RULES)
        self.assertEqual(unitids.clean("rotate-token-shaped-names", r), "rotate-shaped-names")
        self.assertEqual(unitids.clean("Tokens.and_secrets-page", r), "and-page")
        self.assertEqual(unitids.clean("proj-7-api-key-env-page", r), "proj-7-api-key-env-page")  # extensions only
        self.assertEqual(unitids.clean("a.key", r), "a-key")
        self.assertEqual(unitids.clean("token-secret", r), "unit")

    def test_a_glob_over_two_words(self):
        self.assertEqual(unitids.clean("new-api-key-page", globs("Edit(**/*api-key*)")), "new-api-page")

    def test_rules_not_about_the_id_do_not_count(self):
        for rule in ("Edit(**/*)", "Edit(**)", "Edit(/tmp/*)", "Read(**/token/*)", "Read(**/config/*token*)",
                     "Read(//abs/*token*)", "Read(~/*token*)", "Read(**/*token*/a.txt)", "Bash(*token*)",
                     "Edit(**/.f*)"):
            self.assertEqual(unitids.clean("fix-token-page", globs(rule)), "fix-token-page", rule)
        for rule in ("Edit(*token*)", "Edit(/*token*)", "Edit(./**/*token*/**)", "MultiEdit(**/*TOKEN*)"):
            self.assertEqual(unitids.clean("fix-token-page", globs(rule)), "fix-page", rule)


class Units(tf.Base):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.dir, "co")
        self.rules(os.path.join(self.repo, ".claude", "settings.json"), RULES)
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump({"app": {"path": self.repo, "slug": "example-org/app"}}, f)
        p = mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir})
        p.start()
        self.addCleanup(p.stop)

    def rules(self, path, deny, **perms):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"permissions": {"deny": deny, **perms}}, f)

    def new(self, title, *args, ok=(0,)):
        return self.foundry("unit", "new", "--title", title, *args, ok=ok)[1]

    def test_a_title_cannot_bring_the_word_in(self):
        self.assertEqual(self.new("PROJ-7 replace token-shaped names", "--repo", "app")["unit"],
                         "proj-7-replace-shaped-names")
        self.assertEqual(self.new("Move the secret page")["unit"], "move-the-page")  # no repo yet: all repos count

    def test_titles_that_differ_in_the_word_get_two_ids_and_a_repeat_is_refused(self):
        a = self.new("rotate the token")["unit"]
        b = self.new("rotate the secret")["unit"]
        self.assertEqual(a, "rotate-the")
        self.assertTrue(b.startswith("rotate-the-"), b)
        self.assertIn("exists", self.new("rotate the token", ok=(1,))["error"])
        self.assertIn("exists", self.new("rotate the secret", ok=(1,))["error"])

    def test_an_explicit_id_is_refused_with_a_usable_one(self):
        for args in (("unit", "new", "--title", "t", "--id", "fix-token-page"),
                     ("inbox", "route", "--text", "new work", "--new", "fix-token-page")):
            err = self.foundry(*args, ok=(2,))[1]["error"]
            self.assertIn("*token*", err)
            self.assertIn("'fix-page'", err)
        self.assertNotIn("fix-token-page", self.snap()["units"])
        self.assertEqual(self.new("t", "--id", "fix-page")["unit"], "fix-page")

    def test_an_import_item_is_skipped_with_the_reason(self):
        f = os.path.join(self.dir, "in.json")
        with open(f, "w") as fh:
            json.dump([{"id": "old-token-work", "title": "a"}, {"id": "plain", "title": "b"}], fh)
        out = self.foundry("unit", "import", f)[1]
        self.assertEqual(out["imported"], ["plain"])
        self.assertIn("*token*", out["skipped"][0]["error"])

    def test_intake_refs_stay_distinct_and_stable(self):
        a, b = (intake.unit_id_for("github", f"example-org/{w}-store#7") for w in ("token", "secret"))
        self.assertNotEqual(a, b)
        for uid in (a, b):
            self.assertIsNone(unitids.refusal(uid))
            self.assertTrue(uid.startswith("github-example-org-store-7-"), uid)
        self.assertEqual(a, intake.unit_id_for("github", "example-org/token-store#7"))
        self.assertEqual(intake.unit_id_for("github", "example-org/app#7"), "github-example-org-app-7")

    def test_a_release_id_keeps_its_prefix(self):
        uid = release.release_id({"units": {}}, "example-org/token-store", cl.now())
        self.assertTrue(uid.startswith("release-store-"), uid)

    def test_an_existing_unit_keeps_its_id(self):
        self.record("unit.new", id="fix-token-page", title="older")
        self.foundry("unit", "checkpoint", "fix-token-page", "--note", "n")
        self.foundry("unit", "report", "fix-token-page", "--text", "r")
        self.foundry("handoff", "write", "fix-token-page", "--next", "go on")
        self.assertIn("exists", self.new("t", "--id", "fix-token-page", ok=(1,))["error"])
        self.assertIn("exists", self.new("Fix token page", ok=(1,))["error"])  # never a second unit for its title
        self.assertIn("fix-token-page", self.snap()["units"])

    def test_rules_come_from_every_settings_source_and_only_from_deny(self):
        managed, user = os.path.join(self.dir, "m", "managed-settings.json"), os.path.join(self.dir, "claude")
        self.rules(managed, ["Edit(**/*alpha*)"])
        self.rules(os.path.join(self.dir, "m", "managed-settings.d", "10.json"), ["Edit(**/*bravo*)"])
        self.rules(os.path.join(user, "settings.json"), ["Edit(**/*charlie*)"], allow=["Edit(**/*echo*)"])
        self.rules(os.path.join(self.repo, ".claude", "settings.local.json"), ["Edit(**/*delta*)"])
        with mock.patch.dict(os.environ, {"FOUNDRY_MANAGED_SETTINGS": managed, "CLAUDE_CONFIG_DIR": user}):
            self.assertEqual(unitids.clean("alpha-bravo-charlie-delta-echo-token"), "echo")

    def test_broken_settings_add_no_rule(self):
        for text in ("{", "[]", '{"permissions": []}', '{"permissions": {"deny": "x"}}', '{"permissions": {"deny": [1]}}'):
            with open(os.path.join(self.repo, ".claude", "settings.json"), "w") as f:
                f.write(text)
            self.assertIsNone(unitids.refusal("fix-token-page"), text)


if __name__ == "__main__":
    unittest.main()
