"""0.1.162: review feedback wakes leads without an owner order.

prefs review.auto_address_own_prs (default true): a CHANGES_REQUESTED or COMMENTED review, or a new comment on an
unresolved thread (a bot's too), on an open unit's own PR wakes its lead with the address brief (`adr-` inbox note).
prefs review.auto_rereview (default true): a new head, or a new reply on a thread the owner started, on a PR a
review-intake unit already reviewed reopens that unit (done -> in_progress) and wakes its lead to re-review (`rrv-`),
instead of leaving the PR to an adopt/drop card. A first look fires nothing; the approve gate is unchanged."""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01158 as t58

sys.path.insert(0, tf.SCRIPTS)
import launcher  # noqa: E402
import watch  # noqa: E402

OWN = "example-org/app#7"
RV = "example-org/webapp#12"
ME = "owner-login"
HEAD_A, HEAD_B = "a" * 40, "b" * 40
THREAD_COMMANDS = ("reviewThreads(first: 100) { nodes { id isResolved comments(first: 1)", "addPullRequestReviewThreadReply",
                   "resolveReviewThread(input: {threadId:", "gh api graphql -f query='")
RESOLVE = ("gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: \"PRRT_x1\"}) "
           "{ thread { isResolved } } }'")
REPLY = ("gh api graphql -f query='mutation($body: String!) { addPullRequestReviewThreadReply(input: "
         "{pullRequestReviewThreadId: \"PRRT_x1\", body: $body}) { comment { url } } }' -F body=@.foundry-alpha/reply.md")
LIST = ("gh api graphql -f query='{ repository(owner: \"example-org\", name: \"webapp\") { pullRequest(number: 12) "
        "{ reviewThreads(first: 100) { nodes { id isResolved comments(first: 1) { nodes { author { login } body } } } } } } }'")
QUERY_PR_RE = re.compile(r'p(\d+): repository\(owner: "([^"]+)", name: "([^"]+)"\) \{ pullRequest\(number: (\d+)\)')


def thread(tid, last, by, starter=None, resolved=False):
    return {"id": tid, "isResolved": resolved, "comments": {"nodes": [
        {"databaseId": last, "author": {"login": by},
         "replyTo": {"author": {"login": starter}} if starter else None}]}}


def gql(head=HEAD_A, decision="REVIEW_REQUIRED", reviews=(), author=ME, threads=()):
    """A GraphQL pullRequest node as the batched reader gets it."""
    return {"state": "OPEN", "reviewDecision": decision, "headRefOid": head, "headRefName": "b", "title": "T",
            "createdAt": "2026-11-17T00:00:00Z", "isDraft": False, "mergeStateStatus": "BLOCKED",
            "author": {"login": author}, "reviewRequests": {"nodes": []},
            "latestReviews": {"nodes": [{"author": {"login": who}, "state": st, "submittedAt": at}
                                        for who, st, at in reviews]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {"pageInfo": {"hasNextPage": False},
                                                                                 "nodes": []}}}}]},
            "reviewThreads": {"nodes": list(threads)}}


def slow(node):
    """The same PR in the `gh pr view --json` shape (the fallback: no viewer, no threads)."""
    return {"state": node["state"], "reviewDecision": node["reviewDecision"], "headRefOid": node["headRefOid"],
            "headRefName": "b", "title": "T", "createdAt": node["createdAt"], "isDraft": False,
            "mergeStateStatus": "BLOCKED", "author": node["author"], "reviewRequests": [],
            "latestReviews": node["latestReviews"]["nodes"], "statusCheckRollup": []}


class Feedback(tf.Base):
    def setUp(self):
        super().setUp()
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({"owner_github_login": ME}, f)
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))
        self.addCleanup(watch.RATE.update, {"until": None, "said": None})
        watch.RATE.update({"until": None, "said": None})
        self.queries = []
        # The own PR's unit, its lead parked on the review wait.
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.foundry("unit", "keys", "alpha", "--pr", OWN)
        self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="bgA", cwd="/wt/alpha")
        self.record("session.bind", name="lead-alpha", session_id="sid-alpha")
        self.record("session.state", name="lead-alpha", state="stopped", note="parked: waits pr-review " + OWN)
        # A review-intake unit that reviewed someone else's PR on the owner's `comment` answer and closed.
        self.record("unit.new", id="beta", pr=[RV], title="Fix the parser")
        self.record("intake.item", key=f"github:{RV}", source="github", ref=RV, title="Fix the parser", kind="review",
                    tier="B", unit="beta", author="someone", scanned=True)
        self.record("unit.mode", id="beta", mode="full", intake={"tier": "B", "kind": "review", "source": "github"})
        self.record("decide.open", id="d-r1", unit="beta", key="beta:review-submit", question="리뷰를 어떻게 제출할까요?",
                    options=[{"key": k, "label": k} for k in ("comment", "request_changes", "approve", "revise")])
        self.record("decide.answer", id="d-r1", key="comment", by="owner")
        self.record("review.submitted", unit="beta", pr=RV, event="COMMENT")
        self.record("session.launch", name="lead-beta", unit="beta", role="line-lead", bg_id="bgB", cwd="/wt/beta")
        self.record("session.bind", name="lead-beta", session_id="sid-beta")
        self.record("session.state", name="lead-beta", state="done")
        self.record("unit.status", id="beta", status="done")

    def cycle(self, prs, batch=True):
        """One github stream cycle in process; prs {ref: GraphQL node}. batch=False: the batched read fails and each
        PR is read the slow way (`gh pr view`)."""
        import prefs
        import review
        import watchers

        def run(args, **kw):
            if args[1:3] == ["api", "graphql"] and batch:
                q = args[-1]
                self.queries.append(q)
                data = {"rateLimit": {"remaining": 5000, "resetAt": "2099-01-01T00:00:00Z"}, "viewer": {"login": ME}}
                for k, owner, name, num in QUERY_PR_RE.findall(q):
                    data[f"p{k}"] = {"pullRequest": prs.get(f"{owner}/{name}#{num}")}
                return subprocess.CompletedProcess(args, 0, json.dumps({"data": data}), "")
            if args[1:3] == ["pr", "view"] and not batch:
                ref = f"{args[args.index('-R') + 1]}#{args[3]}"
                if ref in prs:
                    return subprocess.CompletedProcess(args, 0, json.dumps(slow(prs[ref])), "")
            return subprocess.CompletedProcess(args, 1, "", "offline")
        with mock.patch.object(review, "refresh_others", return_value={}), \
                mock.patch.object(review, "read_auto", return_value=[]), \
                mock.patch.object(watch.subprocess, "run", side_effect=run), \
                mock.patch.dict(os.environ, {"FOUNDRY_GH": "gh"}):
            with contextlib.redirect_stdout(io.StringIO()):
                return watchers.run_cycle("github", prefs.load())

    def notes(self, uid, prefix):
        return [i for i in self.snap()["units"][uid]["inbox"] if i["iid"].startswith(prefix)]

    def events(self, kind):
        return [e for e in self.snap()["events"] if e.get("kind") == kind]

    def resumable(self):
        return dict(launcher.unparkable(self.snap()))

    # ---- review.auto_address_own_prs ----

    def test_changes_requested_on_an_own_pr_wakes_its_lead_with_the_address_brief(self):
        self.foundry("prefs", "set", "review.languages", json.dumps({"example-org/*": "ja"}))
        self.cycle({OWN: gql()}, batch=False)
        self.assertEqual(self.notes("alpha", "adr-"), [])
        lines = self.cycle({OWN: gql(decision="CHANGES_REQUESTED",
                                     reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")])}, batch=False)
        [note] = self.notes("alpha", "adr-")
        for words in (OWN, "changes requested by bob", "no owner order is needed", "fix it", "answer it with evidence",
                      "push", "Reply on each thread in ja", "Resolve only the threads your push really fixed",
                      "Re-request review from bob", "--add-reviewer", "foundry wait add alpha --kind pr-review"):
            self.assertIn(words, note["text"])
        self.assertIn("ending with a blank line and `", note["text"])  # the comment footer
        for words in THREAD_COMMANDS:
            self.assertIn(words, note["text"])
        self.assertTrue(any("lead woken to address it" in x for x in lines), lines)
        self.assertEqual(len(self.events("pr-feedback")), 1)
        self.assertEqual(launcher.approval_wake(self.snap()["units"]["alpha"]), "review feedback on its PR")
        self.assertIn("alpha", self.resumable())
        # The same feedback seen again wakes nothing more.
        self.cycle({OWN: gql(decision="CHANGES_REQUESTED",
                             reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")])}, batch=False)
        self.assertEqual(len(self.notes("alpha", "adr-")), 1)

    def test_a_new_bot_thread_without_a_review_state_change_wakes_the_lead(self):
        bot = ("coderabbitai[bot]", "COMMENTED", "2026-11-18T01:00:00Z")
        self.cycle({OWN: gql(reviews=[bot], threads=[thread("T1", 101, "coderabbitai[bot]")])})
        self.assertEqual(self.notes("alpha", "adr-"), [])
        self.assertIn("reviewThreads", self.queries[-1])
        two = [thread("T1", 101, "coderabbitai[bot]"), thread("T2", 102, "coderabbitai[bot]")]
        self.cycle({OWN: gql(reviews=[bot], threads=two)})
        [note] = self.notes("alpha", "adr-")
        self.assertIn("1 new review comment(s) on unresolved threads", note["text"])
        # The lead's own replies (the owner's account) and resolutions never wake it.
        self.cycle({OWN: gql(reviews=[bot], threads=[thread("T1", 103, ME, "coderabbitai[bot]"),
                                                     thread("T2", 104, ME, "coderabbitai[bot]", resolved=True)])})
        self.assertEqual(len(self.notes("alpha", "adr-")), 1)
        # A reviewer's answer on the open thread does.
        self.cycle({OWN: gql(reviews=[bot], threads=[thread("T1", 105, "coderabbitai[bot]", ME),
                                                     thread("T2", 104, ME, "coderabbitai[bot]", resolved=True)])})
        self.assertEqual(len(self.notes("alpha", "adr-")), 2)

    def test_someone_elses_pr_on_an_open_unit_is_not_addressed(self):
        self.cycle({OWN: gql(author="teammate")})
        self.cycle({OWN: gql(author="teammate", decision="CHANGES_REQUESTED",
                             reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")])})
        self.assertEqual(self.notes("alpha", "adr-"), [])

    # ---- review.auto_rereview ----

    def test_an_author_push_reopens_the_done_review_unit_without_an_orphan_card(self):
        self.cycle({RV: gql(author="someone")}, batch=False)
        self.assertEqual(self.snap()["units"]["beta"]["status"], "done")
        lines = self.cycle({RV: gql(head=HEAD_B, author="someone")}, batch=False)
        s = self.snap()
        u = s["units"]["beta"]
        self.assertEqual(u["status"], "in_progress")
        self.assertIsNone(u.get("closed"))
        self.assertEqual([c for c in (s.get("cards") or {}).values() if str(c.get("key")).startswith("pr-orphan:")], [])
        self.assertTrue(any("unit reopened, lead woken to re-review" in x for x in lines), lines)
        [note] = self.notes("beta", "rrv-")
        for words in (RV, f"new head {HEAD_B[:7]}", "Re-review the new head", "Resolve the owner's threads the change "
                      "really fixed", "follow-up COMMENT review", "--key beta:review-submit:2",
                      "approve without asking", *THREAD_COMMANDS):  # 0.1.163: review.auto_rereview_approve
            self.assertIn(words, note["text"])
        self.assertEqual(len(self.events("pr-rereview")), 1)
        self.assertEqual(launcher.approval_wake(u), "PR changed after the owner's review")
        self.assertIn("beta", self.resumable())
        self.cycle({RV: gql(head=HEAD_B, author="someone")}, batch=False)
        self.assertEqual(len(self.notes("beta", "rrv-")), 1)

    def test_a_reply_on_the_owners_thread_reopens_it_but_other_threads_do_not(self):
        base = [thread("T1", 201, ME), thread("T2", 202, "carol")]
        self.cycle({RV: gql(author="someone", threads=base)})
        self.cycle({RV: gql(author="someone", threads=[thread("T1", 201, ME), thread("T2", 203, "someone", "carol")])})
        self.assertEqual(self.snap()["units"]["beta"]["status"], "done")
        self.cycle({RV: gql(author="someone", threads=[thread("T1", 204, "someone", ME),
                                                       thread("T2", 203, "someone", "carol")])})
        self.assertEqual(self.snap()["units"]["beta"]["status"], "in_progress")
        [note] = self.notes("beta", "rrv-")
        self.assertIn("1 new reply on the owner's threads", note["text"])

    def test_a_review_unit_with_no_submit_is_not_reopened(self):
        self.record("unit.new", id="gamma", pr=["example-org/webapp#13"])
        self.record("intake.item", key="github:example-org/webapp#13", source="github", ref="example-org/webapp#13",
                    kind="review", tier="B", unit="gamma")
        self.record("unit.mode", id="gamma", mode="plan", intake={"tier": "B", "kind": "review", "source": "github"})
        self.record("unit.status", id="gamma", status="done")
        self.cycle({"example-org/webapp#13": gql(author="someone")})
        self.cycle({"example-org/webapp#13": gql(head=HEAD_B, author="someone")})
        self.assertEqual(self.snap()["units"]["gamma"]["status"], "done")
        self.assertEqual(self.notes("gamma", "rrv-"), [])

    # ---- first look, prefs off ----

    def test_a_first_look_fires_nothing(self):
        self.cycle({OWN: gql(decision="CHANGES_REQUESTED", reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")],
                             threads=[thread("T1", 101, "bob")]),
                    RV: gql(head=HEAD_B, author="someone", threads=[thread("T9", 301, "someone", ME)])})
        self.assertEqual(self.notes("alpha", "adr-") + self.notes("beta", "rrv-"), [])
        self.assertEqual(self.snap()["units"]["beta"]["status"], "done")
        # A PR recorded before 0.1.162 (no feedback baseline) is a first look for the feedback too.
        self.record("pr.state", unit="alpha", repo="example-org/app", number=8, state="OPEN", head=HEAD_A)
        self.foundry("unit", "keys", "alpha", "--pr", "example-org/app#8")
        self.cycle({"example-org/app#8": gql(decision="CHANGES_REQUESTED",
                                             reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")])})
        self.assertEqual(self.notes("alpha", "adr-"), [])

    def test_prefs_off_keep_the_old_behavior(self):
        self.foundry("prefs", "set", "review.auto_address_own_prs", "false")
        self.foundry("prefs", "set", "review.auto_rereview", "false")
        self.cycle({OWN: gql(), RV: gql(author="someone")})
        self.assertNotIn("reviewThreads", self.queries[-1])  # nothing extra is read either
        self.cycle({OWN: gql(decision="CHANGES_REQUESTED", reviews=[("bob", "CHANGES_REQUESTED", "2026-11-18T01:00:00Z")]),
                    RV: gql(head=HEAD_B, author="someone")})
        s = self.snap()
        self.assertEqual(self.notes("alpha", "adr-") + self.notes("beta", "rrv-"), [])
        self.assertEqual(s["units"]["beta"]["status"], "done")
        self.assertEqual(self.events("pr-feedback") + self.events("pr-rereview"), [])

    def test_the_pr_state_fold_keeps_a_baseline_the_slow_read_could_not_see(self):
        self.cycle({OWN: gql(threads=[thread("T1", 101, "bob")])})
        self.cycle({OWN: gql(threads=[thread("T1", 101, "bob")])}, batch=False)
        pr = next(p for p in self.snap()["units"]["alpha"]["prs"] if p["number"] == 7)
        self.assertEqual(pr["threads"], ["T1:101:-u"])
        self.assertNotIn("author", pr)  # live rows carry author as an object; the record never shadows it
        self.cycle({OWN: gql(threads=[thread("T1", 101, "bob")])})
        self.assertEqual(self.notes("alpha", "adr-"), [])


class ApproveGate(t58.ReviewIntake):
    """A reopened review unit approves only on the owner's `approve` answer, as before."""

    def test_approve_after_a_reopen_still_needs_the_owners_answer(self):
        self.make_review_unit()
        self.card(answer="comment")
        self.run_allowed(t58.COMMENT[0], stdout="")
        self.record("unit.status", id="alpha", status="done")
        self.record("unit.status", id="alpha", status="in_progress", note=f"reopened: {t58.REF} changed")
        for cmd in t58.APPROVE[:2]:
            self.refused(cmd, "the owner chose comment")
        self.refused(t58.APPROVE[2], "never through the API")
        self.card(key="alpha:review-submit:2")
        for cmd in t58.APPROVE[:2]:
            self.refused(cmd, "has not answered")
        self.card(key="alpha:review-submit:3", answer="approve", by="foundry")
        self.refused(t58.APPROVE[0], "--key alpha:review-submit:4")
        self.card(key="alpha:review-submit:4", answer="approve")
        self.allowed(t58.APPROVE[0] + " --body LGTM")

    def test_a_graphql_query_file_stays_refused_and_says_how_to_inline_it(self):
        for review_unit in (False, True):
            if review_unit:
                self.make_review_unit()
            for cmd in ("gh api graphql -F query=@.foundry-alpha/resolve.graphql -f id=PRRT_x1",
                        "gh api graphql -f query=@q.graphql"):
                why = self.reason(self.pre(cmd))
                self.assertIn("cannot read a query from a file", why)
                self.assertIn("-f query='", why)
                self.assertNotIn("branch moves", why)
                for words in THREAD_COMMANDS:
                    self.assertIn(words, why)
            for cmd in (RESOLVE, REPLY, LIST):
                self.allowed(cmd)
        with open(os.path.join(tf.ROOT, "skills", "foundry-lead-loop", "SKILL.md")) as f:
            doc = f.read()
        for words in THREAD_COMMANDS:
            self.assertIn(words, doc)


    def test_an_earlier_approve_answer_no_longer_covers_an_approve_after_a_reopen(self):
        """0.1.163 closed the hole: after the re-review wake, the pre-reopen `approve` answer covers nothing."""
        self.make_review_unit()
        self.card(answer="approve")
        self.run_allowed(t58.APPROVE[0] + " --body LGTM", stdout="")
        self.record("unit.status", id="alpha", status="done")
        self.record("review.rereview", unit="alpha", pr=t58.REF, head="b" * 40)
        self.record("unit.status", id="alpha", status="in_progress", note=f"reopened: {t58.REF} changed")
        self.refused(t58.APPROVE[0] + " --body LGTM", "no longer covers an approve")
        self.refused(t58.APPROVE[2], "never through the API")

def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    suite.addTests(loader.loadTestsFromTestCase(Feedback))
    suite.addTest(ApproveGate("test_approve_after_a_reopen_still_needs_the_owners_answer"))
    suite.addTest(ApproveGate("test_a_graphql_query_file_stays_refused_and_says_how_to_inline_it"))
    suite.addTest(ApproveGate("test_an_earlier_approve_answer_no_longer_covers_an_approve_after_a_reopen"))
    return suite


if __name__ == "__main__":
    unittest.main()
