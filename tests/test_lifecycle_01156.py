"""0.1.156: `foundry repo release-tag` sets a repo's release_tag (a glob or none) and a merged PR of a `none` repo is
no-release."""

import json
import os
import subprocess
import sys

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)


class ReleaseTag(tf.Base):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.dir, "flows")
        subprocess.run(["git", "init", "-q", "-b", "main", self.repo], check=True)
        self.foundry("repo", "add", "flows", "--path", self.repo)

    def entry(self):
        with open(os.path.join(self.dir, "repos.json")) as f:
            return json.load(f)["flows"]

    def test_set_none_then_clear(self):
        self.foundry("repo", "release-tag", "flows", "none")
        self.assertEqual(self.entry()["release_tag"], "none")
        import factory
        os.environ["FOUNDRY_STATE_DIR"], prev = self.dir, os.environ.get("FOUNDRY_STATE_DIR")
        try:
            self.assertIsNone(factory.release_tag("flows", {}))
        finally:
            if prev is None:
                os.environ.pop("FOUNDRY_STATE_DIR", None)
            else:
                os.environ["FOUNDRY_STATE_DIR"] = prev
        self.foundry("repo", "release-tag", "flows", "--clear")
        self.assertNotIn("release_tag", self.entry())

    def test_a_lead_may_not_set_it(self):
        self.env.update({"FOUNDRY_ROLE": "line-lead", "FOUNDRY_UNIT": "x"})
        self.foundry("repo", "release-tag", "flows", "none", ok=(1, 2))
        self.assertNotIn("release_tag", self.entry())

    def test_unknown_repo_is_refused(self):
        self.foundry("repo", "release-tag", "nope", "none", ok=(1, 2))
