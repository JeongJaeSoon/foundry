"""0.1.157: release tags are read past GitHub's first page. GitHub lists tags by name, so in a repo that releases
several apps the first 100 tags can hold only the last-named families, and a PR released in an earlier-named family
(core-rel-* behind web-rel-*) stayed release-wait forever."""

import json
import os
import sys

import test_foundry as tf
import test_watchers as tw

sys.path.insert(0, tf.SCRIPTS)

SHA = "c0ffee1"
CMP = "api repos/o/r/compare/c0ffee1..."
CORE = "core-rel-20261127181624"


class TagPages(tw.Streams):
    def setUp(self):
        super().setUp()
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="MERGED")
        p = os.path.join(self.dir, "repos.json")
        repos = json.load(open(p)) if os.path.exists(p) else {}
        repos["r"] = {"path": os.path.join(self.dir, "no-clone"), "slug": "o/r",
                      "release_paths": [["apps/web/**", "web-rel-*"], ["*", "core-rel-*"]]}
        with open(p, "w") as f:
            json.dump(repos, f)

    def test_a_tag_on_the_second_page_is_found(self):
        first = [{"name": f"web-rel-202611{i:08d}"} for i in range(100)]
        self.gh({"o/r#5": {"mergeCommit": {"oid": SHA}, "files": [{"path": "cmd/main.go"}]},
                 "api repos/o/r/tags?per_page=100": first,
                 "api repos/o/r/tags?per_page=100&page=2": [{"name": CORE}],
                 CMP + CORE: {"status": "ahead", "ahead_by": 3}})
        self.stream("github")
        self.assertEqual([r["tag"] for r in self.ops("pr.released")], [CORE])


def load_tests(loader, tests, pattern):  # only this case, not the Streams cases it inherits
    return loader.loadTestsFromNames(["test_a_tag_on_the_second_page_is_found"], TagPages)
