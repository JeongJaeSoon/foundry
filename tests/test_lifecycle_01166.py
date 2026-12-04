"""0.1.166: a wake says what woke the lead; bot summaries and bot acks do not wake it.

An idle lead woken by an inbox note is stopped and resumed with the note's own reason ("review feedback on its PR
(idle lead)"), not a fixed "owner approval answered". On an own PR (prefs review.auto_address_own_prs), a bot's
COMMENTED review wakes the lead only with a new thread comment beside it, and a bot's reply right after the owner's
reply on a thread is not new feedback (the baseline still moves). A bot's CHANGES_REQUESTED, a bot's new thread and
any human review still wake. A PR whose only reviews are bots' still counts as having no reviewer."""

import sys
import unittest
from unittest import mock

import test_foundry as tf
import test_lifecycle_01162 as t62

sys.path.insert(0, tf.SCRIPTS)
import launcher  # noqa: E402

OWN, ME = t62.OWN, t62.ME
BOT = "example-bot"


def gql(reviews=(), threads=(), **kw):
    """t62.gql with typed review authors: reviews are (login, typename, state, submittedAt)."""
    node = t62.gql(threads=threads, **kw)
    node["latestReviews"] = {"nodes": [{"author": {"__typename": typ, "login": who}, "state": st, "submittedAt": at}
                                       for who, typ, st, at in reviews]}
    return node


def thread(tid, *comments, starter=None, resolved=False):
    """A review thread whose window holds comments (databaseId, login, typename), oldest first."""
    return {"id": tid, "isResolved": resolved, "comments": {"nodes": [
        {"databaseId": cid, "author": {"__typename": typ, "login": by},
         "replyTo": {"author": {"login": starter}} if starter and n else None}
        for n, (cid, by, typ) in enumerate(comments)]}}


SUMMARY = (BOT, "Bot", "COMMENTED", "2026-12-04T01:00:00Z")
OPENED = thread("T1", (101, BOT, "Bot"))


class WakeReasonsAndBots(t62.Feedback):
    def baseline(self, **kw):
        self.cycle({OWN: gql(threads=[OPENED], **kw)})
        self.assertEqual(self.notes("alpha", "adr-"), [])

    # ---- the wake reason ----

    def test_an_idle_lead_is_stopped_with_the_real_reason_then_resumed(self):
        self.baseline()
        self.cycle({OWN: gql(reviews=[("alice", "User", "COMMENTED", "2026-12-04T02:00:00Z")], threads=[OPENED])})
        self.record("session.state", name="lead-alpha", state="idle")
        self.assertEqual(launcher.unparkable(self.snap()), [("alpha", "review feedback on its PR (idle lead)")])
        import watchers
        with mock.patch.object(launcher, "stop_session", return_value={"stopped": "lead-alpha"}) as stop, \
                mock.patch.object(launcher, "resume", return_value=(0, {"resumed": "lead-alpha"})) as res:
            lines = watchers.park_lines({"park_waiting_leads": True})
        stop.assert_called_once_with("lead-alpha", "review feedback on its PR: resume")
        res.assert_called_once_with("alpha")
        self.assertIn("resumed alpha (review feedback on its PR (idle lead)) as lead-alpha", lines)

    # ---- review.auto_address_own_prs and bots ----

    def test_the_batch_asks_for_author_types_and_the_comment_before_the_last(self):
        self.baseline()
        self.assertIn("latestReviews(first: 100) { nodes { author { __typename login }", self.queries[-1])
        self.assertIn("comments(last: 2)", self.queries[-1])
        self.assertIn("databaseId author { __typename login }", self.queries[-1])

    def test_a_bot_commented_review_alone_does_not_wake(self):
        self.baseline()
        self.cycle({OWN: gql(reviews=[SUMMARY], threads=[OPENED])})
        self.assertEqual(self.notes("alpha", "adr-"), [])
        self.assertEqual(self.events("pr-feedback"), [])

    def test_a_listed_bot_login_without_a_type_does_not_wake_on_the_slow_path(self):
        self.cycle({OWN: gql()}, batch=False)
        node = t62.gql(reviews=[("coderabbitai", "COMMENTED", "2026-12-04T01:00:00Z")])
        self.cycle({OWN: node}, batch=False)
        self.assertEqual(self.notes("alpha", "adr-"), [])

    def test_a_bot_review_with_a_new_thread_comment_wakes(self):
        self.baseline()
        self.cycle({OWN: gql(reviews=[SUMMARY], threads=[OPENED, thread("T2", (102, BOT, "Bot"))])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn(f"commented by {BOT}; 1 new review comment(s) on unresolved threads", note["text"])

    def test_a_bot_changes_request_wakes(self):
        self.baseline()
        self.cycle({OWN: gql(decision="CHANGES_REQUESTED", threads=[OPENED],
                             reviews=[(BOT, "Bot", "CHANGES_REQUESTED", "2026-12-04T01:00:00Z")])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn(f"changes requested by {BOT}", note["text"])

    def test_a_human_commented_review_wakes(self):
        self.baseline()
        self.cycle({OWN: gql(reviews=[("alice", "User", "COMMENTED", "2026-12-04T01:00:00Z")], threads=[OPENED])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn("commented by alice", note["text"])

    def test_a_bot_ack_after_the_owners_reply_does_not_wake_and_is_not_counted_later(self):
        self.baseline()
        acked = thread("T1", (102, ME, "User"), (103, BOT, "Bot"), starter=BOT)
        self.cycle({OWN: gql(threads=[acked])})
        self.assertEqual(self.notes("alpha", "adr-"), [])
        # The same ack again, and then with the bot's summary review beside it (the field case): still nothing.
        self.cycle({OWN: gql(threads=[acked])})
        self.cycle({OWN: gql(reviews=[SUMMARY], threads=[acked])})
        self.assertEqual(self.notes("alpha", "adr-"), [])
        # A human review later wakes, and the ack is not counted as a new thread comment then.
        self.cycle({OWN: gql(reviews=[SUMMARY, ("alice", "User", "COMMENTED", "2026-12-04T03:00:00Z")],
                             threads=[acked])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn("commented by alice", note["text"])
        self.assertNotIn("new review comment(s)", note["text"])
        self.assertNotIn(f"commented by {BOT}", note["text"])

    def test_a_bot_reply_after_someone_elses_comment_wakes(self):
        self.baseline()
        self.cycle({OWN: gql(threads=[thread("T1", (102, "alice", "User"), (103, BOT, "Bot"), starter=BOT)])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn("1 new review comment(s) on unresolved threads", note["text"])

    def test_a_new_bot_thread_wakes(self):
        self.baseline()
        self.cycle({OWN: gql(threads=[OPENED, thread("T9", (201, BOT, "Bot"))])})
        [note] = self.notes("alpha", "adr-")
        self.assertIn("1 new review comment(s) on unresolved threads", note["text"])


class Reviewless(unittest.TestCase):
    P = {"review": {"repos": [{"repo": "example-org/*"}], "bot_logins": ["coderabbitai"]}}

    def lines(self, reviews):
        import review
        pr = {"state": "OPEN", "isDraft": False, "reviewRequests": [], "headRefOid": "c" * 40, "latestReviews": reviews}
        return review.reviewless_lines({}, {OWN: ("alpha", pr)}, set(), self.P)

    def test_bot_only_reviews_count_as_no_reviewer(self):
        bots = [{"author": {"login": "coderabbitai"}, "state": "COMMENTED"},
                {"author": {"login": BOT, "__typename": "Bot"}, "state": "COMMENTED"},
                {"author": {"login": "helper[bot]"}, "state": "COMMENTED"}]
        [(_, line)] = self.lines(bots)
        self.assertIn(f"review {OWN} (alpha): ready with no reviewer", line)

    def test_a_human_review_is_a_reviewer(self):
        self.assertEqual(self.lines([{"author": {"login": "alice"}, "state": "COMMENTED"}]), [])


def load_tests(loader, tests, pattern):  # WakeReasonsAndBots: only its own tests, not the inherited 0.1.162 ones
    suite = unittest.TestSuite()
    for cls in (WakeReasonsAndBots, Reviewless):
        suite.addTests(cls(n) for n in loader.getTestCaseNames(cls) if n in cls.__dict__)
    return suite


if __name__ == "__main__":
    unittest.main()
