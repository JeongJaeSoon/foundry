"""0.1.165: `unit new` counts a PR its title only mentions as a duplicate only when that PR is in --repo's repo;
`review assign` ignores bot reviews in latestReviews when it looks for an existing reviewer."""

import json
import os
import unittest

import test_foundry as tf
import test_lifecycle_0118 as t18

PARENT_PR = "example-org/app#17"


class TitlePrOfAnotherRepo(tf.Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump({"app": {"slug": "example-org/app"}, "web": {"slug": "example-org/web"}}, f)
        self.foundry("unit", "new", "--id", "parent", "--title", "Parent", "--repo", "app", "--pr", PARENT_PR)

    def new(self, *args, ok=(0,)):
        return self.foundry("unit", "new", "--id", "child", "--title", f"Follow-up of {PARENT_PR}", *args, ok=ok)

    def test_a_title_naming_another_repos_pr_is_not_a_duplicate(self):
        code, out = self.new("--repo", "web", "--parent", "parent")
        self.assertEqual((code, out.get("parent")), (0, "parent"))
        self.assertIn("child", self.snap()["units"])

    def test_a_title_pr_of_another_repo_does_not_pick_the_parent(self):
        code, out = self.new("--repo", "example-org/web")
        self.assertEqual(code, 0)
        self.assertNotIn("parent", out)

    def test_a_title_naming_the_same_repos_pr_is_still_a_duplicate(self):
        for repo in ("app", "example-org/app"):
            code, out = self.new("--repo", repo, ok=(1,))
            self.assertEqual(out["units"], ["parent"], repo)

    def test_a_registry_name_unlike_the_slug_is_matched_through_the_registry(self):
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump({"site": {"slug": "example-org/app"}, "web": {"slug": "example-org/web"}}, f)
        _, out = self.new("--repo", "site", ok=(1,))
        self.assertEqual(out["units"], ["parent"])

    def test_a_title_pr_without_repo_is_still_a_duplicate(self):
        _, out = self.new(ok=(1,))
        self.assertEqual(out["units"], ["parent"])

    def test_an_explicit_pr_held_elsewhere_is_still_a_duplicate(self):
        _, out = self.foundry("unit", "new", "--id", "child", "--title", "Child", "--repo", "web",
                              "--pr", PARENT_PR, ok=(1,))
        self.assertEqual(out["units"], ["parent"])


class AssignSkipsBotReviews(t18.ReviewPolicy):
    def add_rest_reviews(self, *logins):
        path = os.path.join(self.dir, "gh.json")
        with open(path) as f:
            data = json.load(f)
        data["api repos/example-org/gateway/pulls/713/reviews?per_page=100"] = [
            {"user": {"login": x, "type": "Bot" if x.endswith("[bot]") else "User"}} for x in logins]
        with open(path, "w") as f:
            json.dump(data, f)

    def test_a_bot_review_is_not_the_existing_reviewer(self):
        bots = [{"author": {"login": "example-review-bot", "__typename": "Bot"}, "state": "COMMENTED"},
                {"author": {"login": "example-app[bot]"}, "state": "COMMENTED"}]
        self.github({"alice-gh": 4, "bob-gh": 1, "carol-gh": 0, "dave-gh": 2},
                    writers=("alice-gh", "bob-gh", "dave-gh"), latestReviews=bots)
        _, out = self.foundry("review", "assign", "example-org/gateway#713", "--unit", "docs")
        self.assertNotIn("existing", out)
        self.assertEqual((out["reviewer"], out["assignee"]), ("bob-gh", "bob-gh"))

    def test_a_login_only_bot_review_is_not_the_existing_reviewer(self):
        # What `gh pr view --json latestReviews` really gives for a code-review app: the login, no type.
        self.github({"alice-gh": 4, "bob-gh": 1, "carol-gh": 0, "dave-gh": 2},
                    writers=("alice-gh", "bob-gh", "dave-gh"),
                    latestReviews=[{"author": {"login": "example-review"}, "state": "APPROVED"}])
        self.add_rest_reviews("example-review[bot]")
        _, out = self.foundry("review", "assign", "example-org/gateway#713", "--unit", "docs")
        self.assertNotIn("existing", out)
        self.assertEqual((out["reviewer"], out["assignee"]), ("bob-gh", "bob-gh"))

    def test_a_human_review_next_to_a_bot_review_is_kept(self):
        reviews = [{"author": {"login": "example-review"}, "state": "COMMENTED"},
                   {"author": {"login": "dave-gh"}, "state": "APPROVED"}]
        self.github({x: 0 for x in t18.POOL}, latestReviews=reviews)
        self.add_rest_reviews("example-review[bot]", "dave-gh")
        _, out = self.foundry("review", "assign", "example-org/gateway#713", "--unit", "docs")
        self.assertEqual((out["existing"], out["assignee_added"]), ("dave-gh", "dave-gh"))


def load_tests(loader, tests, pattern):  # AssignSkipsBotReviews: only its own tests, not the ReviewPolicy ones
    suite = loader.loadTestsFromTestCase(TitlePrOfAnotherRepo)
    suite.addTests(loader.loadTestsFromNames(["test_a_bot_review_is_not_the_existing_reviewer",
                                              "test_a_login_only_bot_review_is_not_the_existing_reviewer",
                                              "test_a_human_review_next_to_a_bot_review_is_kept"],
                                             AssignSkipsBotReviews))
    return suite


if __name__ == "__main__":
    unittest.main()
