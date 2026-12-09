"""0.1.169: an `approve` answer on a review-intake unit's review-submit card also lets the drafted review's inline
comments through (one POST to pulls/<n>/comments each), beside `gh pr review --approve`. An approving review
through the API, an issue comment, a COMMENT review and another PR's comments stay refused."""

import test_lifecycle_01158 as t58

INLINE = "gh api -X POST repos/example-org/webapp/pulls/12/comments -f body=x -f path=a.py -F line=3"


class ApproveWithInlineComments(t58.ReviewIntake):
    def test_inline_comments_go_with_an_approve_answer(self):
        self.make_review_unit()
        self.refused(INLINE, "alpha:review-submit")
        self.card(answer="approve")
        self.allowed(INLINE)
        self.allowed("gh pr review 12 -R example-org/webapp --approve --body LGTM")
        why = self.reason(self.pre("gh pr review 12 -R example-org/webapp --comment -b x"))
        self.assertIn("pulls/12/comments", why)  # the refusal names the inline-comment path
        self.refused(f"{t58.REVIEWS} -f event=APPROVE", "never through the API")
        self.refused(f"{t58.REVIEWS} -f event=COMMENT -f body=x", "the owner chose approve")
        self.refused("gh pr comment 12 -R example-org/webapp -b x", "the owner chose approve")
        self.refused("gh api -X POST repos/example-org/webapp/issues/12/comments -f body=x", "the owner chose approve")
        self.refused(INLINE.replace("/12/", "/13/"), "reviews example-org/webapp#12 only")

    def test_inline_comments_wait_for_the_answer(self):
        self.make_review_unit()
        self.card()
        self.refused(INLINE, "has not answered")
        self.card(key="alpha:review-submit:2", answer="revise")
        self.refused(INLINE, "revise the draft")
