"""0.1.193: the foreman's question dialog (AskUserQuestion) is the owner's to answer in the session. The PermissionRequest
hook writes no decision for it (one would close the dialog) and records no request. Every other foreman request, and a
lead's question, go the way they did."""

import time
import unittest

import test_approve as ta

ASK = {"questions": [{"question": "Ship the sample app?", "header": "Ship", "multiSelect": False,
                      "options": [{"label": "yes", "description": "now"}, {"label": "no", "description": "later"}]}]}


class Dialog(ta.Approver):
    def test_a_foreman_dialog_is_left_alone(self):
        t = time.time()
        # A question that names an owner-only subject is still a question.
        prod = {"questions": [{"question": "Use the billing token in .env ?", "header": "x", "options": []}]}
        for ti in (ASK, prod):
            self.assertIsNone(self.perm("AskUserQuestion", ti, who=ta.ORCH))
        self.assertLess(time.time() - t, 5)  # approval_wait_seconds is 6: nothing waited
        self.assertEqual(self.snap()["approvals"], {})
        self.assertFalse([e for e in self.snap()["events"] if e["kind"] == "approval"])
        self.assertEqual(self.log_lines()[-1]["decision"], "dialog")

    def test_an_owner_deny_rule_still_wins(self):
        self.config(approval_rules=[{"tool": "AskUserQuestion", "action": "deny"}])
        self.assertEqual(self.decision(self.perm("AskUserQuestion", ASK, who=ta.ORCH))["behavior"], "deny")

    def test_a_real_foreman_request_is_still_tier_3(self):
        self.config(approval_wait_seconds=1)
        out = self.perm("Bash", {"command": "terraform apply"}, who=ta.ORCH)
        self.assertIn("denied and queued", self.decision(out)["message"])
        (a,) = self.snap()["approvals"].values()
        self.assertEqual((a["tier"], a["tool"], bool(a["gave_up"])), (3, "Bash", True))

    def test_a_lead_question_is_still_held_denied_and_queued(self):
        self.config(approval_wait_seconds=1)
        out = self.perm("AskUserQuestion", ASK)
        self.assertIn("denied and queued", self.decision(out)["message"])
        (a,) = self.snap()["approvals"].values()
        self.assertEqual((a["tier"], a["unit"], bool(a["gave_up"])), (2, "alpha", True))

    def test_a_subagent_of_the_foreman_session_gets_no_exemption(self):
        self.config(approval_wait_seconds=1)
        self.hook("SessionStart", source="startup", **ta.ORCH)
        out = self.perm("AskUserQuestion", ASK, who={**ta.ORCH, "agent_type": "foundry:dispatcher", "agent_id": "D1"})
        self.assertEqual(self.decision(out)["behavior"], "deny")
        self.assertEqual([a["tier"] for a in self.snap()["approvals"].values()], [3])


def load_tests(loader, tests, pattern):
    """Only this file's own tests: Approver's run once, in test_approve."""
    return unittest.TestSuite(Dialog(n) for n in sorted(vars(Dialog)) if n.startswith("test_"))


if __name__ == "__main__":
    unittest.main()
