"""0.1.187: the engine hands the pane only the first 4 MiB of board.py's output, so a big board reached it as cut JSON
and the pane froze. `board.py json --pane` leaves out what the pane never draws and stays under a fixed size."""

import json
import os
import subprocess
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import board  # noqa: E402


def row(n, closed, entries=40, text="x" * 2000):
    return {"id": f"u{n}", "closed": closed, "notes": [{"text": text}], "decisions": [{"key": "k"}],
            "view": {"decisions": [], "timeline": [{"ts": "t", "gist": "g", "text": text}] * entries}}


def model(n_open, n_closed, **kw):
    return {"sections": [{"rows": [row(i, False, **kw) for i in range(n_open)]},
                         {"rows": [row(i, True, **kw) for i in range(n_closed)]}]}


class PaneJson(unittest.TestCase):
    def rows(self, out):
        return [r for s in json.loads(out)["sections"] for r in s["rows"]]

    def test_what_the_pane_never_draws_is_left_out(self):
        for r in self.rows(board.pane_json(model(1, 1))):
            self.assertEqual((r["notes"], r["decisions"], len(r["view"]["timeline"])), ([], [], board.PANE_TIMELINE))
            self.assertEqual(len(r["view"]["timeline"][0]["text"]), 2000)  # a board with room keeps the full text

    def test_a_row_without_a_view_keeps_what_the_pane_falls_back_to(self):
        m = {"sections": [{"rows": [{"id": "a", "notes": [1], "decisions": [2]},
                                    {"id": "b", "notes": [1], "decisions": [2], "view": {"timeline": []}}]}]}
        a, b = self.rows(board.pane_json(m))
        self.assertEqual((a["notes"], a["decisions"], b["decisions"]), ([1], [2], [2]))

    def test_finished_units_give_way_first(self):
        o, c = self.rows(board.pane_json(model(1, 1), limit=40_000))
        self.assertEqual([len(x["view"]["timeline"][0]["text"]) for x in (o, c)], [2000, 300])

    def test_long_timelines_never_pass_the_limit(self):
        out = board.pane_json(model(300, 600))
        self.assertLessEqual(len(out.encode()), board.PANE_MAX_BYTES)
        self.assertLess(board.PANE_MAX_BYTES, 4 * 1024 * 1024)
        self.assertEqual(len(self.rows(out)), 900)  # every unit still has its row


class Cli(tf.Base):
    def board(self, *args):
        r = subprocess.run([sys.executable, os.path.join(tf.SCRIPTS, "board.py"), "json", *args], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_only_the_pane_gets_the_short_form(self):
        self.record("unit.new", id="alpha", title="a")
        for i in range(20):
            self.record("unit.checkpoint", id="alpha", note=f"note {i}")
        find = lambda m: next(r for s in m["sections"] for r in s["rows"] if r["id"] == "alpha")  # noqa: E731
        full, pane = find(self.board()), find(self.board("--pane"))
        self.assertEqual(len(full["notes"]), 10)
        self.assertEqual(pane["notes"], [])
        self.assertEqual(pane["view"]["timeline"], full["view"]["timeline"][:board.PANE_TIMELINE])


if __name__ == "__main__":
    unittest.main()
