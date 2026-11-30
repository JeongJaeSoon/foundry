"""0.1.138: a deploy-window wait clears only on a deploy recorded after the wait was added. A deploy recorded before it
(an older release that predates the unit's merge) no longer clears it at once, so a lead that re-adds the wait does not
loop; the next deploy recorded after the wait clears it."""

import os
import subprocess
import sys

from test_audit_0116 import Base

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import watch  # noqa: E402


class DeployWindowSince(Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        repo = os.path.join(self.dir, "webapp")
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.foundry("repo", "add", "webapp", "--path", repo)

    def at(self, ts):
        self.env["FOUNDRY_NOW"] = ts

    def deployed(self, tag):
        self.foundry("unit", "deployed", "alpha", "--app", "webapp", "--env", "dev", "--tag", tag,
                     "--evidence", "argo synced")

    def test_an_older_deploy_does_not_clear_a_new_wait(self):
        self.at("2026-11-25T15:36:41+09:00")
        self.deployed("webapp-rel-old")
        self.at("2026-11-30T13:00:00+09:00")
        self.foundry("wait", "add", "alpha", "--kind", "deploy-window", "--ref", "deploy:webapp@dev")
        self.assertEqual(self.script("watch.py", "poll")["events"], [])
        self.assertEqual(len(self.snap()["units"]["alpha"]["waits"]), 1)
        self.at("2026-11-30T14:00:00+09:00")
        self.deployed("webapp-rel-new")
        out = self.script("watch.py", "poll")
        self.assertEqual([e["kind"] for e in out["events"]], ["deploy-window"])
        self.assertEqual(self.snap()["units"]["alpha"]["waits"], [])

    def test_the_rule(self):
        f = {"value": "done", "ts": "2026-11-25T15:36:41+09:00"}
        self.assertFalse(watch.deployed_since(f, "2026-11-30T13:00:00+09:00"))
        self.assertTrue(watch.deployed_since(f, "2026-11-25T15:36:41+09:00"))  # same second: journal order
        self.assertTrue(watch.deployed_since(f, None))  # a wait stored without `since`: as before
        self.assertFalse(watch.deployed_since(None, "2026-11-30T13:00:00+09:00"))
