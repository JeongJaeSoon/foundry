"""0.1.142: the github stream reads its PRs in batched GraphQL queries and pauses on GitHub's rate limit."""

import datetime as dt
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import test_foundry as tf  # noqa: E402
import watch  # noqa: E402


def gql_pr(state="OPEN", head="abc1234", more=False):
    return {"state": state, "reviewDecision": None, "headRefOid": head, "headRefName": "b", "title": "T",
            "createdAt": "2026-11-30T00:00:00Z", "isDraft": False, "mergeStateStatus": "CLEAN",
            "reviewRequests": {"nodes": [{"requestedReviewer": {"__typename": "User", "login": "alice"}},
                                         {"requestedReviewer": {"__typename": "Team", "name": "Ops",
                                                                "slug": "example-org/ops"}},
                                         {"requestedReviewer": None}]},
            "latestReviews": {"nodes": [{"author": {"login": "bob"}, "state": "APPROVED",
                                         "submittedAt": "2026-11-30T01:00:00Z"},
                                        {"author": None, "state": "COMMENTED", "submittedAt": "2026-11-30T02:00:00Z"}]},
            "commits": {"nodes": [{"commit": {"statusCheckRollup": {"contexts": {
                "pageInfo": {"hasNextPage": more},
                "nodes": [{"__typename": "CheckRun", "name": "test", "status": "IN_PROGRESS", "conclusion": None,
                           "startedAt": "2026-11-30T00:01:00Z", "completedAt": None, "detailsUrl": "u",
                           "checkSuite": {"workflowRun": {"workflow": {"name": "CI"}}}},
                          {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS", "targetUrl": "t",
                           "createdAt": "2026-11-30T00:02:00Z"}]}}}}]}}


class Batch(unittest.TestCase):
    def setUp(self):
        self.calls = []
        watch.PR_CACHE.clear()
        watch.PR_STATE.clear()
        watch.RATE.clear()
        watch.RATE["until"] = None
        self.addCleanup(watch.PR_CACHE.clear)
        self.addCleanup(watch.RATE.update, {"until": None})
        env = mock.patch.dict(os.environ, {"FOUNDRY_GH": "gh"})
        env.start()
        self.addCleanup(env.stop)

    def run_with(self, answer):
        """answer(args) -> (returncode, stdout, stderr); every gh process is recorded."""
        def fake(args, **kw):
            self.calls.append(args)
            rc, out, err = answer(args)
            return subprocess.CompletedProcess(args, rc, out, err)
        return mock.patch.object(watch.subprocess, "run", fake)

    @staticmethod
    def graphql(prs, remaining=5000):
        def answer(args):
            if args[1:3] != ["api", "graphql"]:
                return 1, "", "unexpected"
            q = args[-1]
            data = {"rateLimit": {"remaining": remaining, "resetAt": "2099-01-01T00:00:00Z"}}
            for k in range(watch.BATCH_SIZE):
                if f"p{k}:" in q:
                    data[f"p{k}"] = {"pullRequest": prs.get(k)}
            return 0, json.dumps({"data": data}), ""
        return answer

    def test_one_query_fills_the_cache_in_the_gh_pr_view_shape(self):
        refs = ["example-org/app#1", "example-org/app#2"]
        with self.run_with(self.graphql({0: gql_pr(), 1: gql_pr("MERGED")})):
            watch.gh_prs(refs)
            pr = watch.gh_pr("example-org/app#1")
            self.assertEqual(watch.gh_pr("example-org/app#2")["state"], "MERGED")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(pr["reviewRequests"], [{"__typename": "User", "login": "alice"},
                                                {"__typename": "Team", "name": "Ops", "slug": "example-org/ops"}])
        self.assertEqual([r["author"]["login"] for r in pr["latestReviews"]], ["bob", ""])
        run, ctx = pr["statusCheckRollup"]
        self.assertEqual((run["workflowName"], run["conclusion"], run["completedAt"]), ("CI", "", watch.ZERO_TIME))
        self.assertEqual((ctx["context"], ctx["startedAt"]), ("lint", "2026-11-30T00:02:00Z"))
        self.assertEqual(watch.ci_bucket(pr["statusCheckRollup"], human=()), "pending")
        self.assertEqual(watch.PR_STATE["example-org/app#2"], "MERGED")

    def test_refs_are_chunked(self):
        refs = [f"example-org/app#{n}" for n in range(1, watch.BATCH_SIZE + 6)]
        with self.run_with(self.graphql({k: gql_pr() for k in range(watch.BATCH_SIZE)})):
            watch.gh_prs(refs)
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len(watch.PR_CACHE), len(refs))

    def test_a_pr_it_could_not_read_falls_back_to_gh_pr_view(self):
        view = {"state": "OPEN", "headRefOid": "zzz"}

        def answer(args):
            if args[1:3] == ["api", "graphql"]:
                return self.graphql({0: gql_pr(more=True)})(args)  # 100+ checks: the rollup needs paging
            return 0, json.dumps(view), ""
        with self.run_with(answer):
            watch.gh_prs(["example-org/app#1", "example-org/app#2"])  # #2: no such PR (null)
            self.assertEqual(watch.PR_CACHE, {})
            self.assertEqual(watch.gh_pr("example-org/app#1"), view)
        self.assertEqual([c[1:3] for c in self.calls], [["api", "graphql"], ["pr", "view"]])

    def test_a_broken_batch_answer_leaves_every_pr_to_gh_pr_view(self):
        with self.run_with(lambda args: (1, "not json", "boom")):
            watch.gh_prs(["example-org/app#1"])
        self.assertEqual(watch.PR_CACHE, {})
        self.assertIsNone(watch.rate_paused())

    def test_few_points_left_pauses_until_the_reset(self):
        with self.run_with(self.graphql({0: gql_pr()}, remaining=watch.RATE_FLOOR - 1)):
            watch.gh_prs(["example-org/app#1"])
            watch.PR_CACHE.clear()
            watch.gh_prs(["example-org/app#2"])
            with self.assertRaisesRegex(RuntimeError, "rate limit"):
                watch.gh_pr("example-org/app#1")
        self.assertEqual(len(self.calls), 1)  # paused: neither the batch nor gh pr view ran again
        self.assertEqual(watch.rate_paused(), dt.datetime(2099, 1, 1, tzinfo=dt.timezone.utc))

    def test_a_rate_limit_error_pauses(self):
        for answer in (lambda a: (1, "", "gh: API rate limit exceeded for user"),
                       lambda a: (0, json.dumps({"errors": [{"type": "RATE_LIMITED"}]}), "")):
            watch.RATE["until"] = None
            with self.run_with(answer):
                watch.gh_prs(["example-org/app#1"])
            self.assertIsNotNone(watch.rate_paused())

    def test_the_pause_ends(self):
        watch.RATE["until"] = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1)
        self.assertIsNone(watch.rate_paused())


class Cycle(tf.Base):
    """cycle_github reads its PRs and the waits' PRs in one batch, and while paused reads nothing and says so once."""

    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.foundry("unit", "keys", "alpha", "--pr", "example-org/app#1")
        self.foundry("wait", "add", "alpha", "--kind", "pr-merge", "--ref", "example-org/app#2")
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))
        self.addCleanup(watch.RATE.update, {"until": None, "said": None})
        watch.RATE.update({"until": None, "said": None})

    def cycle(self, **patches):
        import prefs
        import review
        import watchers
        with mock.patch.object(review, "refresh_others", return_value={}), \
                mock.patch.object(review, "read_auto", return_value=[]), \
                mock.patch.multiple(watch, **patches):
            return watchers.run_cycle("github", prefs.load())

    def test_one_batch_for_the_prs_and_the_waits(self):
        asked = []
        pr = {"state": "OPEN", "reviewDecision": "", "statusCheckRollup": [], "headRefOid": "abc", "headRefName": "b",
              "title": "T", "reviewRequests": [], "latestReviews": [], "mergeStateStatus": "CLEAN"}

        def gh_prs(refs):
            if refs:  # pr aging asks for its untracked PRs too (none here)
                asked.append(sorted(set(refs)))
            for r in refs:
                watch.PR_CACHE[r] = (watch.time.monotonic(), pr)
        spawned = []
        with mock.patch.object(watch.subprocess, "run", side_effect=lambda a, **k: spawned.append(a) or subprocess.CompletedProcess(a, 1, "", "offline")):
            self.cycle(gh_prs=gh_prs)
        self.assertEqual(asked, [["example-org/app#1", "example-org/app#2"]])
        self.assertEqual([a for a in spawned if "pr" in a and "view" in a], [])  # no per-PR process
        import foundrylib as cl
        ops = [(r["op"], r.get("ref") or r.get("wid")) for r in cl.read_journal()]
        self.assertIn(("pr.state", "example-org/app#1"), ops)  # the stream recorded what the batch read
        self.assertIn("wait.seen", [o for o, _ in ops])  # the wait on #2 was observed from the same cache
        log = os.path.join(self.dir, "watch.log")
        if os.path.exists(log):
            with open(log) as f:
                self.assertNotIn('"github"', f.read())

    def test_paused_reads_nothing_and_says_so_once(self):
        watch.RATE["until"] = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)
        no = AssertionError("nothing is read while paused")
        with mock.patch.object(watch.subprocess, "run", side_effect=no):
            lines = self.cycle(gh_prs=mock.Mock(side_effect=no)) + self.cycle(gh_prs=mock.Mock(side_effect=no))
        self.assertEqual(len([x for x in lines if x.startswith("github: rate limit")]), 1)
        log = os.path.join(self.dir, "watch.log")
        if os.path.exists(log):
            with open(log) as f:
                self.assertNotIn("nothing is read", f.read())

    def test_the_owner_pr_search_runs_once_per_window(self):
        import aging
        import factory
        self.addCleanup(aging._LAST_SEARCH.__setitem__, 0, float("-inf"))
        aging._LAST_SEARCH[0] = float("-inf")
        with mock.patch.object(factory, "owner_open_prs", return_value=None) as search:
            aging.pr_cycle()
            aging.pr_cycle()
            self.assertEqual(search.call_count, 1)
            aging._LAST_SEARCH[0] -= aging.OWNER_SEARCH_EVERY
            aging.pr_cycle()
            self.assertEqual(search.call_count, 2)


if __name__ == "__main__":
    unittest.main()
