"""0.1.137: an owner-approved removal can drop the untracked files a worktree holds. `foundry sweep remove-worktree
--discard-untracked --quote "<owner words>"` backs them up under archive/, journals hk.discarded with the quote, deletes
them and removes the worktree; any tracked change, a live process or a missing quote refuses it and deletes nothing."""

import os
import tarfile

import test_foundry as tf


class DiscardUntracked(tf.Housekeeping):
    def target(self):
        return os.path.join(self.dir, "merged-dirty")

    def write(self, rel):
        p = os.path.join(self.target(), rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write("x")
        return p

    def discards(self):
        return [r for r in self.journal() if r["op"] == "hk.discarded"]

    def test_untracked_files_are_backed_up_journaled_and_the_worktree_removed(self):
        self.write("notes/memo.md")
        _, out = self.foundry("sweep", "remove-worktree", self.target(), "--by", "foreman", "--reason", "owner ok",
                              "--discard-untracked", "--quote", "응 지워")
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        self.assertFalse(os.path.exists(self.target()))
        [r] = self.discards()
        self.assertEqual((r["by"], r["quote"], sorted(r["files"])), ("foreman", "응 지워", ["notes/memo.md", "wip.txt"]))
        self.assertTrue(r["backup"].startswith(self.dir))
        with tarfile.open(os.path.join(r["backup"], "files.tar")) as t:
            self.assertEqual(sorted(t.getnames()), ["notes/memo.md", "wip.txt"])
        [d] = [r for r in self.journal() if r["op"] == "hk.done"]
        self.assertIn("owner ok", d["result"])

    def test_a_tracked_change_refuses_and_deletes_nothing(self):
        self.git("add", "wip.txt", cwd=self.target())
        extra = self.write("other.txt")
        _, out = self.foundry("sweep", "remove-worktree", self.target(), "--by", "owner", "--reason", "x",
                              "--discard-untracked", "--quote", "지워", ok=(1,))
        self.assertEqual(out["result"], "refused: tracked changes: wip.txt")
        self.assertTrue(os.path.exists(extra))
        self.assertEqual(self.discards(), [])

    def test_a_live_process_refuses_before_any_file_is_touched(self):
        self.env["FAKE_LSOF_CWDS"] = self.target()
        _, out = self.foundry("sweep", "remove-worktree", self.target(), "--by", "owner", "--reason", "x",
                              "--discard-untracked", "--quote", "지워", ok=(1,))
        self.assertEqual(out["result"], "refused: in use by claude pid 1000")
        self.assertTrue(os.path.exists(os.path.join(self.target(), "wip.txt")))
        self.assertEqual(self.discards(), [])

    def test_the_quote_is_required(self):
        for extra in ((), ("--quote", "  ")):
            self.foundry("sweep", "remove-worktree", self.target(), "--by", "owner", "--reason", "x",
                         "--discard-untracked", *extra, ok=(2,))
        self.assertTrue(os.path.exists(os.path.join(self.target(), "wip.txt")))
        self.assertEqual(self.discards(), [])

    def test_without_the_flag_untracked_files_still_block(self):
        _, out = self.foundry("sweep", "remove-worktree", self.target(), "--by", "owner", "--reason", "x", ok=(1,))
        self.assertTrue(out["result"].startswith("failed"))
        self.assertTrue(os.path.exists(os.path.join(self.target(), "wip.txt")))
