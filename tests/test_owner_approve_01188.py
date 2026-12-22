"""0.1.188: the owner's order naming a PR and its head is enough to approve it on an owner path, whoever wrote it. Every
condition refuses on its own, and an approve order never merges anything."""

import json
import os
import unittest

import test_foundry as tf
import test_gitpolicy as tg

REF = "example-org/infra-ops#12"
HEAD, NEXT = "a1b2c3d4" * 5, "b" * 40
WORDS = "infra-ops 12번 승인해줘"
APPROVE = f'gh pr review 12 -R example-org/infra-ops --approve --body "approved at {HEAD[:12]} (owner order)"'
MERGE = f"gh pr merge 12 -R example-org/infra-ops --squash --match-head-commit {HEAD}"
GREEN = [{"name": "test", "status": "COMPLETED", "conclusion": "SUCCESS"}]
GATE = [{"name": "validate-review", "status": "COMPLETED", "conclusion": "FAILURE"}]


class OwnerApprove(tg.GitPolicy):
    def setUp(self):
        super().setUp()
        p = os.path.join(self.dir, "repos.json")
        with open(p) as f:
            repos = json.load(f)
        repos["infra-ops"] = {"path": os.path.join(self.dir, "co"), "slug": "example-org/infra-ops"}
        with open(p, "w") as f:
            json.dump(repos, f)
        self.config("owner-login")
        self.pr()

    def config(self, login):
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({"owner_github_login": login} if login else {}, f)

    def pr(self, **kw):
        self.gh({REF: {"author": {"login": "someone"}, "state": "OPEN", "isDraft": False, "headRefOid": HEAD,
                       "reviewDecision": "REVIEW_REQUIRED", "latestReviews": [], "statusCheckRollup": GREEN,
                       "files": [{"path": "apps/x/prod/values.yaml"}], "changedFiles": 1, "mergeStateStatus": "CLEAN",
                       **kw}})

    def order(self, *args, pr=REF, head=HEAD, quote=WORDS, by="foreman", unit="alpha", ok=(0,)):
        self.env["FOUNDRY_ROLE"] = by
        try:
            return self.foundry("unit", "order", unit, *(["--pr", pr] if pr else []), *(["--head", head] if head else []),
                                *args, "--by", "foreman", "--quote", quote, ok=ok)
        finally:
            self.env.pop("FOUNDRY_ROLE")

    def why(self, cmd=APPROVE, **who):
        return self.reason(self.pre(cmd, **who))

    # ---- the pass case and its record ----

    def test_a_named_order_at_the_head_approves_a_human_pr_and_is_journaled(self):
        self.assertIn("[owner order]", self.why())
        self.order("--approve")
        self.run_allowed(APPROVE, stdout="")
        [rec] = [r for r in self.journal() if r.get("op") == "owner.approved"]
        self.assertEqual((rec["unit"], rec["pr"], rec["head"], rec["quote"]), ("alpha", REF, HEAD, WORDS))
        self.assertEqual(self.snap()["units"]["alpha"]["owner_approvals"][0]["quote"], WORDS)

    def test_the_foreman_finds_the_order_on_the_unit_that_holds_it(self):
        self.assertIn("[owner order]", self.why(**tf.ORCH))
        self.order("--approve")
        self.assertIsNone(self.pre(APPROVE, **tf.ORCH))

    def test_a_lead_does_not_use_another_units_order(self):
        self.foundry("unit", "new", "--id", "beta", "--title", "Beta", "--repo", "webapp")
        self.order("--approve", unit="beta")
        self.assertIn("[owner order]", self.why())

    # ---- each condition refusing ----

    def test_an_order_for_another_pr_or_without_approve_does_not_count(self):
        self.order("--approve", pr="example-org/infra-ops#13", quote="13번 승인해줘")
        self.assertIn("[owner order]", self.why())
        self.order(quote="12번 머지해줘")  # a merge order at the same head
        self.assertIn("[author]", self.why())

    def test_recording_needs_the_pr_the_full_head_and_the_foreman(self):
        for kw in ({"head": None}, {"pr": None}, {"head": HEAD[:12]}, {"by": "line-lead"}, {"quote": " "}):
            self.order("--approve", ok=(2,), **kw)
        self.assertEqual(self.snap()["units"]["alpha"]["owner_orders"], [])

    def test_older_words_are_not_recorded_again(self):
        self.order("--approve")
        self.order("--approve", head=NEXT, ok=(2,))
        self.order("--approve", pr="example-org/infra-ops#13", ok=(2,))
        self.order("--approve", head=NEXT, quote="새 커밋도 승인해줘")

    def test_one_message_may_order_the_merge_and_the_approval(self):
        self.order(head=None, quote="12번 승인하고 머지해줘")
        self.order("--approve", quote="12번 승인하고 머지해줘")
        self.assertIsNone(self.pre(APPROVE))

    def test_a_new_push_needs_a_new_order(self):
        self.order("--approve")
        self.pr(headRefOid=NEXT)
        self.assertIn("[head pin]", self.why())

    def test_a_closed_or_draft_pr_is_refused(self):
        self.order("--approve")
        for kw in ({"state": "MERGED"}, {"state": "CLOSED"}, {"isDraft": True}):
            self.pr(**kw)
            self.assertIn("not open for approval", self.why())

    def test_ci_must_be_green(self):
        self.order("--approve")
        for rollup, word in (([{"name": "test", "status": "COMPLETED", "conclusion": "FAILURE"}], "failure"),
                             ([{"name": "test", "status": "IN_PROGRESS"}], "pending"), ([], "none")):
            self.pr(statusCheckRollup=rollup)
            self.assertIn(f"CI is {word}", self.why())
        self.pr(statusCheckRollup=GREEN + GATE)  # red only because this approval is missing
        self.assertIsNone(self.pre(APPROVE))

    def test_a_standing_changes_request_is_refused(self):
        self.order("--approve")
        for kw in ({"reviewDecision": "CHANGES_REQUESTED"},
                   {"latestReviews": [{"author": {"login": "bob-gh"}, "state": "CHANGES_REQUESTED"}]}):
            self.pr(**kw)
            self.assertIn("changes request", self.why())

    def test_the_owners_own_pr_or_an_unknown_author_is_refused(self):
        self.order("--approve")
        self.pr(author={"login": "Owner-Login"})
        self.assertIn("the owner's own PR", self.why())
        self.pr(author=None)
        self.assertIn("could not tell", self.why())
        self.pr()
        self.config(None)
        self.assertIn("could not tell", self.why())

    def test_the_body_names_the_head_and_an_unreadable_pr_is_refused(self):
        self.order("--approve")
        self.assertIn("say which commit", self.why('gh pr review 12 -R example-org/infra-ops --approve --body "ok"'))
        self.gh({})
        self.assertIn("could not read", self.why())

    # ---- the merge rules stay as they were ----

    def test_an_approve_order_never_merges(self):
        before = {}
        for decision in ("APPROVED", "REVIEW_REQUIRED"):  # the prod-path order, and the approving review it waives
            self.pr(reviewDecision=decision)
            before[decision] = self.why(MERGE)
        self.assertIn("production paths", before["APPROVED"])
        self.assertIn("not approved", before["REVIEW_REQUIRED"])
        self.order("--approve")
        for decision, why in before.items():
            self.pr(reviewDecision=decision)
            self.assertEqual(self.why(MERGE), why)


for _n in [n for n in dir(tg.GitPolicy) if n.startswith("test_")]:
    setattr(OwnerApprove, _n, None)  # the base class's own tests run in test_gitpolicy


if __name__ == "__main__":
    unittest.main()
