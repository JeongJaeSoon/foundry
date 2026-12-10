"""0.1.173: no foundry-side allowlist on which tools or MCP servers a role may use (owner order 2026-12-10). Agents
carry no `tools:` list, the MCP-name mapping is gone (`foundry mcp`, the board-pane agent re-registration, the
launch `--agents` flag), the lead ask rules name no MCP tool, and the approver has no "MCP write" owner rule: an MCP
call is allowed at tier 0 in every foundry session unless an owner-only rule (production, secrets, settings,
payments, state dir) matches it first. Guards on what a call does stay: the Slack footer, quiet hours, dedup, the
Slack-API curl deny, the plan-mode Slack deny, the sweeper-judge Bash guard and the spawn/launch/message topology."""

import os
import sys
import unittest

import test_foundry as tf
import test_launcher as tl

sys.path.insert(0, tf.SCRIPTS)
import approve  # noqa: E402
import foundrylib as cl  # noqa: E402
import roles  # noqa: E402

ROOT = os.path.dirname(tf.SCRIPTS)
SEND = "mcp__plugin_gw_gw-slack__slack_send_message"
SCHED = "mcp__plugin_gw_gw-slack__slack_schedule_message"
CONFLUENCE = "mcp__plugin_gw_gw-atlassian__updateConfluencePage"
JIRA = "mcp__plugin_gw_gw-atlassian__createJiraIssue"
DISPATCHER = {"agent_type": "foundry:dispatcher", "agent_id": "D1"}  # a subagent inside the foreman session (S1)
JUDGE = {"agent_type": "foundry:sweeper-judge", "agent_id": "J1"}
MSG = {"channel_id": "C1", "message": "<@U1> please review https://github.com/example-org/webapp/pull/7"}


def frontmatter(path):
    """The keys of the YAML block between the first two `---` lines (flat `key: value` lines)."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().split("\n")
    assert lines[0] == "---", path
    end = lines.index("---", 1)
    return dict(ln.split(":", 1) for ln in lines[1:end] if ln and not ln.startswith((" ", "\t")))


class NoToolAllowlists(unittest.TestCase):
    def agents(self):
        d = os.path.join(ROOT, "agents")
        return {n[:-3]: frontmatter(os.path.join(d, n)) for n in sorted(os.listdir(d)) if n.endswith(".md")}

    def test_no_agent_has_a_tools_key(self):
        agents = self.agents()
        self.assertIn("foreman", agents)
        self.assertEqual([n for n, meta in agents.items() if "tools" in meta], [])

    def test_hands_still_cannot_spawn(self):
        agents = self.agents()
        for hand in ("hand", "hand-light", "hand-heavy"):
            self.assertEqual(agents[hand].get("disallowedTools", "").strip(), "Agent", hand)

    def test_the_mapping_chain_is_gone(self):
        self.assertFalse(os.path.exists(os.path.join(tf.SCRIPTS, "mcpmap.py")))
        self.assertFalse(os.path.exists(os.path.join(ROOT, "hooks", "agents.ts")))
        self.assertNotIn("mcpmap", cl.MODULES)
        hits = []
        for top in ("scripts", "hooks"):
            for d, _, files in os.walk(os.path.join(ROOT, top)):
                for n in files:
                    if n.endswith((".py", ".ts", ".tsx", ".sh", ".json")):
                        with open(os.path.join(d, n), encoding="utf-8") as f:
                            text = f.read()
                        hits += [f"{n}: {w}" for w in ("mcpmap", "registerMappedAgents", "approval_mcp_allow",
                                                       "mcp-not-allowlisted", "mapped_agent(") if w in text]
        self.assertEqual(hits, [])

    def test_lead_ask_rules_name_no_mcp_tool(self):
        rules = cl.load_config()["lead_ask_rules"]
        self.assertEqual([r for r in rules if r.startswith("mcp__")], [])
        for kept in ("Bash(gh pr merge:*)", "Bash(kubectl:*)", "Edit(~/.claude/**)", "Read(~/.ssh/**)",
                     "Write(~/.local/state/foundry/**)"):
            self.assertIn(kept, rules)

    def test_no_launch_line_passes_agents(self):
        import firstrun
        import launcher
        cfg = cl.load_config()
        self.assertNotIn("--agents", launcher.launch_argv(cfg, "lead-x", "foundry:line-lead", "opus", "medium", "x", 5))
        self.assertNotIn("--agents", firstrun.foreman_command(cfg))
        self.assertNotIn("--agents", firstrun.foreman_argv(cfg)[1])
        self.assertIn("--agent foundry:foreman --model opus", firstrun.foreman_command(cfg))


class ApproverRules(unittest.TestCase):
    CTX = {"worktree": "/nonexistent/wt", "cfg": {}}

    def test_an_mcp_write_is_no_owner_act(self):
        for tool, ti in ((SEND, MSG), (SCHED, dict(MSG, post_at="1795480200")),
                         (CONFLUENCE, {"pageId": "1", "title": "Design", "body": "new section"}),
                         (JIRA, {"projectKey": "EX", "summary": "follow-up"})):
            action, reason = approve.classify(tool, ti, self.CTX)
            self.assertEqual(action, "allow", (tool, reason))
            self.assertIn("no foundry-side MCP restriction", reason)

    def test_owner_only_rules_still_win_over_the_mcp_allow(self):
        for tool, ti in ((CONFLUENCE, {"body": "copy ~/.ssh/id_ed25519 here"}),
                         (SEND, dict(MSG, message="the .env file says")),
                         (JIRA, {"summary": "deploy via cluster-ops/prod"})):
            self.assertEqual(approve.classify(tool, ti, self.CTX)[0], "owner", (tool, ti))
        for tool, ti in (("Bash", {"command": "kubectl apply -f x.yaml --context prod"}),
                         ("Bash", {"command": "cat ~/.aws/credentials"}), ("Bash", {"command": "gh auth token"})):
            self.assertEqual(approve.classify(tool, ti, self.CTX)[0], "owner", ti)

    def test_a_config_deny_still_beats_the_mcp_allow(self):
        ctx = {**self.CTX, "cfg": {"approval_rules": [{"tool": "mcp__.*slack.*", "action": "deny"}]}}
        self.assertEqual(approve.classify(SEND, MSG, ctx)[0], "deny")


class McpPermissionPerRole(tf.Base):
    """PermissionRequest end to end: an MCP write is answered at tier 0 for the lead, the shop-boss, the foreman and
    a dispatcher inside the foreman session; nothing is queued for anyone."""

    def setUp(self):
        super().setUp()
        self.wt = os.path.join(self.dir, "wt-alpha")
        os.makedirs(self.wt)
        for uid in ("alpha", "beta"):
            self.foundry("unit", "new", "--id", uid, "--title", uid)
        self.record("unit.worktree", id="alpha", repo="r", path=self.wt, branch="b")
        self.start_lead("alpha")
        self.start_lead("beta", sid="SM", role="shop-boss")

    def test_every_role_gets_tier_0(self):
        for who in (tf.LEAD, tf.MGR, tf.ORCH, DISPATCHER):
            for tool, ti in ((SEND, MSG), (CONFLUENCE, {"pageId": "1", "body": "x"})):
                out = self.hook("PermissionRequest", tool_name=tool, tool_input=ti, cwd=self.wt, **who)
                self.assertEqual(out["hookSpecificOutput"]["decision"], {"behavior": "allow"}, (who, tool))
        self.assertEqual(self.snap()["approvals"], {})


class GuardsThatStay(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha")

    def pre(self, tool, ti, raw=False, **who):
        return self.hook("PreToolUse", raw=raw, tool_name=tool, tool_input=ti, **(who or tf.LEAD))

    def reason(self, out):
        self.assertTrue(self.denied(out), out)
        return out["hookSpecificOutput"]["permissionDecisionReason"]

    def test_the_footer_is_appended_to_a_top_level_send(self):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            f.write('{"slack": {"footer": "-- test footer"}}')
        out = self.pre(SEND, {"channel_id": "C9", "message": "hello"}, raw=True)
        self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["message"], "hello\n\n-- test footer")

    def test_quiet_hours_and_dedup_still_deny(self):
        self.env["FOUNDRY_NOW"] = "2026-11-18T22:30:00+09:00"
        self.assertIn("quiet", self.reason(self.pre(SEND, MSG)))
        self.env["FOUNDRY_NOW"] = "2026-11-18T10:00:00+09:00"
        self.assertFalse(self.denied(self.pre(SEND, MSG)))
        self.hook("PostToolUse", tool_name=SEND, tool_input=MSG, tool_response={"ok": True}, **tf.LEAD)
        self.assertIn("Duplicate", self.reason(self.pre(SEND, MSG)))

    def test_slack_api_curl_is_denied(self):
        cmd = "curl -X POST https://slack.com/api/chat.postMessage -d text=hi"
        self.assertIn("Slack MCP send tool", self.reason(self.pre("Bash", {"command": cmd})))

    def test_plan_mode_denies_a_slack_send(self):
        self.record("unit.mode", id="alpha", mode="plan")
        self.assertIn("plan mode", self.reason(self.pre(SEND, MSG)))

    def test_the_sweeper_judge_bash_guard(self):
        self.assertIn("sweeper judge", self.reason(self.pre("Bash", {"command": "ls -la /a"}, **JUDGE)))

    def test_topology_rules(self):
        self.assertFalse(roles.spawn_decision(roles.FOREMAN, "foundry:hand")[0])
        self.assertFalse(roles.spawn_decision(roles.FOREMAN, "foundry:line-lead")[0])
        self.assertTrue(roles.spawn_decision(roles.LEAD, "foundry:hand")[0])
        self.assertFalse(roles.spawn_decision(roles.HAND, "foundry:hand")[0])
        self.assertFalse(roles.spawn_decision(roles.STAFF, "foundry:hand")[0])
        self.assertFalse(roles.launch_decision(roles.LEAD)[0])
        self.assertTrue(roles.launch_decision(roles.FOREMAN)[0])
        self.assertFalse(roles.message_decision(roles.FOREMAN, "foundry:hand")[0])


class ResumeInPlace(tl.Launcher):
    def started(self, old=False):
        self.claude({"bg_id": "a1", "agents": [{"name": "lead-alpha", "kind": "bg", "sessionId": "S-alpha", "status": "busy"}]})
        self.foundry("unit", "launch", "alpha")
        if old:  # what a pre-0.1.173 launch recorded: no tools_inherited (its flags may carry --agents with tools)
            self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="a1",
                        cwd=self.snap()["sessions"]["lead-alpha"]["cwd"], model="opus", resume=True,
                        session_id="S-alpha", agents=True)
        self.foundry("unit", "stop", "alpha")
        # an in-place resume comes back under the old id (a1); a copy gets a new one (a2)
        self.claude({"bg_id": "a2" if old else "a1",
                     "agents": [{"id": "a1", "name": "lead-alpha", "sessionId": "S-alpha", "state": "done"}]})

    def test_a_lead_launched_now_resumes_in_place(self):
        self.started()
        self.assertTrue(self.snap()["sessions"]["lead-alpha"]["tools_inherited"])
        _, out = self.foundry("unit", "resume", "alpha")
        self.assertTrue(out["in_place"])
        self.assertFalse(any("--agents" in c["argv"] for c in self.bg_calls()))

    def test_a_pre_01173_lead_resumes_as_a_copy_on_the_plugin_agent_file(self):
        self.started(old=True)
        _, out = self.foundry("unit", "resume", "alpha")
        self.assertNotIn("in_place", out)
        argv = self.bg_calls()[-1]["argv"]
        self.assertEqual(argv[:3], ["--bg", "--resume", "S-alpha"])
        self.assertNotIn("--agents", argv)
        self.assertEqual(argv[argv.index("--agent") + 1], "foundry:line-lead")
        self.assertTrue(self.snap()["sessions"]["lead-alpha"]["tools_inherited"])


def load_tests(loader, tests, pattern):
    # Only this file's classes and methods: test_launcher's own tests are not run again through ResumeInPlace.
    classes = (NoToolAllowlists, ApproverRules, McpPermissionPerRole, GuardsThatStay, ResumeInPlace)
    return unittest.TestSuite(c(n) for c in classes for n in sorted(vars(c)) if n.startswith("test_"))
