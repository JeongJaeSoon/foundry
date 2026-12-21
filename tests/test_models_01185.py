"""0.1.185: one model table (defaults/models.json) routes every spawn, and the PreToolUse hook enforces
"one ticket, one worker" (#24)."""

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from test_foundry import LEAD, ROOT, SCRIPTS, Base

sys.path.insert(0, SCRIPTS)
import foundrylib  # noqa: E402
import hands  # noqa: E402
import models  # noqa: E402


class TableMatchesTheTree(unittest.TestCase):
    """The table is the one source: frontmatter and config defaults must say the same."""

    def test_role_frontmatter_matches_the_table(self):
        for agent, row in models.table()["roles"].items():
            self.assertEqual(hands.agent_frontmatter(agent), row, agent)

    def test_each_hand_agent_runs_its_home_kind(self):
        t = models.table()
        for agent, kind in t["default_kind"].items():
            if agent.startswith("foundry:"):
                row = t["kinds"][kind]
                self.assertEqual(row["agent"], agent, kind)
                self.assertEqual(hands.agent_frontmatter(agent), {"model": row["model"], "effort": row["effort"]}, agent)

    def test_every_kind_names_an_existing_agent(self):
        for kind, row in models.table()["kinds"].items():
            self.assertTrue(os.path.exists(os.path.join(ROOT, "agents", row["agent"].split(":", 1)[1] + ".md")), kind)

    def test_config_defaults_match_the_table(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": d}):
            cfg = foundrylib.load_config()
        r = models.table()["roles"]
        self.assertEqual((cfg["lead_model"], cfg["lead_effort"]), tuple(r["foundry:line-lead"].values()))
        self.assertEqual((cfg["boss_model"], cfg["boss_effort"]), tuple(r["foundry:shop-boss"].values()))
        self.assertEqual(cfg["foreman_effort"], r["foundry:foreman"]["effort"])


class Routing(Base):
    def agent(self, target, prompt="do it", tid="t1", effort=None, model=None, **caller):
        ti = {"subagent_type": target, "prompt": prompt, "description": "x"}
        if effort:
            ti["effort"] = effort
        if model:
            ti["model"] = model
        return self.hook("PreToolUse", raw=True, tool_name="Agent", tool_use_id=tid, tool_input=ti, **caller)

    def routed(self, out):
        upd = ((out or {}).get("hookSpecificOutput") or {}).get("updatedInput") or {}
        return upd.get("model"), upd.get("effort")

    def setUp(self):
        super().setUp()
        self.start_lead("alpha")

    def test_kind_line_picks_model_and_effort(self):
        self.assertEqual(self.routed(self.agent("foundry:hand", "UNIT: alpha\nKIND: lookup\nfind x", **LEAD)),
                         ("haiku", "low"))
        self.assertEqual(self.routed(self.agent("foundry:hand", "KIND: verify-sec\nPR: o/r#1\nx", tid="t2", **LEAD)),
                         ("opus", "medium"))

    def test_no_kind_follows_the_agent(self):
        self.assertEqual(self.routed(self.agent("Explore", **LEAD)), ("haiku", "low"))
        self.assertEqual(self.routed(self.agent("general-purpose", tid="t2", model="opus", **LEAD)), ("sonnet", "medium"))
        self.assertEqual(self.routed(self.agent("foundry:hand-heavy", tid="t3", **LEAD)), ("opus", "medium"))
        self.assertEqual(self.routed(self.agent("foundry:advisor", tid="t4", **LEAD)), ("fable", "high"))

    def test_effort_is_corrected_except_the_escalation_step(self):
        self.assertEqual(self.routed(self.agent("foundry:hand", "KIND: docs\nx", effort="high", **LEAD)),
                         ("sonnet", "high"))
        self.assertEqual(self.routed(self.agent("foundry:hand", "KIND: docs\ny", tid="t2", effort="max", **LEAD)),
                         ("sonnet", "medium"))
        self.assertEqual(self.routed(self.agent("Explore", tid="t3", effort="high", **LEAD)), ("haiku", "low"))

    def test_unknown_kind_is_refused_with_the_list(self):
        out = self.agent("foundry:hand", "KIND: frobnicate\nx", **LEAD)
        self.assertTrue(self.denied(out))
        self.assertIn("lookup", out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_foreman_staff_take_their_role_row(self):
        self.assertEqual(self.routed(self.agent("foundry:sweeper-judge", session_id="S1", agent_type="foundry:foreman")),
                         ("haiku", "low"))
        self.assertEqual(self.routed(self.agent("foundry:dispatcher", tid="t2", session_id="S1",
                                                agent_type="foundry:foreman")), ("sonnet", "medium"))

    def test_outside_sessions_are_left_alone(self):
        self.assertIsNone(self.agent("general-purpose", model="opus", session_id="OTHER"))

    def test_kind_reaches_the_agent_record_and_the_mod(self):
        self.agent("foundry:hand-light", "KIND: impl\nUNIT: alpha\nx", tid="t7", **LEAD)
        _, out = self.foundry("spawn-check", "--json", json.dumps(
            {"subagentType": "foundry:hand-light", "model": "haiku", "tool_use_id": "t7", "session_id": "SL"}))
        self.assertEqual(out["model"], "sonnet")
        self.hook("SubagentStart", session_id="SL", agent_id="H1", agent_type="foundry:hand-light")
        a = self.snap()["agents"]["H1"]
        self.assertEqual((a["kind"], a["unit"]), ("impl", "alpha"))
        self.assertTrue(a["phash"])


class OneTicketOneWorker(Routing):
    IMPL = "UNIT: alpha\nKIND: impl\nbuild the parser"

    def setUp(self):
        Base.setUp(self)
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha")

    def first_impl(self, agent_id="H1"):
        self.assertFalse(self.denied(self.agent("foundry:hand", self.IMPL, tid="t1", name="impl", **LEAD)))
        self.hook("SubagentStart", session_id="SL", agent_id=agent_id, agent_type="foundry:hand")

    def reason(self, out):
        self.assertTrue(self.denied(out), out)
        return out["hookSpecificOutput"]["permissionDecisionReason"]

    def at(self, ts):
        self.env["FOUNDRY_NOW"] = ts

    def test_second_impl_within_a_day_is_refused(self):
        self.first_impl()
        self.assertIn("one ticket, one worker",
                      self.reason(self.agent("foundry:hand", "UNIT: alpha\nKIND: impl\nother", tid="t2", **LEAD)))

    def test_parallel_second_impl_is_refused_before_either_starts(self):
        self.agent("foundry:hand", self.IMPL, tid="t1", **LEAD)
        self.assertTrue(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: impl\nB", tid="t2", **LEAD)))

    def test_second_impl_passes_with_escalation_or_as_a_retry(self):
        self.first_impl()
        esc = "UNIT: alpha\nKIND: impl\nESCALATION: sonnet high failed twice; respecced\nnew spec"
        self.assertFalse(self.denied(self.agent("foundry:hand", esc, tid="t2", **LEAD)))
        self.assertFalse(self.denied(self.agent("foundry:hand", self.IMPL, tid="t3", **LEAD)))  # same prompt: retry

    def test_empty_escalation_line_does_not_count(self):
        self.first_impl()
        self.assertTrue(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: impl\nESCALATION:\nx", tid="t2", **LEAD)))

    def test_after_a_day_only_an_open_pr_keeps_the_block(self):
        self.first_impl()
        self.at("2026-11-19T11:00:00+09:00")
        self.assertFalse(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: impl\nB", tid="t2", **LEAD)))
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="OPEN", ci="success")
        self.at("2026-11-21T11:00:00+09:00")
        self.assertTrue(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: impl\nC", tid="t3", **LEAD)))

    def test_new_fix_while_the_implementer_can_be_messaged_is_refused(self):
        self.first_impl()
        self.hook("SubagentStop", session_id="SL", agent_id="H1", agent_type="foundry:hand")
        fix = "UNIT: alpha\nKIND: fix\naddress the review"
        self.assertIn("SendMessage", self.reason(self.agent("foundry:hand", fix, tid="t2", **LEAD)))
        self.assertFalse(self.denied(self.agent("foundry:hand", fix.replace("fix\n", "fix\nESCALATION: wrong approach\n"),
                                                tid="t3", **LEAD)))

    def test_fix_passes_when_the_implementer_is_out_of_reach(self):
        self.first_impl()
        self.start_lead("alpha", sid="SL2", source="resume")  # a fresh lead session cannot message H1
        out = self.agent("foundry:hand", "UNIT: alpha\nKIND: fix\nx", tid="t2", agent_type="foundry:line-lead",
                         session_id="SL2")
        self.assertFalse(self.denied(out))

    def test_verify_needs_a_pr_line_and_green_ci(self):
        self.assertIn("PR: owner/repo#n", self.reason(self.agent("foundry:hand", "UNIT: alpha\nKIND: verify\nx", **LEAD)))
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="OPEN", ci="failure")
        self.assertIn("red", self.reason(self.agent("foundry:hand", "UNIT: alpha\nKIND: verify-sec\nPR: o/r#5\nx",
                                                    tid="t2", **LEAD)))
        self.record("pr.state", unit="alpha", repo="o/r", number=5, state="OPEN", ci="review_gate")
        self.assertFalse(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: verify\nPR: o/r#5\nx", tid="t3", **LEAD)))

    def test_unrecorded_pr_passes_and_is_logged(self):
        self.assertFalse(self.denied(self.agent("foundry:hand", "UNIT: alpha\nKIND: verify\nPR: o/r#9\nx", **LEAD)))
        with open(os.path.join(self.dir, "enforce.log")) as f:
            self.assertIn("ci=unrecorded", f.read().splitlines()[-1])

    def test_lookup_failure_passes_and_is_logged(self):
        sys.path.insert(0, SCRIPTS)
        import hook
        hook._EMITTED.clear()
        inp = {"session_id": "SL", "agent_type": "foundry:line-lead", "tool_name": "Agent", "tool_use_id": "t5",
               "tool_input": {"subagent_type": "foundry:hand", "prompt": self.IMPL}}
        with mock.patch.dict(os.environ, {"FOUNDRY_STATE_DIR": self.dir, "FOUNDRY_ROLE": "line-lead"}), \
                mock.patch.object(models, "table", side_effect=OSError("table gone")):
            hook.pre_tool_use(inp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                hook.flush()
        self.assertNotIn("deny", buf.getvalue())
        with open(os.path.join(self.dir, "enforce.log")) as f:
            self.assertIn("model route failed, passed: table gone", f.read().splitlines()[-1])

    def test_a_resumed_hand_is_never_checked(self):
        self.first_impl()
        _, out = self.foundry("spawn-check", "--json", json.dumps(
            {"subagentType": "foundry:hand", "tool_use_id": "t9", "session_id": "SL", "resume": "H1", "prompt": "fix it"}))
        self.assertNotIn("deny", out)
