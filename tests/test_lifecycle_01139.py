"""0.1.139: in a repo that releases several apps from one history, a merged PR is released in the first tag of an app
whose paths it touches (repos.json `release_paths`, set with `foundry repo release-paths`), not the first tag of any
app; and `foundry release correct` re-records a PR's release tag, superseding a wrong pr.released."""

import json
import os
import sys

import test_foundry as tf
import test_watchers as tw

sys.path.insert(0, tf.SCRIPTS)

SHA = "c0ffee1"
CMP = "api repos/o/r/compare/c0ffee1..."
CORE, WEB = "core-rel-20261127181624", "web-rel-20261127221751"
MAP = [["apps/web/**", "web-rel-*"], ["*", "core-rel-*"]]


class AppTags(tw.Streams):
    def setUp(self):
        super().setUp()
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="MERGED")

    def repos(self, release_paths):
        p = os.path.join(self.dir, "repos.json")
        repos = json.load(open(p)) if os.path.exists(p) else {}
        repos["r"] = {"path": os.path.join(self.dir, "no-clone"), "slug": "o/r"}
        if release_paths:
            repos["r"]["release_paths"] = release_paths
        with open(p, "w") as f:
            json.dump(repos, f)

    def tags(self, files):
        pr = {"mergeCommit": {"oid": SHA}}
        if files is not None:
            pr["files"] = [{"path": f} for f in files]
        self.gh({"o/r#5": pr, "api repos/o/r/tags?per_page=100": [{"name": CORE}, {"name": WEB}],
                 CMP + CORE: {"status": "ahead", "ahead_by": 3}, CMP + WEB: {"status": "ahead", "ahead_by": 20}})

    def released(self):
        return [r["tag"] for r in self.ops("pr.released")]

    def test_without_a_map_the_first_tag_of_any_app_counts(self):
        self.repos(None)
        self.tags(["apps/web/page.ts"])
        self.stream("github")
        self.assertEqual(self.released(), [CORE])

    def test_with_a_map_only_the_touched_apps_tags_count(self):
        self.repos(MAP)
        self.tags(["apps/web/page.ts", "apps/web/style.css"])
        self.stream("github")
        self.assertEqual(self.released(), [WEB])

    def test_files_outside_every_app_fall_to_the_catch_all_rule(self):
        self.repos(MAP)
        self.tags(["cmd/server/main.go"])
        self.stream("github")
        self.assertEqual(self.released(), [CORE])

    def test_unknown_files_name_no_tag(self):
        self.repos(MAP)
        self.tags(None)
        self.stream("github")
        self.assertEqual(self.released(), [])

    def test_the_rule(self):
        import release
        rs = {"r": {"slug": "o/r", "release_paths": MAP}}
        self.assertEqual(release.path_families("o/r", ["apps/web/a", "lib/x"], rs), {"web-rel-*", "core-rel-*"})
        self.assertIsNone(release.path_families("o/other", ["a"], rs))
        self.assertEqual(release.app_tags("o/r", 5, [CORE, WEB], files=["apps/web/a"], rs=rs), [WEB])
        self.assertEqual(release.app_tags("o/other", 5, [CORE, WEB], files=None, rs=rs), [CORE, WEB])


class Correct(AppTags):
    def test_correct_supersedes_the_wrong_tag_for_every_holder(self):
        self.repos(None)
        self.record("pr.released", unit="alpha", repo="o/r", number=5, tag="web-rel-20261130140003")
        self.env["FOUNDRY_ROLE"] = "foreman"
        _, out = self.foundry("release", "correct", "o/r#5", "--tag", CORE, "--by", "foreman",
                              "--reason", "touches only cmd/")
        self.assertEqual(out["units"], ["alpha"])
        [pr] = [p for p in self.snap()["units"]["alpha"]["prs"] if p["number"] == 5]
        self.assertEqual(pr["released"], CORE)
        last = self.ops("pr.released")[-1]
        self.assertEqual((last["by"], last["reason"], last["corrected"]), ("foreman", "touches only cmd/", True))

    def test_refusals(self):
        self.repos(None)
        self.env["FOUNDRY_ROLE"] = "foreman"
        self.foundry("release", "correct", "o/r 5", "--tag", CORE, "--by", "foreman", "--reason", "x", ok=(2,))
        self.foundry("release", "correct", "o/r#77", "--tag", CORE, "--by", "foreman", "--reason", "x", ok=(2,))
        self.env["FOUNDRY_ROLE"] = "line-lead"
        self.foundry("release", "correct", "o/r#5", "--tag", CORE, "--by", "foreman", "--reason", "x", ok=(2,))
        self.assertEqual(self.ops("pr.released"), [])

    def test_release_paths_cli(self):
        self.repos(None)
        self.env["FOUNDRY_ROLE"] = "foreman"
        _, out = self.foundry("repo", "release-paths", "r", "--map", "apps/web/**=web-rel-*", "--map", "*=core-rel-*")
        self.assertEqual(out["r"]["release_paths"], MAP)
        self.foundry("repo", "release-paths", "r", "--map", "no-equals", ok=(1, 2))
        self.foundry("repo", "release-paths", "nope", "--map", "a=b", ok=(1, 2))
        _, out = self.foundry("repo", "release-paths", "r", "--clear")
        self.assertNotIn("release_paths", out["r"])
        self.env["FOUNDRY_ROLE"] = "line-lead"
        self.foundry("repo", "release-paths", "r", "--map", "a=b", ok=(1, 2))


for _cls, _keep in ((AppTags, ("test_without", "test_with_a_map", "test_files_outside", "test_unknown", "test_the_rule")),
                    (Correct, ("test_correct", "test_refusals", "test_release_paths"))):
    for _name in dir(_cls):
        if _name.startswith("test_") and not _name.startswith(_keep):
            setattr(_cls, _name, None)
