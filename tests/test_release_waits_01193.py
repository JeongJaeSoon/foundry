"""0.1.193: a release on dev and not in production says what it waits for. The owner is named only while the unit has an
open card, question or owner to-do; else its own waits speak: the check and its end, the reviewer, another team."""

import json
import os
import subprocess
import sys
import unittest

import test_graph
from test_foundry import SCRIPTS

NOW = "2026-11-18T10:00:00+09:00"
UID = "release-app-1"
OWNER = {"ko": "오너", "en": "owner", "ja": "オーナー"}


class ProdWait(test_graph.GraphBase):
    def setUp(self):
        super().setUp()
        self.set_now(NOW)
        self.new(UID)
        self.record("release.unit", id=UID, repo="example-org/app", prs=["example-org/app#5"], dev_app="app")
        self.record("pr.state", unit=UID, repo="example-org/app", number=5, state="MERGED", title="t5")
        self.record("pr.released", unit=UID, repo="example-org/app", number=5, tag="v1.2.0")
        self.record("deploy.done", unit=UID, app="app", env="dev", tag="v1.2.0")
        self.status("in_progress")

    def status(self, st):
        self.record("unit.status", id=UID, status=st)

    def wait(self, kind, ref=None, until=None, note=None):
        self.record("wait.add", id=UID, wid=f"{kind}:{ref}", kind=kind, ref=ref, until=until, note=note, fingerprint=None)

    def run_board(self, *args):
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "board.py"), *args], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def rel(self):
        [x] = json.loads(self.run_board("json"))["releases"]
        self.assertEqual(x["stage"], "prod")
        return x["waits_on"], x["stage_ko"]

    def test_nothing_open_never_names_the_owner(self):
        self.assertEqual(self.rel(), ("foundry", "prod 배포 전 · 작업 중"))
        self.status("waiting_others")
        self.assertEqual(self.rel(), ("foundry", "prod 배포 전"))

    def test_a_running_check_and_a_time_wait_say_until_when(self):
        self.record("wait.monitor", unit=UID, what="dev 1시간 확인", until="2026-11-18T10:25:00+09:00")
        self.assertEqual(self.rel(), ("foundry", "prod 배포 전 · dev 1시간 확인 (11-18 10:25까지)"))
        self.record("wait.monitor", unit=UID, what="dev 1시간 확인", until="2026-11-18T09:59:00+09:00")
        self.assertEqual(self.rel()[1], "prod 배포 전 · 작업 중")  # that check is over
        self.wait("time", until="2026-11-18T11:00:00+09:00", note="dev soak")
        self.status("waiting_others")
        self.assertEqual(self.rel(), ("foundry", "prod 배포 전 · dev soak (11-18 11:00까지)"))

    def test_the_reviewer_or_the_other_team(self):
        self.status("waiting_others")
        self.wait("team", ref="platform", until="2026-11-19T10:00:00+09:00", note="platform 팀 배포")
        who, label = self.rel()
        self.assertEqual(who, "others")
        self.assertIn("platform 팀 배포", label)
        self.record("wait.clear", id=UID, wid="team:platform")
        self.record("review.pick", unit=UID, ref="example-org/gitops#7", reviewer="rev-a", reason="load")
        self.wait("pr-review", ref="example-org/gitops#7")
        who, label = self.rel()
        self.assertEqual(who, "reviewer")
        self.assertIn("rev-a", label)

    def test_the_owner_only_with_an_open_card_or_to_do(self):
        self.wait("time", until="2026-11-18T11:00:00+09:00", note="dev soak")
        want = ("owner", "prod 배포 전 · 오너 확인 대기")
        self.record("decide.open", id="d-1", unit="another", question="배포?", options=[], key="another:prod-deploy")
        self.assertEqual(self.rel()[0], "foundry")  # another unit's card
        self.record("decide.open", id="d-2", unit=UID, question="배포?", options=[], key=f"{UID}:prod-deploy")
        self.assertEqual(self.rel(), want)
        self.record("decide.answer", id="d-2", key="go", by="owner")
        self.assertEqual(self.rel()[0], "foundry")
        self.record("owner.todo", tid="t-1", kind="check", unit=UID, text="로그인 확인")
        self.assertEqual(self.rel(), want)

    def test_every_language_and_every_surface_agree(self):
        def labels():
            for lang, word in OWNER.items():
                self.foundry("prefs", "set", "ui.language", lang, "--by", "owner")
                _, label = self.rel()
                self.assertIn(label, self.run_board("text", "--view", "status"))
                [x] = json.loads(self.run_board("json", "--pane"))["releases"]
                self.assertEqual(x["stage_ko"], label)
                with open(self.run_board("html").strip()) as f:
                    self.assertIn(label, f.read())
                yield word, label.lower()

        found = list(labels())
        self.assertEqual(len({label for _, label in found}), 3)
        for word, label in found:
            self.assertNotIn(word, label)
        self.record("decide.open", id="d-2", unit=UID, question="배포?", options=[], key=f"{UID}:prod-deploy")
        for word, label in labels():
            self.assertIn(word, label)


if __name__ == "__main__":
    unittest.main()
