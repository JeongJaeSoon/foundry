"""0.1.150: the board matches GitHub. pr.state carries the draft flag (folded as isDraft, in the fingerprint), so a draft
is draft and not review; an open PR whose review requests changes is the author's turn (`changes`), never the
reviewer's; `foundry pr refresh <owner/repo#n>` re-reads one PR now and records it even when nothing changed."""

import json
import os
import subprocess
import sys
from unittest import mock

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import test_lifecycle_01142 as t42  # noqa: E402
import views  # noqa: E402
import watch  # noqa: E402
import watchers  # noqa: E402

REF = "example-org/app#5"


def gh_view(**kw):
    """A PR in the `gh pr view --json` shape fake_gh answers."""
    return {"state": "OPEN", "isDraft": False, "reviewDecision": "REVIEW_REQUIRED", "headRefOid": "a" * 40,
            "headRefName": "b", "title": "T", "createdAt": "2026-11-17T09:00:00Z", "mergeStateStatus": "CLEAN",
            "reviewRequests": [], "latestReviews": [], "statusCheckRollup": [{"conclusion": "SUCCESS"}], **kw}


class Base(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")
        self.foundry("unit", "keys", "alpha", "--pr", REF)

    def ops(self, op):
        return [r for r in self.journal() if r["op"] == op]

    def pr(self, uid="alpha"):
        return next(p for p in self.snap()["units"][uid]["prs"] if f"{p['repo']}#{p['number']}" == REF)

    def stream(self):
        """The github stream's PR-change lines for REF (one cycle)."""
        _, out = self.foundry("watch", "stream", "--kind", "github", "--once")
        return [x for x in (out if isinstance(out, str) else "").splitlines() if f"pr {REF} (" in x]

    def model(self):
        return self.foundry("board", "--format", "json")[1]

    def view(self, uid):
        return next(r["view"] for sec in self.model()["sections"] for r in sec["rows"] if r["id"] == uid)


class Draft(Base):
    def test_the_fold_keeps_draft_and_its_clearing(self):
        self.record("pr.state", unit="alpha", repo="example-org/app", number=5, state="OPEN", draft=True)
        self.assertIs(self.pr()["isDraft"], True)
        self.record("pr.state", unit="alpha", repo="example-org/app", number=5, state="OPEN")  # an old record
        self.assertIs(self.pr()["isDraft"], True)
        self.record("pr.state", unit="alpha", repo="example-org/app", number=5, state="OPEN", draft=False)
        self.assertIs(self.pr()["isDraft"], False)

    def test_the_stream_records_draft_and_the_board_says_draft(self):
        self.gh({REF: gh_view(isDraft=True, reviewRequests=[{"login": "alice"}])})
        self.foundry("wait", "add", "alpha", "--kind", "pr-review", "--ref", REF)
        self.stream()
        self.assertIs(self.ops("pr.state")[-1]["draft"], True)
        row = next(r for r in self.model()["pr_tab"] if r["ref"] == REF)
        self.assertEqual((row["state"], row["gh"], row["who"]), ("draft", "draft", "foundry"))
        self.assertEqual(row["action"], views.next_action("draft", None)[0])
        v = self.view("alpha")
        self.assertEqual((v["next"], v["who"]), (views._tr("act_finish_draft"), "foundry"))

    def test_a_unit_not_waiting_keeps_its_own_status_line(self):
        self.record("pr.state", unit="alpha", repo="example-org/app", number=5, state="OPEN", draft=True)
        v = self.view("alpha")
        self.assertNotEqual(v["status_line"], views._tr("draft"))
        self.assertNotEqual(v["next"], views._tr("act_finish_draft"))

    def test_draft_flip_is_a_change_and_the_v3_bump_alone_prints_nothing(self):
        ready = gh_view()
        self.gh({REF: ready})
        fp = watchers._pr_facts(ready)[0]
        self.assertTrue(fp.endswith("|v3"))
        with open(os.path.join(self.dir, "watch-github.json"), "w") as f:
            json.dump({REF: watchers._fp_core(fp) + "|v2"}, f)  # what 0.1.149 left behind
        n = len(self.ops("pr.state"))
        self.assertEqual(self.stream(), [])  # re-recorded once, nothing printed
        self.assertEqual(len(self.ops("pr.state")), n + 1)
        self.assertEqual(self.stream(), [])
        self.assertEqual(len(self.ops("pr.state")), n + 1)
        self.gh({REF: gh_view(isDraft=True)})
        lines = self.stream()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("OPEN draft review=", lines[0])
        self.assertIs(self.pr()["isDraft"], True)


class ChangesRequested(Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "beta", "--title", "Beta", "--repo", "app")
        for uid, n, review in (("alpha", 5, "CHANGES_REQUESTED"), ("beta", 6, "REVIEW_REQUIRED")):
            self.record("pr.state", unit=uid, repo="example-org/app", number=n, state="OPEN", review=review,
                        ci="success", reviewers=["alice"], auto_reviewers=[], title=f"PR {n}",
                        created="2026-11-02T09:00:00+09:00")
            self.foundry("wait", "add", uid, "--kind", "pr-review", "--ref", f"example-org/app#{n}")

    def test_the_author_acts_not_the_reviewer(self):
        rows = {r["ref"]: r for r in self.model()["pr_tab"]}
        ch, rv = rows[REF], rows["example-org/app#6"]
        self.assertEqual((ch["state"], ch["state_ko"], ch["who"], ch["gh_review"]),
                         ("changes", views._tr("changes_requested"), "foundry", "changes"))
        self.assertEqual(ch["action"], views._tr("act_address_changes"))
        self.assertEqual(rv["state"], "review")
        self.assertIn(views._tr("changes_requested") + " 1", self.model()["pr_summary"]["text"])
        v = self.view("alpha")
        self.assertEqual((v["status_line"], v["next"], v["who"]),
                         (views._tr("changes_requested"), views._tr("act_address_changes"), "foundry"))
        self.assertEqual(self.view("beta")["who"], "reviewer")

    def test_no_reviewer_reminder_or_aging_card_for_it(self):
        acts = self.foundry("pr", "age", "--dry-run")[1]["actions"]
        self.assertIn("example-org/app#6", acts)  # the same age in review does get one
        self.assertNotIn(REF, acts)


class Refresh(Base):
    def test_leads_and_the_foreman_may_run_it(self):
        self.start_lead("alpha")
        cmd = {"command": f"foundry pr refresh {REF}"}
        for who in (tf.LEAD, tf.ORCH):
            out = self.hook("PreToolUse", tool_name="Bash", tool_input=cmd, **who)
            self.assertFalse(self.denied(out), (who, out))

    def test_refresh_records_every_time_and_refuses_what_it_cannot_record(self):
        self.gh({REF: gh_view(isDraft=True)})
        for _ in range(2):
            rc, out = self.foundry("pr", "refresh", REF)
            self.assertEqual((out["refreshed"], out["unit"], out["draft"]), (REF, "alpha", True))
        self.assertEqual(len(self.ops("pr.state")), 2)  # unchanged, recorded anyway
        self.assertIs(self.pr()["isDraft"], True)
        self.foundry("pr", "refresh", "example-org/app#9", ok=(2,))  # no unit records it
        self.foundry("pr", "refresh", "not-a-ref", ok=(2,))
        self.gh({})
        self.foundry("pr", "refresh", REF, ok=(1,))  # gh failed: nothing recorded
        self.assertEqual(len(self.ops("pr.state")), 2)

    def test_refresh_reads_through_the_batched_reader(self):
        calls = []

        def fake(args, **kw):
            calls.append(args)
            rc, out, err = t42.Batch.graphql({0: t42.gql_pr()})(args)
            return subprocess.CompletedProcess(args, rc, out, err)
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        self.addCleanup(lambda: os.environ.update(FOUNDRY_STATE_DIR=keep) if keep else os.environ.pop("FOUNDRY_STATE_DIR"))
        watch.PR_CACHE.clear()
        watch.RATE.update({"until": None})
        self.addCleanup(watch.PR_CACHE.clear)
        import review
        with mock.patch.dict(os.environ, {"FOUNDRY_GH": "gh"}), mock.patch.object(watch.subprocess, "run", fake), \
                mock.patch.object(review, "read_auto", return_value=[]):
            self.assertEqual(watchers.refresh_pr(REF)[0], 0)
            self.assertEqual(watchers.refresh_pr(REF)[0], 0)  # a cached answer is read again
        self.assertEqual([c[1:3] for c in calls], [["api", "graphql"]] * 2)
        recs = self.ops("pr.state")
        self.assertEqual(len(recs), 2)
        self.assertEqual((recs[-1]["reviewers"], recs[-1]["approvers"], recs[-1]["draft"]), (["alice"], ["bob"], False))
        watch.RATE["until"] = watch.dt.datetime.now(watch.dt.timezone.utc) + watch.dt.timedelta(minutes=5)
        self.addCleanup(watch.RATE.update, {"until": None})
        with mock.patch.object(watch.subprocess, "run", side_effect=AssertionError("paused: nothing is read")):
            rc, out = watchers.refresh_pr(REF)
        self.assertEqual(rc, 1)
        self.assertIn("rate limit", out["error"])
        self.assertEqual(len(self.ops("pr.state")), 2)
