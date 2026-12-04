"""0.1.163: auto-approve after a re-review (prefs review.auto_rereview_approve, default true; owner decision
2026-12-04).

After a re-review wake (`review.rereview`, written with the `rrv-` note), a card answered before it no longer covers an
approve. A card opened after the wake governs as before; with none, the lead approves with no owner answer only when
the pref is on, it recorded the head it re-reviewed (`foundry review reviewed <unit> <ref> --head <sha>`) and that head
is the PR's head, every review thread the owner started is resolved, and the PR is open and not a draft. The approve is
journaled as `review.submitted` with `auto` and `head`, and the board labels it."""

import os
import shlex
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01158 as t58
import test_lifecycle_01162 as t62

sys.path.insert(0, tf.SCRIPTS)
import board  # noqa: E402
import gitpolicy  # noqa: E402
import i18n  # noqa: E402

REF = t58.REF
ME = "owner-login"
HEAD_B, HEAD_C = "b" * 40, "c" * 40
APPROVE = t58.APPROVE[0] + " --body LGTM"
GQL_KEY = f"api graphql {REF}"


def thread(starter, resolved):
    return {"isResolved": resolved, "comments": {"nodes": [{"author": {"login": starter}}]}}


def read(head=HEAD_B, state="OPEN", draft=False, threads=(), more=False):
    """The gate's GraphQL answer for the PR."""
    return {"data": {"viewer": {"login": ME}, "repository": {"pullRequest": {
        "state": state, "isDraft": draft, "headRefOid": head,
        "reviewThreads": {"pageInfo": {"hasNextPage": more}, "nodes": list(threads)}}}}}


class AutoApprove(t58.ReviewIntake):
    def reopened(self, answer="comment", record=HEAD_B, **pr):
        """The owner answered `answer` on round 1, the lead submitted it, the author pushed HEAD_B (the stream's
        wake), and the lead recorded the head it re-reviewed (record=None: not yet)."""
        self.make_review_unit()
        self.card(answer=answer)
        self.run_allowed(t58.COMMENT[0] if answer == "comment" else APPROVE, stdout="")
        self.record("unit.status", id="alpha", status="done")
        self.record("review.rereview", unit="alpha", pr=REF, head=HEAD_B)
        self.record("unit.status", id="alpha", status="in_progress", note=f"reopened: {REF} changed")
        if record:
            self.foundry("review", "reviewed", "alpha", REF, "--head", record)
        self.gh({GQL_KEY: read(**pr)})

    def model(self):
        with mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir}):
            return board.model(self.snap())

    # ---- the pass case and its record ----

    def test_a_re_reviewed_head_with_no_open_owner_thread_approves_without_an_answer(self):
        self.reopened(threads=[thread(ME, True), thread("carol", False)])
        self.allowed(APPROVE)
        self.run_allowed(APPROVE, stdout="")
        subs = self.snap()["units"]["alpha"]["review_submits"]
        self.assertEqual((subs[-1]["event"], subs[-1].get("auto"), subs[-1].get("head")), ("APPROVE", True, HEAD_B))
        [rec] = [r for r in self.journal() if r.get("op") == "review.submitted" and r.get("event") == "APPROVE"]
        self.assertEqual((rec["auto"], rec["head"], rec["pr"]), (True, HEAD_B, REF))
        [row] = self.model()["review_requests"]
        label = i18n.t("board.rr_auto_approved", sha=HEAD_B[:7])
        self.assertEqual(board.review_request_cells(row)["submitted"], label)
        self.assertIn(label, board.text_of(self.model()))

    def test_the_api_approve_stays_refused(self):
        self.reopened()
        self.refused(t58.APPROVE[2], "never through the API")

    # ---- each condition refusing ----

    def test_a_pref_off_refuses_and_asks_on_the_next_card(self):
        self.foundry("prefs", "set", "review.auto_rereview_approve", "false")
        self.reopened()
        self.refused(APPROVE, "prefs review.auto_rereview_approve")
        self.refused(APPROVE, "--key alpha:review-submit:2")

    def test_b_without_a_re_review_wake_the_card_governs_as_before(self):
        self.make_review_unit()
        self.card(answer="comment")
        self.run_allowed(t58.COMMENT[0], stdout="")
        self.foundry("review", "reviewed", "alpha", REF, "--head", HEAD_B, ok=(2,))
        self.record("review.reviewed", unit="alpha", pr=REF, head=HEAD_B)
        self.gh({GQL_KEY: read()})
        for cmd in t58.APPROVE[:2]:
            self.refused(cmd, "the owner chose comment")

    def test_c_no_recorded_head_refuses(self):
        self.reopened(record=None)
        self.refused(APPROVE, "recorded no re-reviewed head")
        self.refused(APPROVE, f"foundry review reviewed alpha {REF} --head")

    def test_c_a_head_recorded_for_an_earlier_wake_refuses(self):
        self.reopened()
        self.record("review.rereview", unit="alpha", pr=REF, head=HEAD_B)  # a reply on the owner's thread, same head
        self.refused(APPROVE, "recorded no re-reviewed head")

    def test_c_a_moved_head_refuses(self):
        self.reopened(head=HEAD_C)
        self.refused(APPROVE, "head moved since your re-review")
        self.refused(APPROVE, f"Re-review {HEAD_C} and record it")

    def test_d_an_open_owner_thread_refuses(self):
        self.reopened(threads=[thread(ME, False), thread(ME, True)])
        self.refused(APPROVE, "1 review thread(s) the owner started")
        self.refused(APPROVE, "follow-up COMMENT")

    def test_d_an_unreadable_pr_refuses(self):
        self.reopened()
        self.gh({})
        self.refused(APPROVE, "could not read it from GitHub")
        self.gh({GQL_KEY: read(more=True)})
        self.refused(APPROVE, "more than 100 review threads")

    def test_e_a_closed_or_draft_pr_refuses(self):
        self.reopened(state="MERGED")
        self.refused(APPROVE, "is MERGED, not open")
        self.gh({GQL_KEY: read(draft=True)})
        self.refused(APPROVE, "is a draft")

    # ---- the hole, and the card path after a reopen ----

    def test_a_pre_reopen_approve_answer_no_longer_covers_an_approve(self):
        self.reopened(answer="approve", record=None)
        for cmd in t58.APPROVE[:2]:
            self.refused(cmd, "no longer covers an approve")

    def test_an_approve_answer_on_a_card_opened_after_the_reopen_passes(self):
        self.reopened(answer="approve", record=None)
        self.gh({})  # the card path reads nothing
        self.card(key="alpha:review-submit:2")
        self.refused(APPROVE, "has not answered")
        self.card(key="alpha:review-submit:3", answer="approve")
        self.allowed(APPROVE)
        self.run_allowed(APPROVE, stdout="")
        sub = self.snap()["units"]["alpha"]["review_submits"][-1]
        self.assertEqual((sub["event"], sub.get("auto")), ("APPROVE", None))

    def test_a_follow_up_comment_still_passes_on_the_earlier_comment_answer(self):
        self.reopened(record=None)
        self.allowed(t58.COMMENT[0])

    def test_the_reviewed_verb_checks_its_input(self):
        self.reopened(record=None)
        self.foundry("review", "reviewed", "alpha", "example-org/webapp#13", "--head", HEAD_B, ok=(2,))
        self.foundry("review", "reviewed", "alpha", REF, "--head", "bbbbbbb", ok=(2,))
        self.foundry("review", "reviewed", "nope", REF, "--head", HEAD_B, ok=(2,))
        self.foundry("review", "reviewed", "alpha", REF.upper().replace("EXAMPLE", "example"), "--head",
                     HEAD_B.upper())
        self.assertEqual(self.snap()["units"]["alpha"]["rereviewed"][REF.lower()]["head"], HEAD_B)


class StreamWake(t62.Feedback):
    """The wake record comes from the github stream with the `rrv-` note."""

    def gate(self, cmd):
        snap = self.snap()
        with mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir, "FAKE_GH_DATA": self.env["FAKE_GH_DATA"],
                                          "FOUNDRY_GH": tf.FAKE_GH}):
            return gitpolicy.review_gate_reason(snap, snap["units"]["beta"], shlex.split(cmd), None)

    def test_the_stream_wake_opens_the_auto_approve_path(self):
        cmd = f"gh pr review 12 -R example-org/webapp --approve --body LGTM"
        self.assertIn("the owner chose comment", self.gate(cmd))
        self.cycle({t62.RV: t62.gql(author="someone")}, batch=False)
        self.cycle({t62.RV: t62.gql(head=HEAD_B, author="someone")}, batch=False)
        u = self.snap()["units"]["beta"]
        self.assertEqual([(w["pr"], w["head"], w["n"], w["round"]) for w in u["rereviews"]], [(t62.RV, HEAD_B, 1, 1)])
        [note] = self.notes("beta", "rrv-")
        for words in ("approve without asking", f"foundry review reviewed beta {t62.RV} --head <headRefOid>",
                      "--approve --body-file .foundry-beta/approve.md", "ending with a blank line and `",
                      "every thread the owner started is resolved"):
            self.assertIn(words, note["text"])
        self.assertIn("recorded no re-reviewed head", self.gate(cmd))
        self.foundry("review", "reviewed", "beta", t62.RV, "--head", HEAD_B)
        self.gh({f"api graphql {t62.RV}": read()})
        self.assertEqual(self.gate(cmd), gitpolicy.REVIEW_APPROVED)

    def test_a_pref_off_keeps_the_card_ask_in_the_brief_and_the_gate(self):
        self.foundry("prefs", "set", "review.auto_rereview_approve", "false")
        self.cycle({t62.RV: t62.gql(author="someone")}, batch=False)
        self.cycle({t62.RV: t62.gql(head=HEAD_B, author="someone")}, batch=False)
        [note] = self.notes("beta", "rrv-")
        self.assertIn("approve only after the owner answers `approve` on that card", note["text"])
        self.assertNotIn("approve without asking", note["text"])
        why = self.gate("gh pr review 12 -R example-org/webapp --approve --body LGTM")
        self.assertIn("--key beta:review-submit:2", why)


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for cls in (AutoApprove, StreamWake):
        names = [n for n in loader.getTestCaseNames(cls) if n in cls.__dict__]
        suite.addTests(cls(n) for n in names)
    return suite


if __name__ == "__main__":
    unittest.main()
