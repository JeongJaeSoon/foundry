"""0.1.159: a `decision ask` carries options (--option, else its question's `- A: …` bullets) that the board pane and
board.html show like a card's, and a pick records `<key>: <label>` as the owner's answer. `decision ask --ref` and
`decide open --ref` refuse a ref that is already settled, since the question would close as moot at once."""

import os
import sys

import test_foundry as tf
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import decide  # noqa: E402

PR = "example-org/app#12"
LISTED = "리뷰 결과를 어떻게 할까요?\n- 옵션 A: 승인하고 머지 진행\n- 옵션 B: 수정 요청\n- 옵션 C: 보류"


class AskOptions(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "example-org/app")

    def ask(self, key, question, *extra, ok=(10,)):
        return self.foundry("decision", "ask", "--key", key, "--unit", "alpha", "--question", question, *extra, ok=ok)

    def listed(self, key):
        _, rows = self.foundry("decide", "list")
        return next(r for r in rows if r.get("id") == key)

    def test_option_flags_are_stored_and_listed(self):
        self.ask("alpha:verdict", "리뷰 결과를 어떻게 할까요?", "--option", "approve:승인", "--option", "revise:수정: 테스트 추가")
        opts = [{"key": "approve", "label": "승인"}, {"key": "revise", "label": "수정: 테스트 추가"}]
        self.assertEqual(self.snap()["decisions"]["alpha:verdict"]["options"], opts)
        self.assertEqual(self.listed("alpha:verdict")["options"], opts)
        rc, _ = self.ask("alpha:one", "하나만?", "--option", "A:하나", ok=(2,))
        self.assertNotIn("alpha:one", self.snap()["decisions"])

    def test_options_come_from_the_question_bullets_but_not_from_one_line(self):
        self.ask("alpha:listed", LISTED)
        self.assertEqual([(o["key"], o["label"]) for o in self.listed("alpha:listed")["options"]],
                         [("A", "승인하고 머지 진행"), ("B", "수정 요청"), ("C", "보류")])
        self.assertEqual([o["key"] for o in decide.question_options("어느 쪽?\n- A) 지금\n- 2: 나중")], ["A", "2"])
        self.assertEqual(decide.question_options("한 줄?\n- 옵션 A: 이것뿐\n- API: 키가 아님"), [])
        long = decide.question_options("- A: " + "가" * 200 + "\n- B: 짧음")
        self.assertLessEqual(len(long[0]["label"]), decide.LABEL_MAX)
        self.ask("alpha:single", "한 줄?\n- 옵션 A: 이것뿐")
        self.assertEqual(self.listed("alpha:single")["options"], [])
        self.assertEqual(self.listed("alpha:listed")["options"][0]["key"], "A")

    def test_board_shows_the_options_and_a_pick_records_the_owners_answer(self):
        self.ask("alpha:listed", LISTED)
        self.ask("alpha:free", "무엇으로 할까요?")
        _, m = self.foundry("board", "--format", "json")
        asks = {d["key"]: d for d in m["asks"]}
        self.assertEqual(asks["alpha:free"]["options"], [])
        opt = asks["alpha:listed"]["options"][1]
        self.assertEqual(opt["answer"], "B: 수정 요청")
        _, page = self.foundry("board", "--format", "html")
        with open(page.strip(), encoding="utf-8") as f:
            html = f.read()
        self.assertIn('<b>B</b> 수정 요청 <code class=dim>/foundry decide answer alpha:listed "B: 수정 요청"</code>', html)
        self.assertNotIn("decide answer alpha:free", html.split("id=tab-main", 1)[1])  # no options, so no option command
        self.assertIn('/foundry decide answer alpha:free "…"', html.replace("&quot;", '"'))  # 0.1.192: the project tab's card
        # The pane button runs exactly this: `decide answer <key> <option answer> --by owner`.
        _, out = self.foundry("decide", "answer", "alpha:listed", opt["answer"], "--by", "owner")
        d = self.snap()["decisions"]["alpha:listed"]
        self.assertEqual((d["answer"], d["by"]), ("B: 수정 요청", "owner"))
        inbox = [i["text"] for i in self.snap()["units"]["alpha"]["inbox"]]
        self.assertIn("Owner decision alpha:listed: B: 수정 요청", inbox)


class SettledRefs(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "example-org/app")
        self.foundry("unit", "new", "--id", "beta", "--title", "Beta", "--repo", "example-org/app")
        self.record("pr.state", unit="alpha", repo="example-org/app", number=12, state="MERGED")
        self.record("pr.state", unit="alpha", repo="example-org/app", number=13, state="OPEN")

    def run_f(self, *args):
        import subprocess
        r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "foundry.py"), *args], env=self.env,
                           capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def card_args(self, key, ref):
        return ["decide", "open", "--key", key, "--unit", "alpha", "--asked-by", "foreman", "--question",
                "머지할까요?", "--option", "A:진행", "--option", "B:대기", "--ref", ref]

    def test_a_settled_pr_ref_is_refused_on_ask(self):
        rc, _, err = self.run_f("decision", "ask", "--key", "alpha:merge", "--unit", "alpha", "--question",
                                "머지할까요?", "--ref", f"pr:{PR}")
        self.assertEqual(rc, 2)
        self.assertIn(f"pr:{PR} is already settled ({PR} 머지됨)", err)
        self.assertIn("Drop the ref", err)
        self.assertNotIn("alpha:merge", self.snap()["decisions"])
        self.foundry("unit", "set", "beta", "--status", "cancelled", "--by", "owner")
        rc, _, err = self.run_f("decision", "ask", "--key", "alpha:b", "--unit", "alpha", "--question", "할까요?",
                                "--ref", "unit:beta", "--ref", "pr:example-org/app#13")
        self.assertEqual(rc, 2)
        self.assertIn("unit:beta is already settled", err)
        # an open PR still works
        self.foundry("decision", "ask", "--key", "alpha:open", "--unit", "alpha", "--question", "머지할까요?",
                     "--ref", "pr:example-org/app#13", ok=(10,))
        d = self.snap()["decisions"]["alpha:open"]
        self.assertEqual((d["refs"], d["answer"]), (["pr:example-org/app#13"], None))

    def test_a_settled_pr_ref_is_refused_on_open(self):
        rc, _, err = self.run_f(*self.card_args("merge-12", f"pr:{PR}"))
        self.assertEqual(rc, 2)
        self.assertIn(f"pr:{PR} is already settled ({PR} 머지됨)", err)
        self.assertEqual(self.snap().get("cards") or {}, {})
        _, out = self.foundry(*self.card_args("merge-13", "pr:example-org/app#13"))
        self.assertEqual((out["status"], out["card"]["answer"]), ("opened", None))
        # `decide refs` on an existing card keeps closing it as moot
        _, out = self.foundry("decide", "refs", out["card"]["id"], "--ref", f"pr:{PR}")
        self.assertEqual(out["closed_moot"], [])


if __name__ == "__main__":
    import unittest
    unittest.main()
