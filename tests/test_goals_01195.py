"""0.1.195: one unit per goal (finish lines, several repos and PRs under one lead) and the weekly maintenance units."""

import json
import os
import subprocess
import sys
import unittest

import test_graph
import test_launcher
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import foundrylib as cl  # noqa: E402
import gitpolicy  # noqa: E402
import graph  # noqa: E402
import maintenance  # noqa: E402
import prefs  # noqa: E402
import watchers  # noqa: E402

LEAD = {"FOUNDRY_ROLE": "line-lead", "FOUNDRY_UNIT": "g"}


class Goal(test_graph.GraphBase):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "g", "--title", "SSO", "--repo", "r1", "--goal", "everyone signs in with SSO",
                     "--finish", "login works on dev", "--finish", "old login removed")

    def merged(self, repo, n):
        self.record("pr.opened", unit="g", repo=repo, number=n, branch=f"b{n}")
        self.record("pr.merged", unit="g", repo=repo, number=n)

    def test_done_waits_for_every_finish_line_and_the_usual_evidence(self):
        self.merged("example-org/app", 1)
        self.merged("example-org/gateway", 2)
        rc, _, err = self.run_f("unit", "status", "g", "done", env=LEAD)
        self.assertEqual(rc, 2)
        self.assertIn("1. login works on dev; 2. old login removed", err)
        self.assertEqual(self.run_f("unit", "goal", "g", "--met", "1", env=LEAD)[0], 2)  # no evidence
        for n in "12":
            self.assertEqual(self.run_f("unit", "goal", "g", "--met", n, "--evidence", "ran it", env=LEAD)[0], 0)
        self.assertEqual(self.run_f("unit", "goal", "g", "--met", "3", "--evidence", "x", env=LEAD)[0], 2)
        self.record("pr.opened", unit="g", repo="example-org/app", number=3, branch="b3")
        rc, _, err = self.run_f("unit", "status", "g", "done", env=LEAD)
        self.assertEqual(rc, 2)  # a PR is still open: finish lines never replace the gate
        self.assertIn("done needs evidence foundry records itself", err)
        self.record("pr.merged", unit="g", repo="example-org/app", number=3)
        self.assertEqual(self.run_f("unit", "status", "g", "done", env=LEAD)[0], 0)

    def test_a_lead_adds_finish_lines_but_never_drops_one(self):
        self.assertEqual(self.run_f("unit", "goal", "g", "--finish", "only this", env=LEAD)[0], 2)
        self.foundry("unit", "goal", "g", "--met", "1", "--evidence", "ok")
        self.assertEqual(self.run_f("unit", "goal", "g", "--finish", "login works on dev", "--finish", "old login removed",
                                    "--finish", "docs", env=LEAD)[0], 0)
        fin = self.unit("g")["goal"]["finish"]
        self.assertEqual([bool(f["met"]) for f in fin], [True, False, False])
        self.assertEqual(self.run_f("unit", "goal", "g", "--text", "x", env={**LEAD, "FOUNDRY_UNIT": "other"})[0], 2)

    def test_the_board_and_the_handoff_show_the_goal_with_its_prs(self):
        self.merged("example-org/app", 1)
        self.record("pr.opened", unit="g", repo="example-org/gateway", number=2, branch="b2")
        self.foundry("unit", "goal", "g", "--met", "1", "--evidence", "ok")
        _, m = self.foundry("board", "--format", "json")
        row = next(r for s in m["sections"] for r in s["rows"] if r["id"] == "g")
        self.assertEqual((row["goal"]["done"], row["goal"]["total"], row["goal"]["prs"], row["goal"]["merged"]), (1, 2, 2, 1))
        self.assertEqual(row["goal"]["repos"], ["example-org/app", "example-org/gateway"])
        for view in ("status", "project"):
            self.assertIn("목표 1/2 · PR 1/2 머지", self.foundry("board", "--view", view)[1])
        with open(self.foundry("board", "--format", "html")[1].strip()) as f:
            self.assertIn("old login removed", f.read())
        text = self.foundry("handoff", "show", "g")[1]
        self.assertIn("1. [x] login works on dev", text)
        self.assertIn("2. [ ] old login removed", text)

    def test_a_unit_without_a_goal_is_as_before(self):
        self.new("plain")
        _, m = self.foundry("board", "--format", "json")
        row = next(r for s in m["sections"] for r in s["rows"] if r["id"] == "plain")
        self.assertIsNone(row["goal"])
        self.assertNotIn("Finish lines", self.foundry("handoff", "show", "plain")[1])


class Worktrees(test_launcher.Launcher):
    for _name in [n for n in dir(test_launcher.Launcher) if n.startswith("test_")]:
        locals()[_name] = None  # the harness only

    def add(self, *args, ok=(0,)):
        return self.foundry("unit", "worktree", "alpha", "--repo", "app", *args, ok=ok)[1]

    def test_more_checkouts_belong_to_the_unit(self):
        self.foundry("unit", "launch", "alpha")
        wt = self.add("--name", "second")["worktree"]
        self.assertTrue(os.path.isdir(wt["path"]))
        self.assertEqual(self.git("-C", wt["path"], "rev-parse", "--abbrev-ref", "HEAD"), "foundry/alpha-second")
        self.assertTrue(self.add("--name", "second")["already"])
        self.add("--name", "../x", ok=(2,))
        u = self.snap()["units"]["alpha"]
        self.assertEqual([w["path"] for w in cl.unit_worktrees(u)], [u["worktree"]["path"], wt["path"]])
        self.assertIn("foundry/alpha-second", gitpolicy.unit_branches(u))
        commit = ["git", "-C", wt["path"], "commit", "-m", "x"]
        self.assertIsNone(gitpolicy.commit_reason(u, commit, None))
        self.assertIn("commit only", gitpolicy.commit_reason(u, ["git", "-C", self.repo, "commit", "-m", "x"], None))

    def test_a_checkout_of_another_unit_is_refused(self):
        self.record("unit.worktree.add", id="beta", repo="app", path=os.path.join(self.wt_root, "app", "alpha-x"),
                    branch="foundry/alpha-x")
        self.add("--name", "x", ok=(2,))

    def test_finished_units_give_every_checkout_back(self):
        self.foundry("unit", "launch", "alpha")
        wt = self.add("--name", "second")["worktree"]
        main = self.snap()["units"]["alpha"]["worktree"]["path"]
        self.record("session.state", name="lead-alpha", state="stopped")
        self.foundry("unit", "status", "alpha", "cancelled", "--by", "owner")
        r = subprocess.run([sys.executable, "-c", "import json, housekeep; print(json.dumps(housekeep.reclaim()))"],
                           env={**self.env, "PYTHONPATH": SCRIPTS}, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        notes = json.loads(r.stdout)
        self.assertEqual({k: v["path"] for k, v in notes.items()}, {"alpha": main, "alpha+1": wt["path"]})


class Maintenance(test_graph.GraphBase):
    def setUp(self):
        super().setUp()
        self.set_now("2026-11-16T10:00:00+09:00")  # Monday of week 47
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump({"example-org/one": {"path": self.dir}, "example-org/two": {"path": self.dir}}, f)

    def on(self, *repos):
        self.foundry("prefs", "set", "maintenance.repos", json.dumps(repos), "--by", "owner")

    def run_it(self, *args):
        return self.foundry("maintenance", "run", *args)[1]

    def test_nothing_without_repos_or_when_off(self):
        self.assertEqual(self.run_it()["made"], [])
        self.on("example-org/one")
        self.foundry("prefs", "set", "maintenance.enabled", "false", "--by", "owner")
        self.assertEqual(self.run_it()["made"], [])

    def test_one_unit_per_repo_and_week_in_the_owners_order(self):
        self.on("example-org/two", "example-org/one", "example-org/nowhere")
        self.assertEqual(self.run_it("--dry-run")["made"], ["maint-two-2026w47", "maint-one-2026w47"])
        self.assertEqual([u for u in self.snap()["units"] if u.startswith("maint-")], [])
        self.assertEqual(self.run_it()["made"], ["maint-two-2026w47", "maint-one-2026w47"])
        self.assertEqual(self.run_it()["made"], [])
        u = self.unit("maint-one-2026w47")
        self.assertEqual((u["status"], len(u["goal"]["finish"])), ("queue", 4))
        self.foundry("unit", "set", "maint-two-2026w47", "--status", "cancelled", "--by", "owner")
        self.set_now("2026-11-23T10:00:00+09:00")
        out = self.run_it()
        self.assertEqual(out["made"], ["maint-two-2026w48"])  # the other repo's last one is still open
        self.assertIn("maint-one-2026w47 is still open", json.dumps(out["skipped"]))

    def test_a_battery_stop_skips_it_and_the_stream_says_when_to_run_it(self):
        self.on("example-org/one")
        self.record("battery", hold=True, pct=20, ac=False)
        self.assertEqual(self.run_it()["made"], [])
        self.env["FOUNDRY_BATTERY_FAKE"] = json.dumps({"pct": 21, "ac": True})
        out = self.foundry("watch", "stream", "--kind", "pressure", "--once")[1]
        self.assertIn("run `foundry maintenance run` once now", out)
        self.assertEqual(self.run_it()["made"], ["maint-one-2026w47"])

    def test_the_schedule_joins_the_owners_own_list(self):
        p = prefs.defaults()
        self.assertNotIn("maintenance", [s["name"] for s in watchers.schedules(p)])
        p["maintenance"]["repos"] = ["example-org/one"]
        [s] = [s for s in watchers.schedules(p) if s["name"] == "maintenance"]
        self.assertEqual((s["cron"], s["run"]), ("0 10 * * 1", "foundry maintenance run"))
        p["maintenance"]["enabled"] = False
        self.assertIsNone(maintenance.schedule(p))

    def test_prefs(self):
        self.assertEqual(prefs.validate({"maintenance": {"repos": ["a"], "tasks": ["docs"]}}), [])
        for bad in ({"tasks": ["x"]}, {"tasks": []}, {"cron": "weekly"}, {"repos": [""]}):
            self.assertTrue(prefs.validate({"maintenance": bad}), bad)


if __name__ == "__main__":
    unittest.main()
