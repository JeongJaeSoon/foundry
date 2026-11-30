"""0.1.136: a release check that catches up late names the first tag that holds a PR's merge commit, not the newest;
a done or cancelled release unit does not block a new one for the same PRs; a Slack send refused after the send hook
let it through (permission denied, the approver denied) leaves no in-flight marker; an outbox item's send is filed
under the outbox item's kind."""

import json
import os
import sys
import unittest
import unittest.mock

import test_foundry as tf
import test_lifecycle_0180 as t180
from test_watchers import Streams

sys.path.insert(0, tf.SCRIPTS)

SHA = "c0ffee1"
CMP = "api repos/o/r/compare/c0ffee1..."
SLACK = "mcp__plugin_acme_acme-slack__slack_send_message"


class LateReleaseCheck(Streams):
    def tags(self, contains, behind=(), ahead_by=None):
        """`contains`: tags holding the commit; the rest answer `behind` (or nothing, for gh being down)."""
        names = ["core-rel-20261127100000", "core-rel-20261127181624", "core-rel-20261127200000",
                 "web-rel-20261127120000", "web-rel-20261127221751"]
        data = {"o/r#5": {"mergeCommit": {"oid": SHA}}, "api repos/o/r/tags?per_page=100": [{"name": n} for n in names]}
        for n in names:
            if n in contains:
                data[CMP + n] = {"status": "ahead", "ahead_by": (ahead_by or {}).get(n, 1)}
            elif n in behind:
                data[CMP + n] = {"status": "behind"}
        self.gh(data)

    def test_catching_up_late_names_the_first_tag_that_holds_it(self):
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="MERGED")
        self.tags(contains=())  # gh down (token expired): no compare answers, nothing recorded, nothing marked tried
        self.assertEqual(self.stream("github"), [])
        self.assertEqual(self.ops("pr.released"), [])
        hold = ("core-rel-20261127181624", "core-rel-20261127200000", "web-rel-20261127221751")
        self.tags(contains=hold, behind=("core-rel-20261127100000", "web-rel-20261127120000"),
                  ahead_by={"core-rel-20261127181624": 3, "core-rel-20261127200000": 9,
                            "web-rel-20261127221751": 20})
        lines = self.stream("github", now="2026-11-18T12:00:00+09:00")
        self.assertEqual(lines, ["[foundry github] pr o/r#5 (alpha): released in core-rel-20261127181624"])
        self.assertEqual([r["tag"] for r in self.ops("pr.released")], ["core-rel-20261127181624"])

    def test_the_backfill_also_names_the_first_tag(self):
        import release
        self.tags(contains=("core-rel-20261127181624", "core-rel-20261127200000", "web-rel-20261127221751"),
                  behind=("core-rel-20261127100000", "web-rel-20261127120000"),
                  ahead_by={"core-rel-20261127181624": 3, "core-rel-20261127200000": 9,
                            "web-rel-20261127221751": 20})
        keep = os.environ.get("FOUNDRY_GH"), os.environ.get("FAKE_GH_DATA")
        os.environ.update(FOUNDRY_GH=tf.FAKE_GH, FAKE_GH_DATA=os.path.join(self.dir, "gh.json"))
        try:
            self.assertEqual(release.tag_containing("o/r", 5, "*-rel-*", SHA), "core-rel-20261127181624")
        finally:
            for k, v in zip(("FOUNDRY_GH", "FAKE_GH_DATA"), keep):
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})


class DoneReleaseDoesNotBlock(t180.FactsApprove):
    def test_a_done_release_unit_does_not_block_a_new_one_an_open_one_does(self):
        _, out = self.foundry("release", "new", "webapp", "--pr", "example-org/webapp#1")[:2]
        first = out["unit"]
        self.assertEqual(self.foundry("release", "new", "webapp", "--pr", "example-org/webapp#1", ok=(2,))[0], 2)
        self.record("unit.status", id=first, status="done", note="reached dev only")
        rc, out = self.foundry("release", "new", "webapp", "--pr", "example-org/webapp#1")[:2]
        self.assertEqual(rc, 0)
        self.assertNotEqual(out["unit"], first)
        self.assertEqual(self.snap()["units"][out["unit"]]["release"]["prs"], ["example-org/webapp#1"])


for _name in dir(t180.FactsApprove):  # the fixture, not its tests
    if _name.startswith("test_") and _name != "test_a_done_release_unit_does_not_block_a_new_one_an_open_one_does":
        setattr(DoneReleaseDoesNotBlock, _name, None)
for _name in dir(Streams):
    if _name.startswith("test_") and not _name.startswith(("test_catching", "test_the_backfill")):
        setattr(LateReleaseCheck, _name, None)


class SlackInFlight(tf.Base):
    MSG = {"channel_id": "C1", "message": "Daily report: PR review requests 2, review please on example-org/app#9"}

    def pre(self, msg=None):
        return self.hook("PreToolUse", tool_name=SLACK, tool_input=msg or self.MSG)

    def states(self):
        return sorted({v["state"] for v in self.snap()["sends"].values()})

    def test_a_send_denied_after_the_hook_let_it_through_releases_its_marker(self):
        self.assertIsNone(self.pre())
        self.assertEqual(self.states(), ["pending"])
        self.hook("PermissionDenied", tool_name=SLACK, tool_input=self.MSG, reason="classifier said no")
        self.assertEqual(self.states(), ["released"])
        self.assertIsNone(self.pre())  # a retry right away is not "being sent right now"

    def test_the_approver_denying_releases_it_too(self):
        import approve
        import hook
        self.assertIsNone(self.pre())
        inp = {"tool_name": SLACK, "tool_input": self.MSG, "session_id": "S1"}
        keep = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        try:
            with unittest.mock.patch.object(approve, "handle", lambda i: approve.LAST.update(behavior="deny")):
                hook.permission_request(inp)
        finally:
            os.environ.pop("FOUNDRY_STATE_DIR", None) if keep is None else os.environ.update(FOUNDRY_STATE_DIR=keep)
        self.assertEqual(self.states(), ["released"])

    def test_a_sent_record_is_never_released(self):
        self.assertIsNone(self.pre())
        self.hook("PostToolUse", tool_name=SLACK, tool_input=self.MSG, tool_response={"ok": True})
        self.hook("PermissionDenied", tool_name=SLACK, tool_input=self.MSG, reason="late")
        self.assertEqual(self.states(), ["sent"])
        self.assertTrue(self.denied(self.pre()))

    def test_a_hook_refusal_takes_no_marker(self):
        getattr(self, "env")["FOUNDRY_NOW"] = "2026-11-18T23:00:00+09:00"  # inside the default 22:00-08:00
        out = self.pre()
        self.assertIn("quiet hours", json.dumps(out))
        self.assertEqual(self.snap()["sends"], {})

    def test_an_outbox_items_send_takes_the_items_kind(self):
        import slackguard
        self.assertEqual(slackguard.idempotency_keys(self.MSG)[1], "review-ask")  # what the text alone reads as
        self.record("outbox.add", oid="ob-report", unit=None, channel="C1", thread=None, kind="report",
                    text=self.MSG["message"], prs=["example-org/app#9"], to=[])
        self.assertIsNone(self.pre())
        kinds = {v["kind"] for v in self.snap()["sends"].values()}
        self.assertEqual(kinds, {"report"})
        self.hook("PostToolUse", tool_name=SLACK, tool_input=self.MSG, tool_response={"ok": True})
        self.assertEqual(self.states(), ["sent"])  # the post hook files it under the same key


def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for cls in (LateReleaseCheck, DoneReleaseDoesNotBlock, SlackInFlight):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    return suite


if __name__ == "__main__":
    unittest.main()
