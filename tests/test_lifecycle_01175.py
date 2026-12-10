"""0.1.175: a lead's Claude config dir is recorded at launch and resume ("" = the default dir; no value = unknown, a
record before 0.1.175). Liveness lists `claude agents --all` once per dir: a lead is lost only when its own dir's
listing succeeded without it, and a legacy lead is backfilled from the dir that lists it. Resume, stop and trust run
under the lead's own dir; `foundry up` and the foreman SessionStart warn about CLAUDE_CONFIG_DIR; the agents sweep
removes nothing when one dir's listing fails. Fake claude only."""

import json
import os
import subprocess
import sys

import test_foundry as tf

FAKE = f"{sys.executable} {os.path.join(tf.ROOT, 'tests', 'fake_claude.py')}"


def agent(name, sid, status, **kw):
    return {"name": name, "kind": "bg", "sessionId": sid, "status": status, **kw}


class ConfigDir(tf.Base):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.dir, "home")
        self.a, self.b = os.path.join(self.dir, "cfg-a"), os.path.join(self.dir, "cfg-b")
        for d in (self.home, self.a, self.b):
            os.makedirs(d, exist_ok=True)
            self.write(os.path.join(d, ".claude.json"), {"projects": {}})
        self.repo, origin = os.path.join(self.dir, "repo"), os.path.join(self.dir, "origin.git")
        self.git("init", "-q", "--bare", "-b", "main", origin)
        self.git("init", "-q", "-b", "main", self.repo)
        self.git("-C", self.repo, "commit", "-q", "--allow-empty", "-m", "init")
        self.git("-C", self.repo, "remote", "add", "origin", origin)
        self.git("-C", self.repo, "push", "-q", "origin", "main")
        self.wt_root = os.path.join(self.dir, "wt")
        self.log = os.path.join(self.dir, "claude.jsonl")
        self.env.update({"HOME": self.home, "FOUNDRY_CLAUDE": FAKE, "FAKE_CLAUDE_LOG": self.log,
                         "FAKE_CLAUDE_DATA": os.path.join(self.dir, "claude.json")})
        self.env.pop("FOUNDRY_PLUGIN_DIRS", None)
        self.write(os.path.join(self.dir, "config.json"), {"worktree_root": self.wt_root})
        self.claude({})
        self.foundry("repo", "add", "app", "--path", self.repo)
        for uid in ("alpha", "beta", "gamma"):
            self.foundry("unit", "new", "--id", uid, "--title", uid, "--repo", "app")

    def git(self, *args):
        subprocess.run(["git", *args], env=self.env, check=True, capture_output=True)

    def write(self, path, data):
        with open(path, "w") as f:
            json.dump(data, f)

    def claude(self, data):
        self.write(self.env["FAKE_CLAUDE_DATA"], data)

    def under(self, d):
        if d:
            self.env["CLAUDE_CONFIG_DIR"] = d
        else:
            self.env.pop("CLAUDE_CONFIG_DIR", None)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def bg_calls(self):
        return [c for c in self.calls() if "--bg" in c["argv"]]

    def projects(self, d):
        with open(os.path.join(d, ".claude.json")) as f:
            return json.load(f)["projects"]

    def wt(self, uid):
        return os.path.realpath(os.path.join(self.wt_root, "app", uid))

    @staticmethod
    def settings_env(call):
        argv = call["argv"]
        return json.loads(argv[argv.index("--settings") + 1])["env"]

    def test_launch_records_the_dir_it_ran_under(self):
        self.under("")
        self.claude({"bg_id": "a1"})
        self.foundry("unit", "launch", "alpha")
        self.under(self.a)
        self.claude({"bg_id": "b1"})
        self.foundry("unit", "launch", "beta")
        s = self.snap()["sessions"]
        self.assertEqual((s["lead-alpha"]["config_dir"], s["lead-beta"]["config_dir"]), ("", self.a))
        bg = self.bg_calls()
        self.assertEqual([c["config_dir"] for c in bg], [None, self.a])
        self.assertNotIn("CLAUDE_CONFIG_DIR", self.settings_env(bg[0]))
        self.assertEqual(self.settings_env(bg[1])["CLAUDE_CONFIG_DIR"], self.a)
        # each launch's trust key went into the .claude.json of the dir it runs under
        self.assertIn(self.wt("alpha"), self.projects(self.home))
        self.assertIn(self.wt("beta"), self.projects(self.a))
        self.assertNotIn(self.wt("beta"), self.projects(self.home))

    def test_a_lead_under_another_dir_is_listed_there_not_lost(self):
        self.under(self.a)
        self.claude({"bg_id": "a1"})
        self.foundry("unit", "launch", "alpha")
        self.under("")  # the foreman restarted from a shell without the variable
        self.claude({"agents_by_dir": {self.a: [agent("lead-alpha", "S-a", "busy")]}, "agents": []})
        _, out = self.foundry("unit", "status", "--refresh")
        sess = self.snap()["sessions"]["lead-alpha"]
        self.assertEqual((sess["state"], sess["session_id"]), ("running", "S-a"))
        self.assertNotIn("lost", [c["to"] for c in out["changes"]])
        listed = {c["config_dir"] for c in self.calls() if c["argv"] == ["agents", "--json", "--all"]}
        self.assertLessEqual({None, self.a}, listed)

    def test_a_failed_listing_of_its_dir_changes_nothing(self):
        self.under(self.a)
        self.claude({"bg_id": "a1", "agents": [agent("lead-alpha", "S-a", "busy")]})
        self.foundry("unit", "launch", "alpha")
        self.assertEqual(self.snap()["sessions"]["lead-alpha"]["state"], "running")
        self.under("")
        self.claude({"agents_fail_dirs": [self.a], "agents": []})
        _, out = self.foundry("unit", "status", "--refresh")
        self.assertEqual(out["changes"], [])
        self.assertEqual(self.snap()["sessions"]["lead-alpha"]["state"], "running")
        # its own dir answers again and no longer shows it: lost
        self.claude({"agents": []})
        _, out = self.foundry("unit", "status", "--refresh")
        self.assertEqual([(c["name"], c["to"]) for c in out["changes"]], [("lead-alpha", "lost")])

    def test_a_legacy_lead_is_backfilled_from_the_dir_that_lists_it_or_lost(self):
        self.under(self.a)
        self.claude({"bg_id": "b1"})
        self.foundry("unit", "launch", "beta")  # dir A is known through beta
        self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="x1", cwd=self.dir)
        self.record("session.launch", name="lead-gamma", unit="gamma", role="line-lead", bg_id="x3", cwd=self.dir)
        self.assertIsNone(self.snap()["sessions"]["lead-alpha"].get("config_dir"))
        self.under("")
        self.claude({"agents_by_dir": {self.a: [agent("lead-beta", "S-b", "busy"), agent("lead-alpha", "S-x", "idle")]},
                     "agents": []})
        self.foundry("unit", "status", "--refresh")
        s = self.snap()["sessions"]
        self.assertEqual((s["lead-alpha"]["state"], s["lead-alpha"]["config_dir"]), ("idle", self.a))
        self.assertEqual((s["lead-gamma"]["state"], s["lead-gamma"].get("config_dir")), ("lost", None))
        self.assertEqual(s["lead-beta"]["state"], "running")

    def test_a_legacy_lead_is_left_alone_while_a_listing_fails(self):
        self.under(self.a)
        self.claude({"bg_id": "b1"})
        self.foundry("unit", "launch", "beta")
        self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="x1", cwd=self.dir)
        self.under("")
        self.claude({"agents_fail_dirs": [self.a], "agents": []})
        self.foundry("unit", "status", "--refresh")
        self.assertEqual(self.snap()["sessions"]["lead-alpha"]["state"], "launching")

    def test_a_legacy_lead_is_found_in_a_dir_foundry_wrote_trust_into(self):
        self.record("session.launch", name="lead-alpha", unit="alpha", role="line-lead", bg_id="x1", cwd=self.dir)
        self.record("trust.register", unit="alpha", path=self.wt("alpha"), file=os.path.join(self.a, ".claude.json"))
        self.under("")
        self.claude({"agents_by_dir": {self.a: [agent("lead-alpha", "S-x", "idle")]}, "agents": []})
        self.foundry("unit", "status", "--refresh")
        sess = self.snap()["sessions"]["lead-alpha"]
        self.assertEqual((sess["state"], sess["config_dir"]), ("idle", self.a))

    def test_stop_and_resume_run_under_the_leads_dir(self):
        self.under(self.a)
        self.claude({"bg_id": "a1", "agents": [agent("lead-alpha", "S-alpha", "busy")]})
        self.foundry("unit", "launch", "alpha")
        self.under(self.b)  # a foreman under another dir
        n = len(self.calls())
        self.foundry("unit", "stop", "alpha")
        (stop,) = self.calls()[n:]
        self.assertEqual((stop["argv"], stop["config_dir"]), (["stop", "a1"], self.a))
        self.write(os.path.join(self.a, ".claude.json"), {"projects": {}})  # the launch's trust key is gone since
        self.claude({"bg_id": "a2", "agents_by_dir": {self.a: [agent("lead-alpha", "S-copy", "busy")]}, "agents": []})
        n = len(self.calls())
        self.foundry("unit", "resume", "alpha")
        calls = self.calls()[n:]
        self.assertTrue(calls)
        self.assertEqual({c["config_dir"] for c in calls}, {self.a})
        bg = [c for c in calls if "--bg" in c["argv"]][-1]
        self.assertEqual(bg["argv"][:3], ["--bg", "--resume", "S-alpha"])
        self.assertEqual(self.settings_env(bg)["CLAUDE_CONFIG_DIR"], self.a)
        self.assertTrue(self.projects(self.a)[self.wt("alpha")]["hasTrustDialogAccepted"])
        self.assertEqual(self.projects(self.b), {})
        sess = self.snap()["sessions"]["lead-alpha"]
        self.assertEqual((sess["config_dir"], sess["session_id"], sess["bg_id"]), (self.a, "S-copy", "a2"))

    def test_up_and_the_foreman_session_start_warn(self):
        self.under(self.a)
        _, plan = self.foundry("up")
        self.assertTrue(any("CLAUDE_CONFIG_DIR" in w and self.a in w for w in plan["config_dir_warnings"]))
        ctx = self.hook("SessionStart", session_id="S9", source="startup", **tf.ORCH)
        self.assertIn("[foundry] CLAUDE_CONFIG_DIR", ctx["hookSpecificOutput"]["additionalContext"])
        self.assertIn("unset CLAUDE_CONFIG_DIR", ctx["hookSpecificOutput"]["additionalContext"])
        self.claude({"bg_id": "a1", "agents_by_dir": {self.a: [agent("lead-alpha", "S-a", "busy")]}, "agents": []})
        self.foundry("unit", "launch", "alpha")
        self.under("")  # no variable, but a live lead runs under A
        _, plan = self.foundry("up")
        (w,) = plan["config_dir_warnings"]
        self.assertIn(self.a, w)
        self.assertNotIn("unset CLAUDE_CONFIG_DIR", w)
        ctx = self.hook("SessionStart", session_id="S10", source="startup", **tf.ORCH)
        self.assertIn(self.a, ctx["hookSpecificOutput"]["additionalContext"])
        self.foundry("unit", "stop", "alpha")
        _, plan = self.foundry("up")
        self.assertNotIn("config_dir_warnings", plan)

    def test_the_foreman_records_its_dir(self):
        self.under(self.b)
        self.hook("SessionStart", session_id="S9", source="startup", **tf.ORCH)
        self.assertEqual(self.snap()["foreman_current"]["config_dir"], self.b)

    def test_the_foreman_start_line_unsets_the_variable_instead_of_carrying_it(self):
        self.env.pop("CLAUDECODE", None)
        self.env.pop("FOUNDRY_ROLE", None)
        self.under(self.a)
        r = subprocess.run([sys.executable, os.path.join(tf.SCRIPTS, "foundry.py"), "foreman", "line"], env=self.env,
                           capture_output=True, text=True)
        line = r.stdout.strip()
        self.assertIn(" && unset CLAUDE_CONFIG_DIR && claude --bg -n foreman ", line)
        self.assertNotIn(self.a, line)
        settings = json.loads(line.split("--settings '", 1)[1].rsplit("'", 1)[0])
        self.assertEqual(settings["env"], {"FOUNDRY_ROLE": "foreman"})
        self.claude({"bg_id": "fm1", "agents": []})
        _, out = self.foundry("foreman", "start")
        self.assertEqual(out["attach"], "unset CLAUDE_CONFIG_DIR && claude attach fm1")
        (bg,) = self.bg_calls()
        self.assertIsNone(bg["config_dir"])  # started under the default dir, as the line says
        self.under("")
        r = subprocess.run([sys.executable, os.path.join(tf.SCRIPTS, "foundry.py"), "foreman", "line"], env=self.env,
                           capture_output=True, text=True)
        self.assertNotIn("CLAUDE_CONFIG_DIR", r.stdout)

    def test_sweep_refuses_when_one_dir_cannot_be_listed(self):
        self.under(self.a)
        self.claude({"bg_id": "a1"})
        self.foundry("unit", "launch", "alpha")
        self.foundry("unit", "status", "alpha", "done")
        self.under("")
        self.claude({"agents_fail_dirs": [self.a], "agents": []})
        _, out = self.foundry("sweep", "agents")
        self.assertIn("nothing removed", out["error"])
        self.assertIn(self.a, out["error"])
        self.claude({"agents_by_dir": {self.a: [agent("lead-alpha", "S-a", "done", id="a1", startedAt=1000)]},
                     "agents": []})
        _, out = self.foundry("sweep", "agents")
        self.assertEqual([r["id"] for r in out["removed"]], ["a1"])
        (rm,) = [c for c in self.calls() if c["argv"][:1] == ["rm"]]
        self.assertEqual((rm["argv"], rm["config_dir"]), (["rm", "a1"], self.a))


if __name__ == "__main__":
    import unittest
    unittest.main()
