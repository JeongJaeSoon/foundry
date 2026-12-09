"""0.1.158: received review requests. A review-intake unit (intake kind "review": someone else's PR asking for the
owner's review) drafts a review and asks the owner on its `<unit>:review-submit` card; the git policy refuses every
review or comment on that PR until the owner's answer names the matching event. An `approve` answer lets the unit
approve its own PR with `gh pr review --approve` (owner-approved 2026-12-02), never through the API. Its lead's SessionStart carries those rules. The board lists such units as 받은 리뷰 의뢰, outside the
owner's own PR counts."""

import json
import os
import sys

import test_gitpolicy as tg
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import board  # noqa: E402
import i18n  # noqa: E402

REF = "example-org/webapp#12"
REVIEWS = "gh api -X POST repos/example-org/webapp/pulls/12/reviews"
COMMENT = ["gh pr review 12 -R example-org/webapp --comment -b nits",
           "gh pr review 12 -R example-org/webapp -c -b nits",
           f"{REVIEWS} -f event=COMMENT -f body=nits",
           "gh api -X POST repos/example-org/webapp/pulls/12/comments -f body=x -f path=a.py -F line=3",
           "gh pr comment 12 -R example-org/webapp -b nits"]
CHANGES = ["gh pr review 12 -R example-org/webapp --request-changes -b fix",
           "gh pr review 12 -R example-org/webapp -r -b fix",
           f"{REVIEWS} -F event=REQUEST_CHANGES -f body=fix"]
APPROVE = ["gh pr review 12 -R example-org/webapp --approve", "gh pr review 12 -R example-org/webapp -a",
           f"{REVIEWS} -f event=APPROVE"]


class ReviewIntake(tg.GitPolicy):
    def setUp(self):
        super().setUp()
        self.n = 0

    def make_review_unit(self, ref=REF):
        self.record("unit.new", id="alpha", pr=[ref])
        self.record("intake.item", key=f"github:{ref}", source="github", ref=ref, title="Fix the parser",
                    kind="review", tier="B", unit="alpha", author="someone", scanned=True)
        self.record("unit.mode", id="alpha", mode="plan", intake={"tier": "B", "kind": "review", "source": "github"})

    def card(self, key="alpha:review-submit", answer=None, by="owner", **extra):
        self.n += 1
        cid = f"d-r{self.n}"
        self.record("decide.open", id=cid, unit="alpha", key=key, question="리뷰를 어떻게 제출할까요?",
                    options=[{"key": k, "label": k} for k in ("comment", "request_changes", "approve", "revise")])
        if answer:
            self.record("decide.answer", id=cid, key=answer, by=by, **extra)
        return cid

    def allowed(self, cmd):
        out = self.pre(cmd)
        self.assertFalse(self.denied(out), (cmd, out))

    def refused(self, cmd, words):
        why = self.reason(self.pre(cmd))
        self.assertIn("[review]", why, cmd)
        self.assertIn(words, why, cmd)

    def test_every_submit_form_is_refused_before_the_answer(self):
        self.make_review_unit()
        for cmd in COMMENT + CHANGES:
            self.refused(cmd, "alpha:review-submit")
        self.card()
        for cmd in COMMENT + CHANGES:
            self.refused(cmd, "has not answered")

    def test_a_comment_answer_lets_only_comments_through(self):
        self.make_review_unit()
        self.card(answer="comment")
        for cmd in COMMENT:
            self.allowed(cmd)
        for cmd in CHANGES:
            self.refused(cmd, "the owner chose comment")
        self.refused("gh pr review 12 -R example-org/webapp -cb nits", "the owner chose comment")
        self.refused("gh pr review 13 -R example-org/webapp --comment -b nits", f"reviews {REF} only")

    def test_a_request_changes_answer_lets_only_that_event_through(self):
        self.make_review_unit()
        self.card(answer="request_changes")
        for cmd in CHANGES:
            self.allowed(cmd)
        for cmd in COMMENT:
            self.refused(cmd, "the owner chose request_changes")

    def test_approve_passes_only_after_an_approve_answer_on_the_units_pr(self):
        self.make_review_unit()
        for cmd in APPROVE[:2]:
            self.refused(cmd, "alpha:review-submit")
        self.refused(APPROVE[2], "never through the API")
        self.card(answer="comment")
        for cmd in APPROVE[:2]:
            self.refused(cmd, "the owner chose comment")
        self.card(key="alpha:review-submit:2", answer="approve")
        for cmd in APPROVE[:2]:
            self.allowed(cmd)
        self.refused(APPROVE[2], "never through the API")
        self.refused("gh pr review 13 -R example-org/webapp --approve", f"reviews {REF} only")
        for cmd in COMMENT[:3] + COMMENT[4:] + CHANGES:  # COMMENT[3], an inline comment, goes with it (0.1.169)
            self.refused(cmd, "the owner chose approve")
        self.run_allowed(APPROVE[0] + " --body LGTM", stdout="")
        subs = self.snap()["units"]["alpha"]["review_submits"]
        self.assertEqual([(x["pr"], x["event"]) for x in subs], [(REF, "APPROVE")])

    def test_an_approve_answer_passes_before_the_prod_approve_gate(self):
        self.make_review_unit("o/infra#5")  # owner-merge repo: approve_reason alone refuses it without an owner order
        self.refused("gh pr review 5 -R o/infra --approve", "alpha:review-submit")
        self.card(answer="approve")
        self.allowed("gh pr review 5 -R o/infra --approve --body LGTM")

    def test_revise_and_answers_nobody_chose_unlock_nothing(self):
        self.make_review_unit()
        self.card(answer="revise", note="be shorter")
        self.refused(COMMENT[0], "--key alpha:review-submit:2")
        self.card(key="alpha:review-submit:2", answer="comment", by="foundry")
        self.refused(COMMENT[0], "--key alpha:review-submit:3")
        self.card(key="alpha:review-submit:3", answer="comment", by="foreman")  # a relay without the owner's words
        self.refused(COMMENT[0], "--key alpha:review-submit:4")
        self.card(key="alpha:review-submit:4", answer="comment", by="foreman", quote="코멘트로 올려")
        self.allowed(COMMENT[0])

    def test_a_unit_that_is_not_a_review_intake_unit_is_unaffected(self):
        for cmd in COMMENT + CHANGES:
            self.allowed(cmd)
        self.assertNotIn("[review]", json.dumps(self.pre(APPROVE[0]) or {}))
        self.make_review_unit()
        self.refused(COMMENT[0], "alpha:review-submit")

    def test_a_submit_the_gate_lets_through_is_journaled(self):
        self.make_review_unit()
        self.card(answer="comment")
        self.run_allowed(COMMENT[0], stdout="")
        subs = self.snap()["units"]["alpha"]["review_submits"]
        self.assertEqual([(x["pr"], x["event"]) for x in subs], [(REF, "COMMENT")])

    def model(self):
        old = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        try:
            return board.model(self.snap())
        finally:
            if old is None:
                os.environ.pop("FOUNDRY_STATE_DIR")
            else:
                os.environ["FOUNDRY_STATE_DIR"] = old

    def test_the_board_lists_received_requests_outside_the_owners_pr_counts(self):
        self.make_review_unit()
        self.record("pr.state", unit="alpha", repo="example-org/webapp", number=12, state="OPEN", title="Fix the parser",
                    reviewers=["owner-login"], url="https://github.com/example-org/webapp/pull/12")
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({"owner_github_login": "owner-login"}, f)
        self.card(answer="comment")
        self.run_allowed(COMMENT[0], stdout="")
        self.record("pr.state", unit="alpha", repo="example-org/webapp", number=12, state="OPEN", reviewers=[])
        m = self.model()
        [r] = m["review_requests"]
        self.assertEqual((r["unit"], r["ref"], r["author"], r["draft"], r["submitted"], r["rerequested"]),
                         ("alpha", REF, "someone", "answered", "COMMENT", False))
        self.assertEqual(r["url"], "https://github.com/example-org/webapp/pull/12")
        self.assertEqual(m["pr_summary"]["total"], 0)
        self.assertNotIn(REF, [x["ref"] for x in m["pr_tab"]])
        self.record("pr.state", unit="alpha", repo="example-org/webapp", number=12, state="OPEN",
                    reviewers=["owner-login"])
        m = self.model()
        self.assertTrue(m["review_requests"][0]["rerequested"])
        self.assertIn(i18n.t("board.h_review_requests", n=1), board.text_of(m))
        self.assertIn(i18n.t("board.review_requests"), board.html_of(m))
        self.record("unit.status", id="alpha", status="cancelled")
        self.assertEqual(self.model()["review_requests"], [])

    def test_the_review_brief_reaches_a_review_units_session_start(self):
        ctx = lambda out: out["hookSpecificOutput"]["additionalContext"]  # noqa: E731
        self.assertNotIn("code-flow:review-pr", ctx(self.start_lead("alpha", sid="SL2")))
        self.make_review_unit()
        text = ctx(self.start_lead("alpha", sid="SL3"))
        for words in (REF, "code-flow:review-pr", ".foundry-alpha/review.md", "--key alpha:review-submit",
                      "request_changes", "revise", "--approve --body"):
            self.assertIn(words, text)
