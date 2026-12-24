"""0.1.195: cards reach the owner in batches at prefs cards.times on weekdays, the urgent ones at once, and the board shows
every one of them all the time. 2026-11-18 is a Wednesday."""

import json
import sys
import unittest

import test_graph
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import cards  # noqa: E402
import foundrylib as cl  # noqa: E402
import prefs  # noqa: E402

DAY = "2026-11-18T"
CONF = {"batch": True, "times": ["16:00", "11:00"], "days": [1, 2, 3, 4, 5]}


class Slot(unittest.TestCase):
    def test_next_ask_time(self):
        for t, want in (("2026-11-18T10:59:00+09:00", "2026-11-18T11:00:00+09:00"),
                        ("2026-11-18T11:00:00+09:00", "2026-11-18T11:00:00+09:00"),
                        ("2026-11-18T11:01:00+09:00", "2026-11-18T16:00:00+09:00"),
                        ("2026-11-18T16:01:00+09:00", "2026-11-19T11:00:00+09:00"),
                        ("2026-11-20T16:01:00+09:00", "2026-11-23T11:00:00+09:00")):  # Friday evening -> Monday
            self.assertEqual(cl.iso(cards.next_slot(cl.parse_ts(t), CONF, cl.JST)), want)

    def test_prefs(self):
        self.assertEqual(prefs.validate({"cards": {"times": ["09:30"], "days": [6]}}), [])
        for bad in ({"times": []}, {"times": ["9:30"]}, {"days": [0]}, {"days": []}):
            self.assertTrue(prefs.validate({"cards": bad}), bad)


class Batch(test_graph.GraphBase):
    def setUp(self):
        super().setUp()
        self.set_now(DAY + "10:00:00+09:00")
        self.foundry("prefs", "set", "cards.batch", "true", "--by", "owner")
        self.new("a")

    def card(self, key, *more):
        _, out = self.foundry("decide", "open", "--key", key, "--unit", "a", "--question", f"{key} 할까요?", "--option", "A:예",
                              "--option", "B:아니오", "--asked-by", "lead", *more)
        return out["card"]["id"], out["ask"]

    def digest(self, *more):
        return self.foundry("decide", "digest", *more)[1]

    def stream(self):
        return self.foundry("watch", "stream", "--kind", "sessions", "--once")[1] or ""

    def test_a_card_waits_for_the_ask_time_and_the_board_shows_it_meanwhile(self):
        cid, ask = self.card("plain")
        self.assertEqual((ask["due"], ask["at"], ask["urgent"]), (False, DAY + "11:00:00+09:00", None))
        d = self.digest("--owner-message")
        self.assertNotIn(cid, [x["id"] for x in d["items"]])
        self.assertEqual(d["later"], [{"id": cid, "ask_at": DAY + "11:00:00+09:00"}])
        self.assertNotIn("cards due", self.stream())
        _, m = self.foundry("board", "--format", "json")
        self.assertEqual([c["id"] for c in m["cards"]], [cid])
        self.assertIn("11-18 11:00", m["cards"][0]["ask_text"])
        for view in ("status", "project"):
            self.assertIn("11-18 11:00에 물어봄", self.foundry("board", "--view", view)[1])
        self.set_now(DAY + "11:00:00+09:00")
        self.assertIn(f"cards due (1): {cid}", self.stream())
        self.assertNotIn("cards due", self.stream())  # said once
        d = self.digest()
        self.assertEqual((d["changed"], [x["id"] for x in d["items"] if x["kind"] == "card"]), (True, [cid]))
        self.assertIsNone(self.foundry("board", "--format", "json")[1]["cards"][0]["ask_text"])

    def test_one_line_for_the_whole_batch_questions_too(self):
        one, _ = self.card("one")
        two, _ = self.card("two")
        rc, out = self.foundry("decision", "ask", "--key", "a:q", "--unit", "a", "--question", "어느 쪽?", ok=(0, 10, 11, 12, 3, 4, 5))
        self.assertFalse(out["ask"]["due"])
        self.set_now(DAY + "11:00:30+09:00")
        line = [x for x in self.stream().splitlines() if "cards due" in x]
        self.assertEqual(len(line), 1)
        for x in (one, two, "a:q"):
            self.assertIn(x, line[0])

    def test_urgent_ones_go_at_once(self):
        for why in cards.REASONS:
            _, ask = self.card(f"u-{why}", "--urgent", why)
            self.assertEqual((ask["due"], ask["urgent"]), (True, why))
        _, ask = self.card("dl", "--deadline", DAY + "18:00:00+09:00", "--default", "A")
        self.assertEqual((ask["due"], ask["urgent"]), (True, "today"))
        _, ask = self.card("later", "--deadline", "2026-11-20T18:00:00+09:00", "--default", "A")
        self.assertFalse(ask["due"])
        _, ask = self.card("a:review-submit")  # a colleague waits on the owner's review
        self.assertEqual((ask["due"], ask["urgent"]), (True, "blocks"))

    def test_asking_again_can_make_it_urgent(self):
        cid, ask = self.card("grow")
        self.assertFalse(ask["due"])
        again, ask = self.card("grow", "--urgent", "incident")
        self.assertEqual((again, ask["due"], ask["urgent"]), (cid, True, "incident"))

    def test_a_pr_that_loses_its_approval_makes_its_card_urgent(self):
        def pr(review):
            self.record("pr.state", unit="a", repo="example-org/app", number=5, state="OPEN", review=review, title="t")
        pr("APPROVED")
        cid, ask = self.card("ship", "--ref", "pr:example-org/app#5")
        self.assertFalse(ask["due"])
        self.set_now(DAY + "10:10:00+09:00")
        pr("REVIEW_REQUIRED")
        self.assertIn(f"{cid} (urgent: approval_lost)", self.stream())
        pr("APPROVED")  # approved again: it waits for its time like the others
        c = self.snap()["cards"][cid]
        self.assertIsNone(cards.timing(self.snap(), c, {"cards": CONF})["urgent"])

    def test_batching_off_asks_at_once(self):
        self.foundry("prefs", "set", "cards.batch", "false", "--by", "owner")
        self.assertTrue(self.card("now")[1]["due"])


if __name__ == "__main__":
    unittest.main()
