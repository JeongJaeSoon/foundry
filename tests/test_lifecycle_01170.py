"""0.1.170: what the owner allowed (prefs merge.approval_waived_repos, a head-pinned owner order) merges without an approving review."""

import json
import os

import test_gitpolicy

H1 = "a1" * 20
H2 = "b2" * 20
WEBAPP = "example-org/webapp#12"


class ApprovalWaiver(test_gitpolicy.GitPolicy):
    def waive(self, *globs):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"merge": {"approval_waived_repos": list(globs)}}, f)

    def merge(self, sha=H1, extra=""):
        return self.pre(f"gh pr merge 12 -R example-org/webapp --squash{extra} --match-head-commit {sha}")

    def unwaived(self, **pr):
        self.gh_pr(WEBAPP, **({"headRefOid": H1, "reviewDecision": "REVIEW_REQUIRED"} | pr))

    def order(self, *args, ok=(0,), role="foreman"):
        self.env["FOUNDRY_ROLE"] = role
        try:
            return self.foundry("unit", "order", "alpha", *args, "--quote", "merge it without review", ok=ok)
        finally:
            self.env.pop("FOUNDRY_ROLE")

    def test_waived_repo_merges_without_review_when_clean_and_no_checks(self):
        self.waive("example-org/*")
        self.unwaived()
        self.assertIsNone(self.merge())
        self.unwaived(statusCheckRollup=[{"conclusion": "SUCCESS", "status": "COMPLETED"}])
        self.assertIsNone(self.merge())

    def test_waived_repo_needs_green_ci(self):
        self.waive("webapp")
        self.unwaived(statusCheckRollup=[{"conclusion": "FAILURE", "status": "COMPLETED", "name": "t"}])
        self.assertIn("CI is", self.reason(self.merge()))
        self.unwaived(statusCheckRollup=[{"status": "IN_PROGRESS", "name": "t"}])
        self.assertIn("CI is", self.reason(self.merge()))

    def test_waived_repo_must_be_clean_even_with_auto(self):
        self.waive("webapp")
        self.unwaived(mergeStateStatus="BLOCKED")
        self.assertIn("not CLEAN", self.reason(self.merge()))
        self.assertIn("not CLEAN", self.reason(self.merge(extra=" --auto")))

    def test_waived_repo_still_pins_the_head(self):
        self.waive("webapp")
        self.unwaived()
        self.assertIn("not " + H2, self.reason(self.merge(H2)))

    def test_not_waived_still_needs_approval(self):
        self.unwaived()
        self.assertIn("not approved", self.reason(self.merge()))
        self.waive("other-repo")
        self.assertIn("not approved", self.reason(self.merge()))

    def test_head_pinned_order_waives_that_head_only(self):
        self.unwaived()
        out = self.order("--pr", WEBAPP, "--head", H1.upper())[1]
        self.assertEqual(out["head"], H1)
        self.assertIsNone(self.merge())
        self.unwaived(headRefOid=H2)
        self.assertIn("not approved", self.reason(self.merge(H2)))

    def test_order_without_head_waives_nothing(self):
        self.unwaived()
        self.order("--pr", WEBAPP)
        self.assertIn("not approved", self.reason(self.merge()))

    def test_head_needs_pr_and_a_full_sha(self):
        self.order("--head", H1, ok=(2,))
        self.order("--pr", WEBAPP, "--head", "abc", ok=(2,))
        self.order("--pr", WEBAPP, "--head", "z" * 40, ok=(2,))
        self.order("--pr", WEBAPP, "--head", H1, ok=(2,), role="line-lead")

    def test_waived_repo_still_hits_prod_paths(self):
        self.waive("infra-ops")
        repos = json.load(open(os.path.join(self.dir, "repos.json")))
        repos["infra-ops"] = {"path": os.path.join(self.dir, "co"), "slug": "o/infra-ops"}
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump(repos, f)
        self.gh_pr("o/infra-ops#8", headRefOid=H1, reviewDecision="REVIEW_REQUIRED",
                   files=[{"path": "apps/x/overlays/production/kustomization.yaml"}])
        self.assertIn("production paths", self.reason(self.pre(f"gh pr merge 8 -R o/infra-ops --match-head-commit {H1}")))

    def test_owner_repo_stays_the_owners_when_waived(self):
        self.waive("infra", "o/infra")
        self.gh_pr("o/infra#3", headRefOid=H1, reviewDecision="REVIEW_REQUIRED")
        self.assertIn("owner's", self.reason(self.pre(f"gh pr merge 3 -R o/infra --match-head-commit {H1}")))
