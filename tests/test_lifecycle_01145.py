"""0.1.145: closing a waiting_owner unit's last owner to-do puts the unit back in progress and wakes its lead."""

import unittest

import test_foundry as tf


class LastTodoReleasesTheUnit(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "u1", "--title", "U1")
        self.foundry("unit", "status", "u1", "waiting_owner", "--note", "needs the owner", "--by", "owner")
        self.tids = [self.todo(t) for t in ("stg 작업", "KiTd 저장 후 push")]

    def todo(self, text):
        return self.foundry("owner", "todo", "add", "--unit", "u1", "--text", text, "--kind", "secret",
                            "--why-owner", "secret 값은 오너만 안다", "--by", "foreman")[1]["tid"]

    def done(self, tid):
        return self.foundry("owner", "todo", "done", tid, "--by", "foreman", "--quote", "했어")[1]

    def test_the_last_to_do_releases_the_unit_and_wakes_the_lead(self):
        first = self.done(self.tids[0])
        self.assertNotIn("status", first)  # one to-do is still open
        self.assertEqual(self.snap()["units"]["u1"]["status"], "waiting_owner")
        last = self.done(self.tids[1])
        self.assertEqual(last["status"], "in_progress")
        u = self.snap()["units"]["u1"]
        self.assertEqual(u["status"], "in_progress")
        self.assertTrue(any(self.tids[1] in (i.get("text") or "") for i in u.get("inbox") or []))
        _, m = self.foundry("board", "--format", "json")
        self.assertEqual(m["summary"]["owner_wait"], 0)

    def test_another_open_owner_item_keeps_it_waiting(self):
        self.foundry("decision", "ask", "--key", "u1:which", "--unit", "u1", "--question", "어느 쪽으로 할까요?",
                     ok=(0, 10))
        self.assertTrue(any(d.get("answer") is None for d in (self.snap().get("decisions") or {}).values()))
        for tid in self.tids:
            self.assertNotIn("status", self.done(tid))
        self.assertEqual(self.snap()["units"]["u1"]["status"], "waiting_owner")

    def test_a_unit_not_waiting_on_the_owner_is_left_alone(self):
        self.foundry("unit", "status", "u1", "waiting_others", "--note", "review", "--by", "owner")
        for tid in self.tids:
            self.assertNotIn("status", self.done(tid))
        self.assertEqual(self.snap()["units"]["u1"]["status"], "waiting_others")


if __name__ == "__main__":
    unittest.main()
