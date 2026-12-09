"""A review-intake unit's PR is matched as `owner/repo#n` whatever form its ref took: a GitHub PR URL, or the Slack
thread of a request whose PR is in keys.pr (or linked in the request text, which intake resolves)."""

import sys

import test_gitpolicy as tg
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import gitpolicy  # noqa: E402

REF = "example-org/webapp#12"
SLACK = "https://example.slack.com/archives/C123/p1700000000000100"
CMD = "gh pr comment 12 -R example-org/webapp -b nits"
OTHER = "gh pr comment 13 -R example-org/webapp -b nits"


class ReviewRefNormalize(tg.GitPolicy):
    def make_unit(self, ref, pr=()):
        self.record("unit.new", id="alpha", pr=list(pr))
        self.record("intake.item", key=f"x:{ref}", source="github", ref=ref, title="Fix", kind="review", tier="B",
                    unit="alpha")
        self.record("unit.mode", id="alpha", mode="plan", intake={"tier": "B", "kind": "review", "source": "github"})

    def gate(self, cmd):  # past the "no card yet" refusal only when the PR matched
        return self.reason(self.pre(cmd))

    def test_normalize(self):
        for ref in (f"https://github.com/example-org/webapp/pull/12", "https://github.com/example-org/webapp/pull/12/files",
                    "https://github.com/example-org/webapp/pull/12#discussion_r1",
                    "https://github.com/example-org/webapp/pull/12?x=1", "Example-Org/WebApp#12"):
            self.assertEqual(gitpolicy.norm_review_ref(ref).lower(), REF, ref)
        self.assertEqual(gitpolicy.norm_review_ref(SLACK), SLACK)

    def test_a_url_ref_matches_the_same_pr_only(self):
        self.make_unit("https://github.com/example-org/webapp/pull/12/files?x=1")  # no pr key: the URL alone
        self.assertIn("alpha:review-submit", self.gate(CMD))
        self.assertIn(f"reviews {REF} only", self.gate(OTHER))

    def test_a_slack_target_accepts_the_prs_in_keys(self):
        self.make_unit(SLACK)
        self.assertIn("posts nothing on example-org/webapp#12", self.gate(CMD))
        self.record("unit.keys", id="alpha", pr=[REF])
        self.assertIn("alpha:review-submit", self.gate(CMD))
        self.assertIn("posts nothing on example-org/webapp#13", self.gate(OTHER))

    def test_slack_intake_resolves_the_linked_pr(self):
        text = "please review https://github.com/example-org/webapp/pull/12"
        self.foundry("intake", "add", "--source", "slack", "--ref", SLACK, "--title", text, "--kind", "review")
        snap = self.snap()
        item = next(iter(snap["intake"]["items"].values()))
        self.assertEqual(item["ref"], SLACK)  # the thread stays the item's ref: replies go there
        self.assertEqual(snap["units"][item["unit"]]["keys"]["pr"], [REF])
