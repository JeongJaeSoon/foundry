"""0.1.178: `foundry sweep remove-worktree --discard-untracked` and untracked directories. git status lists an untracked
nested git repository as one entry (`notes/clone/`); it used to reach os.remove and die with a traceback after the
archive step. Now a nested repo holding work no remote has (dirty files, unpushed commits, stashes, a branch with no
upstream) refuses the whole removal and deletes nothing; a nested repo in sync with its remote, or a plain directory,
is copied whole into the archive and then removed. The scan names a nested repo's pending work in its note."""

import json
import os
import subprocess
import sys
import tarfile

import test_foundry as tf


class NestedRepos(tf.Housekeeping):
    def target(self):
        return os.path.join(self.dir, "merged-dirty")

    def write(self, rel, text="x"):
        p = os.path.join(self.target(), rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
        return p

    def clone(self, rel="notes/clone"):
        """A clone of the test origin inside the worktree, in sync with its remote."""
        dest = os.path.join(self.target(), rel)
        self.git("clone", "-q", "-b", "main", os.path.join(self.dir, "origin.git"), dest)
        return dest

    def remove(self, ok=(0,)):
        return self.foundry("sweep", "remove-worktree", self.target(), "--by", "foreman", "--reason", "owner ok",
                            "--discard-untracked", "--quote", "응 지워", ok=ok)[1]

    def ops(self, op):
        return [r for r in self.journal() if r["op"] == op]

    def assert_refused_untouched(self, out, *expect):
        self.assertTrue(out["result"].startswith("refused: "), out)
        for e in expect:
            self.assertIn(e, out["result"])
        self.assertTrue(os.path.isdir(os.path.join(self.target(), "notes", "clone", ".git")))
        self.assertTrue(os.path.exists(os.path.join(self.target(), "wip.txt")))
        self.assertEqual(self.ops("hk.discarded"), [])
        [r] = self.ops("hk.refused")
        self.assertIn("notes/clone", json.dumps(r, ensure_ascii=False))

    def test_a_plain_untracked_directory_is_archived_and_removed(self):
        self.write("notes/a/b.md", "deep")  # -uall lists its files one by one: they go to the tar
        out = self.remove()
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        self.assertFalse(os.path.exists(self.target()))
        [r] = self.ops("hk.discarded")
        with tarfile.open(os.path.join(r["backup"], "files.tar")) as t:
            self.assertEqual(t.extractfile("notes/a/b.md").read(), b"deep")

    def test_a_directory_entry_without_a_repo_is_copied_whole(self):
        d = os.path.join(self.target(), "notes", "plain")
        os.makedirs(os.path.join(d, "sub"))
        with open(os.path.join(d, "sub", "f.md"), "w") as f:
            f.write("y")
        code = ("import json, sys, housekeep, wtproof\n"
                "t = sys.argv[1]\n"
                "res = [wtproof.nested_repos(t, ['notes/plain/']), wtproof._dir_summary(t, 'notes/plain/')]\n"
                "res.append(wtproof.archive(t, {'memo': ['notes/plain/'], 'commits': []}))\n"
                "housekeep._drop(t, ['notes/plain/'])\n"
                "print(json.dumps(res))\n")
        r = subprocess.run([sys.executable, "-c", code, self.target()], env={**self.env, "PYTHONPATH": tf.SCRIPTS},
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        repos, summary, bk = json.loads(r.stdout)
        self.assertEqual((repos, summary), ([], ["new directory", False]))
        self.assertFalse(os.path.exists(d))
        with open(os.path.join(bk, "tree", "notes", "plain", "sub", "f.md")) as f:
            self.assertEqual(f.read(), "y")

    def test_a_clean_nested_repo_is_copied_whole_then_removed(self):
        self.clone()
        out = self.remove()
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        self.assertFalse(os.path.exists(self.target()))
        [r] = self.ops("hk.discarded")
        self.assertIn("notes/clone/", r["files"])
        copy = os.path.join(r["backup"], "tree", "notes", "clone")
        self.assertTrue(os.path.isfile(os.path.join(copy, ".git", "HEAD")))
        log = subprocess.run(["git", "-C", copy, "log", "--format=%s"], capture_output=True, text=True).stdout
        self.assertEqual(log.split(), ["init"])
        with tarfile.open(os.path.join(r["backup"], "files.tar")) as t:
            self.assertEqual(t.getnames(), ["wip.txt"])

    def test_a_nested_repo_with_unpushed_commits_refuses(self):
        self.git("commit", "-q", "--allow-empty", "-m", "local", cwd=self.clone())
        self.assert_refused_untouched(self.remove(ok=(1,)), "notes/clone", "unpushed")

    def test_a_nested_repo_with_dirty_files_refuses(self):
        with open(os.path.join(self.clone(), "draft.md"), "w") as f:
            f.write("x")
        self.assert_refused_untouched(self.remove(ok=(1,)), "uncommitted")

    def test_a_nested_repo_with_a_stash_refuses(self):
        d = self.clone()
        with open(os.path.join(d, "draft.md"), "w") as f:
            f.write("x")
        self.git("stash", "push", "-q", "-u", "-m", "t", cwd=d)
        self.assert_refused_untouched(self.remove(ok=(1,)), "stash")

    def test_a_nested_repo_branch_with_no_upstream_refuses(self):
        self.git("switch", "-q", "-c", "side", cwd=self.clone())
        self.assert_refused_untouched(self.remove(ok=(1,)), "no upstream: side")

    def test_a_nested_repo_with_no_remote_refuses(self):
        d = os.path.join(self.target(), "notes", "clone")
        self.git("init", "-q", "-b", "main", d)
        self.git("commit", "-q", "--allow-empty", "-m", "c", cwd=d)
        self.assert_refused_untouched(self.remove(ok=(1,)), "no remote")

    def test_a_nested_repo_git_cannot_read_fails_closed(self):
        d = os.path.join(self.target(), "notes", "clone")
        self.git("init", "-q", "-b", "main", d)
        self.git("remote", "add", "origin", os.path.join(self.dir, "origin.git"), cwd=d)  # HEAD unborn
        self.assert_refused_untouched(self.remove(ok=(1,)), "git rev-list failed")

    def test_a_failed_delete_is_a_refusal_not_a_traceback(self):
        self.clone()
        lock = os.path.join(self.target(), "notes")
        os.chmod(lock, 0o500)  # the entries under it cannot be unlinked
        try:
            out = self.remove(ok=(1,))
        finally:
            os.chmod(lock, 0o700)
        self.assertTrue(out["result"].startswith("refused: "), out)
        self.assertIn("backup", out["result"])
        self.assertTrue(os.path.isdir(self.target()))
        self.assertTrue(self.ops("hk.refused"))

    def test_the_scan_names_a_nested_repo_with_unpushed_work(self):
        self.git("commit", "-q", "--allow-empty", "-m", "local", cwd=self.clone())
        [c] = [c for c in self.script("housekeep.py", "scan") if c.get("branch") == "merged-dirty"]
        self.assertFalse(c["safe"])
        self.assertIn("notes/clone/ nested git repo", c["note"])
        self.assertIn("1 unpushed", c["note"])
