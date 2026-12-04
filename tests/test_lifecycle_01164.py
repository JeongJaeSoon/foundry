"""0.1.164: leads and shop-bosses make small edits themselves (no per-edit delegate warning); the Large Write warning
only in foundry sessions; a cut list in the recovery brief or a unit handoff says how many more and where they are;
`review assign` ignores app, team and bot review requests when it looks for an existing reviewer."""

import unittest

import test_foundry as tf
import test_lifecycle_0118 as t18
from test_foundry import ORCH

WRITE = {"file_path": "/wt/alpha/x.py", "content": "x"}
BIG = {"file_path": "/tmp/report.md", "content": "x" * 50000}


class Lifecycle01164(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha", sid="SL")

    def context(self, out):
        return ((out or {}).get("hookSpecificOutput") or {}).get("additionalContext") or ""

    # ---- F1/F2: no delegate warning ----

    def test_no_delegate_warning_on_a_lead_or_boss_edit(self):
        for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
            out = self.hook("PreToolUse", tool_name=tool, tool_input=WRITE, agent_type="foundry:line-lead",
                            session_id="SL")
            self.assertIsNone(out, (tool, out))
        self.foundry("unit", "new", "--id", "repo1", "--title", "Repo1", "--kind", "repo", "--repo", "example-org/app")
        self.start_lead("repo1", sid="SB", role="shop-boss")
        out = self.hook("PreToolUse", tool_name="Edit", tool_input=WRITE, agent_type="foundry:shop-boss", session_id="SB")
        self.assertIsNone(out)

    # ---- F14: Large Write warning only in foundry sessions ----

    def test_large_write_warning_skips_sessions_outside_foundry(self):
        self.assertIsNone(self.hook("PreToolUse", tool_name="Write", tool_input=BIG, session_id="OTHER"))

    def test_large_write_warning_stays_in_foundry_sessions(self):
        out = self.hook("PreToolUse", tool_name="Write", tool_input=BIG, agent_type="foundry:line-lead", session_id="SL")
        self.assertIn("Large Write (~48 KB)", self.context(out))
        self.assertNotIn("permissionDecision", out["hookSpecificOutput"])

    # ---- F4: recovery brief markers ----

    def test_recovery_brief_marks_each_cut_list(self):
        for i in range(23):
            self.record("event", eid=f"e{i}", unit="alpha", kind="report", summary=f"report {i}")
            self.record("decision.ask", key=f"alpha:q{i}", unit="alpha", question=f"q{i}?")
            self.record("agent.start", agent_id=f"ag{i}", type="foundry:hand", session="SX")
        text = self.context(self.hook("SessionStart", session_id="S1", source="resume", **ORCH))
        self.assertIn("(+3 more: `foundry events pending`)", text)
        self.assertIn("(+3 more: `foundry decision list`)", text)
        self.assertIn("(+3 more: not listed here; treat them as running too)", text)

    def test_recovery_brief_has_no_marker_at_the_limit(self):
        for i in range(20):
            self.record("event", eid=f"e{i}", unit="alpha", kind="report", summary=f"report {i}")
        text = self.context(self.hook("SessionStart", session_id="S1", source="resume", **ORCH))
        self.assertIn("alpha: report 19", text)
        self.assertNotIn("more:", text)

    # ---- F5: handoff markers ----

    def test_handoff_marks_older_steps_and_checkpoints(self):
        for i in range(12):
            self.record("todo", unit="alpha", agent="main", task_id=str(i), subject=f"step {i}", status="completed")
        for i in range(8):
            self.foundry("unit", "checkpoint", "alpha", "--note", f"note {i}")
        _, text = self.foundry("handoff", "show", "alpha")
        self.assertIn("- (+2 more earlier: `foundry unit show alpha`)\n- step 2", text)
        self.assertIn("Checkpoints (newest last):\n- (+2 more earlier: `foundry unit show alpha`)", text)
        self.assertNotIn("step 1\n", text)

    def test_handoff_has_no_marker_at_the_limit(self):
        for i in range(10):
            self.record("todo", unit="alpha", agent="main", task_id=str(i), subject=f"step {i}", status="completed")
        for i in range(6):
            self.foundry("unit", "checkpoint", "alpha", "--note", f"note {i}")
        _, text = self.foundry("handoff", "show", "alpha")
        self.assertIn("step 0", text)
        self.assertIn("note 0", text)
        self.assertNotIn("more earlier", text)


class AssignSkipsAppRequests(t18.ReviewPolicy):
    def test_an_app_review_request_is_not_the_existing_reviewer(self):
        app = {"__typename": "Bot", "login": "example-bot"}
        team = {"__typename": "Team", "name": "Core", "slug": "core"}
        self.github({"alice-gh": 4, "bob-gh": 1, "carol-gh": 0, "dave-gh": 2},
                    writers=("alice-gh", "bob-gh", "dave-gh"), reviewRequests=[app, team])
        _, out = self.foundry("review", "assign", "example-org/gateway#713", "--unit", "docs")
        self.assertNotIn("existing", out)
        self.assertEqual((out["reviewer"], out["assignee"]), ("bob-gh", "bob-gh"))

    def test_a_user_request_next_to_an_app_request_is_kept(self):
        app = {"__typename": "Bot", "login": "example-bot"}
        user = {"__typename": "User", "login": "dave-gh"}
        self.github({x: 0 for x in t18.POOL}, reviewRequests=[app, user])
        _, out = self.foundry("review", "assign", "example-org/gateway#713", "--unit", "docs")
        self.assertEqual((out["existing"], out["assignee_added"]), ("dave-gh", "dave-gh"))


def load_tests(loader, tests, pattern):  # AssignSkipsAppRequests: only its own tests, not the ReviewPolicy ones
    suite = loader.loadTestsFromTestCase(Lifecycle01164)
    suite.addTests(loader.loadTestsFromNames(["test_an_app_review_request_is_not_the_existing_reviewer",
                                              "test_a_user_request_next_to_an_app_request_is_kept"],
                                             AssignSkipsAppRequests))
    return suite


if __name__ == "__main__":
    unittest.main()
