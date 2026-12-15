"""0.1.182: `foundry sweep remove-worktree --discard-changes --quote "<owner words>"` removes a worktree the owner gave
up on even when it holds tracked changes, local-only commits or a nested repo with unpushed work. Everything that would
be lost goes under archive/ first (staged and unstaged binary patches, untracked files, a bundle of the branch's and of
each nested repo's local-only commits), hk.discarded records it, then the worktree is removed with --force and its local
branch deleted. A live process or a failed backup step refuses it and touches nothing."""

import os
import subprocess
import sys

import test_foundry as tf


class DiscardChanges(tf.Housekeeping):
    def target(self):
        return os.path.join(self.dir, "merged-dirty")

    def write(self, rel, text):
        p = os.path.join(self.target(), rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def out(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True).stdout.strip()

    def commit_local(self):
        """A local-only commit on the worktree branch, then a staged and an unstaged change on top of it."""
        self.write("a.txt", "a1\n")
        self.write("b.txt", "b1\n")
        self.git("add", "a.txt", "b.txt", cwd=self.target())
        self.git("commit", "-q", "-m", "local", cwd=self.target())
        self.write("a.txt", "a2 staged\n")
        self.git("add", "a.txt", cwd=self.target())
        self.write("b.txt", "b2 unstaged\n")
        return self.out("rev-parse", "HEAD", cwd=self.target())

    def remove(self, ok=(0,), *extra):
        return self.foundry("sweep", "remove-worktree", self.target(), "--by", "foreman", "--reason", "owner ok",
                            "--discard-changes", *extra, ok=ok)[1]

    def ops(self, op):
        return [r for r in self.journal() if r["op"] == op]

    def branch_exists(self):
        return bool(self.out("rev-parse", "--verify", "-q", "refs/heads/merged-dirty", cwd=self.repo))

    def assert_untouched(self, out):
        self.assertTrue(out["result"].startswith("refused: "), out)
        self.assertEqual(self.ops("hk.discarded"), [])
        self.assertTrue(self.branch_exists())
        self.assertEqual(self.out("diff", "--cached", "--name-only", cwd=self.target()), "a.txt")
        self.assertEqual(self.out("diff", "--name-only", cwd=self.target()), "b.txt")
        self.assertTrue(os.path.exists(os.path.join(self.target(), "wip.txt")))

    def test_tracked_changes_and_local_commits_are_backed_up_then_removed(self):
        head = self.commit_local()
        out = self.remove((0,), "--quote", "필요 없어, 지워")
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        self.assertIn("branch deleted", out["result"])
        self.assertFalse(os.path.exists(self.target()))
        self.assertFalse(self.branch_exists())
        [r] = self.ops("hk.discarded")
        self.assertEqual((r["quote"], sorted(r["tracked"]), r["untracked"], r["branch"]),
                         ("필요 없어, 지워", ["a.txt", "b.txt"], ["wip.txt"], "merged-dirty"))
        # the backup restores the exact state: the branch from its bundle, then both patches
        self.git("fetch", "-q", r["bundles"]["."], "merged-dirty:restored", cwd=self.repo)
        self.assertEqual(self.out("rev-parse", "restored", cwd=self.repo), head)
        back = os.path.join(self.dir, "restored")
        self.git("worktree", "add", "-q", back, "restored", cwd=self.repo)
        self.git("apply", "--index", os.path.join(r["backup"], "staged.patch"), cwd=back)
        self.git("apply", os.path.join(r["backup"], "unstaged.patch"), cwd=back)
        self.assertEqual(self.out("show", ":a.txt", cwd=back), "a2 staged")
        with open(os.path.join(back, "b.txt")) as f:
            self.assertEqual(f.read(), "b2 unstaged\n")

    def test_a_nested_repo_with_an_unpushed_commit_is_bundled_then_removed(self):
        nested = os.path.join(self.target(), "notes", "clone")
        self.git("clone", "-q", "-b", "main", os.path.join(self.dir, "origin.git"), nested)
        self.git("commit", "-q", "--allow-empty", "-m", "nested local", cwd=nested)
        sha = self.out("rev-parse", "HEAD", cwd=nested)
        out = self.remove((0,), "--quote", "지워")
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        self.assertFalse(os.path.exists(self.target()))
        [r] = self.ops("hk.discarded")
        self.assertIn(sha, self.out("bundle", "list-heads", r["bundles"]["notes/clone/"], cwd=self.repo))
        self.assertNotIn(".", r["bundles"])  # the branch had nothing local: no bundle for it
        self.assertTrue(os.path.isfile(os.path.join(r["backup"], "tree", "notes", "clone", ".git", "HEAD")))

    def test_a_nested_repo_with_no_commit_yet_is_copied_without_a_bundle(self):
        nested = os.path.join(self.target(), "scratch")
        self.git("init", "-q", "-b", "main", nested)
        with open(os.path.join(nested, "draft.md"), "w") as f:
            f.write("d")
        out = self.remove((0,), "--quote", "지워")
        self.assertTrue(out["result"].startswith("removed (backup "), out)
        [r] = self.ops("hk.discarded")
        self.assertEqual(r["bundles"], {})
        self.assertTrue(os.path.isfile(os.path.join(r["backup"], "tree", "scratch", "draft.md")))

    def test_a_failed_backup_step_refuses_and_touches_nothing(self):
        self.commit_local()
        self.env["FOUNDRY_GIT"] = f"{sys.executable} {os.path.join(tf.ROOT, 'tests', 'fake_git.py')}"
        self.env["FAKE_GIT_FAIL"] = "bundle"
        out = self.remove((1,), "--quote", "지워")
        self.assertIn("backup failed", out["result"])
        self.assert_untouched(out)
        [r] = self.ops("hk.refused")
        self.assertIn("backup failed", r["why"])

    def test_a_live_process_refuses_before_any_backup(self):
        self.commit_local()
        self.env["FAKE_LSOF_CWDS"] = self.target()
        out = self.remove((1,), "--quote", "지워")
        self.assertEqual(out["result"], "refused: in use by claude pid 1000")
        self.assert_untouched(out)
        self.assertFalse(os.path.isdir(os.path.join(self.dir, "archive")))

    def test_the_quote_is_required(self):
        self.commit_local()
        for extra in ((), ("--quote", "  ")):
            self.remove((2,), *extra)
        self.assertTrue(os.path.isdir(self.target()))
        self.assertEqual(self.ops("hk.discarded"), [])
