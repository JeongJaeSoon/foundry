"""0.1.206: a waiting-PR card only when it is true. The wait starts at the latest of out of draft, a review request to a
person and a review ask out in Slack (aging.review_clock), not at the PR's creation; the card's reason says only what
is recorded; an open pr-aging or pr-orphan card that is no longer true closes by itself and may be asked again once it
is; the foreman closes one without the owner's words only when the records show it is no longer true."""

import os
import sys
import unittest
from unittest import mock

import test_foundry as tf
from test_lifecycle_0125 import REF, _Clock
from test_lifecycle_01142 import gql_pr

sys.path.insert(0, tf.SCRIPTS)
import aging  # noqa: E402
import foundrylib as cl  # noqa: E402
import watch  # noqa: E402

CREATED = "2026-11-02T10:00:00+09:00"  # a Monday, 11 business days before READY
READY = "2026-11-17T09:00:00+09:00"
LATE = "2026-11-24T12:00:00+09:00"  # 5 business days after READY
SAID = "닫아줘"


def clock(ready=None, **asked):
    return {"ready": ready, "asked": asked}


class _Waiting(_Clock):
    def setUp(self):
        super().setUp()
        self.at(CREATED)
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        env = mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir, "FAKE_GH_DATA": self.env["FAKE_GH_DATA"]})
        env.start()
        self.addCleanup(env.stop)
        watch.PR_CACHE.clear()
        self.addCleanup(watch.PR_CACHE.clear)

    def pr(self, number=5, **kw):
        self.record("pr.state", **{"unit": "alpha", "repo": "o/r", "number": number, "state": "OPEN", "title": "t",
                                   "draft": False, "review": "REVIEW_REQUIRED", "created": CREATED, **kw})

    def ask(self, kind="review-ask", oid="ob-ask", ref=REF):
        self.record("outbox.add", oid=oid, unit="alpha", channel="C1", thread=None, kind=kind, text="x", prs=[ref],
                    to=["U1"])
        self.record("outbox.done", oid=oid, sent_ts="1795061530.355009")

    def age(self):
        self.foundry("pr", "age")

    def aging_cards(self):
        return [c for c in (self.snap().get("cards") or {}).values() if str(c.get("key")).startswith("pr-aging:")]

    def opened(self):
        """REF's card, opened because it really waited."""
        self.pr(clock=clock(READY, alice=READY))
        self.at(LATE)
        self.age()
        (card,) = self.aging_cards()
        self.assertIsNone(card["answer"])
        return card

    def closed(self, cid, *words):
        c = self.snap()["cards"][cid]
        self.assertEqual((c["answer"], c["answered_by"]), ("moot", "foundry"))
        for w in words:
            self.assertIn(w, c["moot"])


class TheFiveCases(_Waiting):
    """Five PRs created as drafts long ago came out of draft in the morning; four are approved within the hour, the
    fifth was asked of nobody. None of them waited for a review."""

    def fixtures(self):
        for n in range(1, 5):
            yield n, {"clock": clock(READY, alice=READY)}, {"review": "APPROVED", "approvers": ["alice"]}
        yield 5, {"clock": clock(READY)}, {}

    def test_no_card_when_they_come_out_of_draft_nor_after_the_approval(self):
        self.at(READY)
        for n, before, _ in self.fixtures():
            self.pr(n, **before)
        self.at("2026-11-17T09:30:00+09:00")
        self.age()
        self.assertEqual(self.aging_cards(), [])
        for n, before, after in self.fixtures():
            self.pr(n, **{**before, **after})
        self.at("2026-11-17T10:30:00+09:00")
        self.age()
        self.assertEqual(self.aging_cards(), [])

    def test_the_same_for_owner_prs_no_unit_tracks(self):
        rows = [{"repo": "o/free", "number": n, "title": "t", "createdAt": CREATED, "isDraft": False,
                 "facts": {"state": "OPEN", "isDraft": False, **before, **after}} for n, before, after in self.fixtures()]
        self.record("pr.owner_open", prs=rows)
        self.at("2026-11-17T10:30:00+09:00")
        self.age()
        self.assertEqual(self.aging_cards(), [])

    def test_five_cards_opened_wrongly_by_an_older_version_close(self):
        for n, before, after in self.fixtures():
            self.pr(n, **{**before, **after})
            self.record("decide.open", id=f"d-000{n}", key=f"pr-aging:o/r#{n}", unit=None, repo="o/r", question="q",
                        options=[{"key": "close"}, {"key": "wait"}], asked_by="foundry")
        self.at("2026-11-17T10:30:00+09:00")
        self.age()
        for n in range(1, 5):
            self.closed(f"d-000{n}", f"o/r#{n}", "승인됨")
        self.closed("d-0005", "영업일 5일이 안 됨")
        self.assertEqual(len(self.aging_cards()), 5)  # none opened again


class TheClock(_Waiting):
    def acts(self):
        return self.foundry("pr", "age", "--dry-run")[1]["actions"].get(REF)

    def test_the_latest_of_the_three_starts_it(self):
        self.at(LATE)
        late = "2026-11-20T09:00:00+09:00"
        for c, want in ((clock(READY, alice=CREATED), True), (clock(CREATED, alice=READY), True),
                        (clock(CREATED, alice=late), False), (clock(late, alice=CREATED), False),
                        (clock(CREATED, alice=CREATED, bob=late), False), (clock(), False)):
            self.pr(clock=c)
            self.assertEqual(self.acts() == "owner-decision", want, c)

    def test_a_slack_ask_starts_it_too(self):
        self.pr(clock=clock(CREATED, alice=CREATED))
        self.at("2026-11-20T09:00:00+09:00")
        self.ask()
        self.at(LATE)
        self.assertNotEqual(self.acts(), "owner-decision")
        self.at("2026-11-27T12:00:00+09:00")
        self.assertEqual(self.acts(), "owner-decision")

    def test_a_bot_request_does_not(self):
        self.pr(clock=clock(**{"coderabbitai": CREATED}))
        self.at(LATE)
        self.assertNotEqual(self.acts(), "owner-decision")

    def test_reminders_do_not_restart_it_and_stay_as_they_were(self):
        self.pr(clock=clock(CREATED, alice=CREATED))
        self.ask()
        self.at("2026-11-04T12:00:00+09:00")
        self.assertEqual(self.acts(), "remind")
        self.ask("review-remind", "ob-rem")
        self.at("2026-11-09T12:00:00+09:00")
        self.assertEqual(self.acts(), "owner-decision")

    def test_no_card_for_an_approved_pr_whose_ci_runs(self):
        self.pr(clock=clock(CREATED, alice=CREATED), review="APPROVED", ci="pending")
        self.at(LATE)
        self.assertNotEqual(self.acts(), "owner-decision")

    def test_an_old_approved_or_changes_requested_pr_gets_no_reminder(self):
        cases = ({"review": "APPROVED", "ci": "pending"}, {"review": "", "approvers": ["alice"]},
                 {"review": "", "feedback": ["alice:CHANGES_REQUESTED:t"]}, {"review": "REVIEW_REQUIRED"})
        for n, kw in enumerate(cases, 1):
            self.at("2026-11-20T09:00:00+09:00")
            self.pr(n, clock=clock(CREATED, alice=CREATED), **kw)
            self.ask(oid=f"ob-{n}", ref=f"o/r#{n}")
        self.at(LATE)
        self.assertEqual(self.foundry("pr", "age", "--dry-run")[1]["actions"], {"o/r#4": "remind"})

    def test_a_repo_without_required_reviews_reads_the_reviews(self):
        turn = lambda **kw: aging.review_turn({}, REF, {"clock": clock(CREATED, alice=CREATED), **kw},  # noqa: E731
                                              cl.parse_ts(LATE), self.p)
        import prefs
        self.p = prefs.defaults()
        self.assertEqual(turn(), "overdue")
        self.assertEqual(turn(approvers=["alice"]), "approved")
        self.assertEqual(turn(approvers=["coderabbitai"]), "overdue")
        self.assertEqual(turn(approvers=["alice"], reviewers=["alice"]), "overdue")  # asked again
        self.assertEqual(turn(feedback=["alice:CHANGES_REQUESTED:t"]), "changes")
        self.assertEqual(turn(approvers=["alice"], review="REVIEW_REQUIRED"), "overdue")  # one of two approvals


class TheCard(_Waiting):
    def test_the_reason_says_a_reminder_only_when_one_went_out(self):
        card = self.opened()
        self.assertIn("영업일 5일 넘게 리뷰를 기다리고", card["question"])
        self.assertEqual(card["recommended"], "wait")
        self.assertIn("리마인드를 보낸 기록이 없다", card["reason"])

    def test_with_a_reminder(self):
        self.at(READY)
        self.ask("review-remind", "ob-rem")
        card = self.opened()
        self.assertEqual((card["recommended"], card["reason"]), ("reassign", "리마인드를 이미 보냈는데 리뷰가 없다"))

    def test_out_of_draft_but_asked_of_nobody(self):
        self.pr(clock=clock(READY))
        self.at(LATE)
        self.age()
        (card,) = self.aging_cards()
        self.assertIn("리뷰를 요청한 기록이 없습니다", card["question"])
        self.assertEqual(card["recommended"], "reassign")

    def test_it_closes_by_itself_once_not_true_and_says_so_in_the_log(self):
        for kw, word in (({"review": "APPROVED"}, "승인됨"), ({"draft": True}, "초안으로"),
                         ({"review": "CHANGES_REQUESTED"}, "수정 요청"),
                         ({"clock": clock(READY, alice=LATE)}, "영업일 5일이 안 됨")):
            with self.subTest(word):
                cid = self.opened_again()
                self.pr(**kw)
                lines = self.foundry("pr", "age")[1]["lines"]
                self.assertTrue(any(x.startswith(f"card {cid}: 자동 종료 (") and word in x for x in lines), lines)
                self.closed(cid, word)
                self.assertFalse(any(x.startswith("card ") for x in self.foundry("pr", "age")[1]["lines"]))  # once

    def opened_again(self):
        """A card closed as not true does not stop the next one that is."""
        self.pr(clock=clock(READY, alice=READY))
        self.at(LATE)
        self.age()
        (card,) = [c for c in self.aging_cards() if c["answer"] is None]
        return card["id"]

    def test_one_line_in_the_handover(self):
        cid = self.opened()["id"]
        self.pr(review="APPROVED")
        self.age()
        text = self.foundry("report", "handover")[1]
        text = text if isinstance(text, str) else str(text)
        self.assertEqual(text.split("자동 종료")[1].split("##")[0].count(cid), 1)

    def test_it_stays_while_true_or_when_the_records_cannot_tell(self):
        cid = self.opened()["id"]
        self.age()
        self.assertIsNone(self.snap()["cards"][cid]["answer"])
        self.record("decide.open", id="d-0900", key="pr-aging:o/r#77", unit=None, repo="o/r", question="q",
                    options=[{"key": "close"}, {"key": "wait"}], asked_by="foundry")
        self.pr(77)  # no clock read, no ask
        self.age()
        self.assertIsNone(self.snap()["cards"]["d-0900"]["answer"])

    def test_an_answered_card_is_not_touched_nor_asked_again(self):
        cid = self.opened()["id"]
        self.foundry("decide", "answer", cid, "wait", "--by", "owner")
        self.pr(review="APPROVED")
        self.age()
        self.pr(review="REVIEW_REQUIRED")
        self.age()
        (c,) = self.aging_cards()
        self.assertEqual((c["answer"], c["answered_by"]), ("wait", "owner"))

    def test_an_orphan_card_closes_when_a_live_unit_holds_the_pr_again(self):
        self.pr(clock=clock(READY))
        self.foundry("unit", "status", "alpha", "done", "--note", "shipped")
        self.at(READY)
        self.age()
        cid = self.cards("pr-orphan:")[f"pr-orphan:{REF}"]["id"]
        self.age()
        self.assertIsNone(self.snap()["cards"][cid]["answer"])
        self.foundry("unit", "new", "--id", "beta", "--title", "Beta", "--repo", "app")
        self.foundry("pr", "adopt", REF, "--unit", "beta")
        self.age()
        self.closed(cid, "beta")


class TheForemanWithdraws(_Waiting):
    def withdraw(self, cid, *more, ok=(0,), by="foreman"):
        return self.foundry("decide", "withdraw", cid, "--by", by, "--reason", "잘못 올림", *more, ok=ok)[1]

    def test_only_when_the_records_say_it_is_not_true(self):
        cid = self.opened()["id"]
        self.withdraw(cid, ok=(2,))
        self.assertIsNone(self.snap()["cards"][cid]["answer"])
        self.pr(review="APPROVED")
        self.withdraw(cid, by="lead", ok=(2,))
        self.assertIn("승인됨", self.withdraw(cid)["fact"])
        c = self.snap()["cards"][cid]
        self.assertEqual((c["answer"], c["answered_by"]), ("withdrawn", "foreman"))
        self.assertIn("승인됨", c["answer_note"])

    def test_a_true_card_still_closes_on_the_owners_words(self):
        cid = self.opened()["id"]
        self.assertEqual(self.withdraw(cid, "--quote", SAID)["quote"], SAID)
        self.age()
        self.assertEqual(len(self.aging_cards()), 1)  # the owner's close holds

    def test_every_other_card_keeps_the_rule(self):
        self.pr(review="APPROVED")
        for cid, key, by in (("d-0801", f"alpha:{REF}", "foundry"), ("d-0802", f"pr-aging:{REF}", "line-lead")):
            self.record("decide.open", id=cid, key=key, unit=None, repo="o/r", question="q",
                        options=[{"key": "a"}, {"key": "b"}], asked_by=by)
            self.withdraw(cid, ok=(2,))


class Reading(_Waiting):
    NODES = [{"__typename": "ReviewRequestedEvent", "createdAt": "t1", "requestedReviewer": {"__typename": "User", "login": "alice"}},
             {"__typename": "ReadyForReviewEvent", "createdAt": "t2"},
             {"__typename": "ReviewRequestedEvent", "createdAt": "t3", "requestedReviewer": {"__typename": "Team"}},
             {"__typename": "ReviewRequestedEvent", "createdAt": "t3", "requestedReviewer": {"__typename": "Bot"}},
             {"__typename": "ReviewRequestedEvent", "createdAt": "t4", "requestedReviewer": None},
             {"__typename": "ReviewRequestedEvent", "createdAt": "t5", "requestedReviewer": {"__typename": "User", "login": "alice"}}]

    def test_the_batch_reads_the_times_of_people_only(self):
        view = watch._view({**gql_pr(), "timelineItems": {"nodes": self.NODES}})
        self.assertEqual(view["clock"], {"ready": "t2", "asked": {"alice": "t5"}})
        self.assertIsNone(watch._view(gql_pr())["clock"])  # not read: never "nobody was asked"

    def test_a_pr_with_too_many_checks_for_the_batch_keeps_its_times(self):
        import json
        import subprocess
        pr = {**gql_pr(more=True), "timelineItems": {"nodes": self.NODES}}

        def run(args, **kw):
            out = {"data": {"p0": {"pullRequest": pr}}} if "graphql" in args else {"state": "OPEN"}
            return subprocess.CompletedProcess(args, 0, json.dumps(out), "")
        self.addCleanup(watch.PARTIAL.clear)
        with mock.patch.object(watch.subprocess, "run", run):
            watch.gh_prs([REF])
            self.assertNotIn(REF, watch.PR_CACHE)
            self.assertEqual(aging.review_facts(watch.batch_view(REF))["clock"]["ready"], "t2")
            self.assertEqual(watch.gh_pr(REF)["clock"], {"ready": "t2", "asked": {"alice": "t5"}})

    def test_no_card_while_github_reads_are_paused(self):
        self.pr(clock=clock(READY, alice=READY))
        self.at(LATE)
        with mock.patch.object(watch, "rate_paused", return_value=cl.parse_ts(LATE)):
            aging.pr_cycle()
        self.assertEqual(self.aging_cards(), [])

    def view(self, **kw):
        return {**watch._view({**gql_pr(), "timelineItems": {"nodes": []}}), "latestReviews": [], "reviewRequests": [],
                "statusCheckRollup": [], **kw}

    def read(self, views):
        asked = []

        def gh_prs(refs, threads=None):
            asked.extend(refs)
            watch.PR_CACHE.update({r: (watch.time.monotonic(), views[r]) for r in refs if r in views})
        return asked, mock.patch.object(watch, "gh_prs", gh_prs)

    def test_the_stream_records_them_even_when_nothing_else_changed(self):
        import prefs
        import review
        import watchers
        self.pr()
        aging._LAST_SEARCH[0] = watch.time.monotonic()  # no owner search here
        self.addCleanup(aging._LAST_SEARCH.__setitem__, 0, float("-inf"))

        def cycle(c):
            watch.PR_CACHE.clear()
            _, patch = self.read({REF: self.view(clock=c)})
            with patch, mock.patch.object(review, "refresh_others", return_value={}), \
                    mock.patch.object(review, "read_auto", return_value=[]):
                watchers.run_cycle("github", prefs.load())
            return self.snap()["units"]["alpha"]["prs"][0].get("clock")
        self.assertIsNone(cycle(None))  # the `gh pr view` fallback has none
        c = clock(READY, alice=READY)
        self.assertEqual(cycle(c), c)
        self.assertEqual(cycle(None), c)
        states = lambda: len([r for r in cl.read_journal() if r["op"] == "pr.state"])  # noqa: E731
        n = states()
        cycle(c)
        self.assertEqual(states(), n)  # recorded once

    def test_a_pr_about_to_get_a_card_is_read_first(self):
        self.pr(clock=clock(READY, alice=READY))
        self.at(LATE)
        aging._LAST_SEARCH[0] = watch.time.monotonic()
        self.addCleanup(aging._LAST_SEARCH.__setitem__, 0, float("-inf"))
        asked, patch = self.read({REF: self.view(reviewDecision="APPROVED")})
        with patch:
            aging.pr_cycle()
        self.assertEqual((asked, self.aging_cards()), ([REF], []))  # approved since the last poll
        watch.PR_CACHE.clear()
        asked, patch = self.read({REF: self.view(clock=clock(READY, alice=READY))})
        with patch:
            aging.pr_cycle()
            self.assertEqual(len(self.aging_cards()), 1)
            del asked[:]
            aging.pr_cycle()
        self.assertEqual(asked, [])  # it has its card: not read again

    def test_an_owner_pr_found_approved_is_searched_again_at_once(self):
        self.record("pr.owner_open", prs=[{"repo": "o/r", "number": 9, "title": "t", "createdAt": CREATED,
                                           "facts": {"state": "OPEN", "clock": clock(READY, alice=READY)}}])
        self.at(LATE)
        aging._LAST_SEARCH[0] = watch.time.monotonic()
        self.addCleanup(aging._LAST_SEARCH.__setitem__, 0, float("-inf"))
        _, patch = self.read({"o/r#9": self.view(reviewDecision="APPROVED")})
        with patch:
            aging.pr_cycle()
        self.assertEqual((self.aging_cards(), aging._LAST_SEARCH[0]), ([], float("-inf")))

    def test_the_owner_search_reads_untracked_prs_once_and_keeps_what_it_knew(self):
        import factory
        self.pr()
        rows = [{"repo": "o/r", "number": n, "title": "t", "url": "u", "createdAt": CREATED, "isDraft": False}
                for n in (5, 9)]
        self.addCleanup(aging._LAST_SEARCH.__setitem__, 0, float("-inf"))
        for views in ({"o/r#9": self.view(clock=clock(READY))}, {}):
            watch.PR_CACHE.clear()
            aging._LAST_SEARCH[0] = float("-inf")
            asked, patch = self.read(views)
            with patch, mock.patch.object(factory, "owner_open_prs", return_value=[dict(x) for x in rows]):
                aging.pr_cycle()
                aging.pr_cycle()
            self.assertEqual(asked, ["o/r#9"])
            owned = self.snap()["owner_prs"]
            self.assertEqual(owned["o/r#9"]["facts"]["clock"], clock(READY))
            self.assertNotIn("facts", owned["o/r#5"])  # its unit's record has them


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for cls in (TheFiveCases, TheClock, TheCard, TheForemanWithdraws, Reading):
        suite.addTests(cls(n) for n in sorted(vars(cls)) if n.startswith("test_"))
    return suite


if __name__ == "__main__":
    unittest.main()
