"""0.1.181: `foundry unit set <id> --title` renames a unit; the id and its keys stay, the journal keeps both titles."""

import unittest

from test_graph import GraphBase

NEW = "업로드 방식 전환: URL 업로드 (#12)"


class Retitle(GraphBase):
    def setUp(self):
        super().setUp()
        self.new("a")
        self.new("b")
        self.foundry("unit", "keys", "a", "--ticket", "PROJ-1", "--pr", "example-org/app#12")

    def sets(self):
        return [r for r in self.journal() if r["op"] == "unit.set" and r.get("title")]

    def test_foreman_renames_and_the_journal_keeps_old_and_new(self):
        keys = self.unit("a")["keys"]
        _, out = self.foundry("unit", "set", "a", "--title", f"  {NEW}  ", "--by", "foreman")
        self.assertEqual(out["title"], NEW)
        u = self.unit("a")
        self.assertEqual((u["id"], u["title"], u["keys"]), ("a", NEW, keys))
        [rec] = self.sets()
        self.assertEqual((rec["old_title"], rec["title"], rec["by"]), ("A", NEW, "foreman"))
        self.assertEqual(self.snap()["units"].keys(), {"a", "b"})  # renamed, not re-keyed

    def test_board_shows_the_new_title(self):
        self.foundry("unit", "set", "a", "--title", NEW, "--by", "foreman")
        _, m = self.foundry("board", "--format", "json")
        rows = {r["id"]: r for s in m["sections"] for r in s["rows"]}
        self.assertEqual(rows["a"].get("title_full") or rows["a"]["title"], NEW)

    def test_with_status_in_one_call(self):
        self.foundry("unit", "set", "a", "--title", NEW, "--status", "parked", "--by", "foreman")
        u = self.unit("a")
        self.assertEqual((u["title"], u["status"]), (NEW, "parked"))

    def test_same_title_records_nothing(self):
        self.foundry("unit", "set", "a", "--title", "A", "--by", "foreman")
        self.assertEqual([r for r in self.journal() if r["op"] == "unit.set"], [])

    def test_empty_or_multiline_title_refused(self):
        for bad in ("", "   ", "one\ntwo"):
            rc, _, err = self.run_f("unit", "set", "a", "--title", bad, "--by", "foreman")
            self.assertEqual(rc, 2)
            self.assertIn("--title needs one non-empty line", err)
        self.assertEqual(self.unit("a")["title"], "A")

    def test_lead_and_hand_refused(self):
        rc, _, err = self.run_f("unit", "set", "a", "--title", NEW, "--by", "lead", env=self.as_lead("a"))
        self.assertEqual(rc, 2)
        self.assertIn("title is the owner's or the foreman's", err)
        self.assertEqual(self.run_f("unit", "set", "a", "--title", NEW, "--by", "hand")[0], 2)
        self.assertEqual(self.unit("a")["title"], "A")

    def test_owner_rename_tells_a_live_lead(self):
        self.start_lead("a")
        self.foundry("unit", "set", "a", "--title", NEW, "--by", "owner")
        inbox = self.unit("a")["inbox"]
        self.assertTrue(any("Owner override" in i["text"] and NEW in i["text"] for i in inbox))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(Retitle(n) for n in sorted(vars(Retitle)) if n.startswith("test_"))
