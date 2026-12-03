"""0.1.160: review reminders skip a PR whose ball is on the author (reviewDecision CHANGES_REQUESTED) and a PR a human
already approved at its current head (the remaining requests are optional)."""

import os
import unittest

import test_foundry as tf
import test_report_0150 as tr

APPROVED_AT_HEAD = tr.pr(requests=["alice"], asked="2026-11-16T10:00:00+09:00", reviews=[
    {"author": {"__typename": "User", "login": "bob"}, "state": "APPROVED", "submittedAt": "2026-11-16T11:00:00+09:00"}])
CHANGES = tr.pr(requests=["alice"], asked="2026-11-16T10:00:00+09:00")
CHANGES["data"]["repository"]["pullRequest"]["reviewDecision"] = "CHANGES_REQUESTED"


HEAD = "abc1234def5678"  # the head oid tr.pr() reports
# Approved at the head, but the head commit's date is later than the approval (a rebase or an amend keeps the date).
APPROVED_BEFORE_COMMIT_DATE = tr.pr(requests=["carol"], asked="2026-11-16T10:00:00+09:00", pushed="2026-11-16T12:00:00+09:00",
                                    reviews=[{"author": {"__typename": "User", "login": "bob"}, "state": "APPROVED",
                                              "submittedAt": "2026-11-16T11:59:00+09:00", "commit": {"oid": HEAD}}])


class ReviewedEnough(tr.Base):
    def test_an_approval_of_the_head_commit_counts_whatever_its_date(self):
        self.gh({**tr.GH, "search prs --author @me --state open": [tr.row("example-org/app", 12)],
                 "api graphql example-org/app#12": APPROVED_BEFORE_COMMIT_DATE})
        _, out = self.foundry("report", "review-gaps", "--json")
        self.assertEqual({g["ref"] for xs in out["reviewers"].values() for g in xs}, set())

    def test_approved_at_head_and_changes_requested_get_no_reminder(self):
        self.gh({**tr.GH, "search prs --author @me --state open": [tr.row("example-org/app", 7),
                                                                    tr.row("example-org/app", 10),
                                                                    tr.row("example-org/app", 11)],
                 "api graphql example-org/app#10": APPROVED_AT_HEAD, "api graphql example-org/app#11": CHANGES})
        _, out = self.foundry("report", "review-gaps", "--json")
        refs = {(who, g["ref"]) for who, xs in out["reviewers"].items() for g in xs}
        self.assertIn(("alice", "example-org/app#7"), refs)  # still a real gap
        self.assertFalse({r for _, r in refs} & {"example-org/app#10", "example-org/app#11"})


class SlashRepo(unittest.TestCase):
    def test_repo_is_a_slash_verb(self):  # `/foundry repo release-tag <repo> none` printed the usage instead
        with open(os.path.join(tf.ROOT, "hooks", "slash.ts")) as f:
            self.assertIn("'repo'", f.read().split("SLASH_VERBS", 1)[1].split("\n", 1)[0])
