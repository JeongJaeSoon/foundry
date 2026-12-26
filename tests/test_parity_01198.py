"""0.1.198: `foundry state export` and tests/parity/compare.py, which runs two versions of foundry on one recorded state.

Here the harness compares this checkout with itself (it must find nothing) and with a copy that prints one other word (it
must find that). Set FOUNDRY_PARITY_OLD to a checkout of an earlier version to compare against that one."""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import test_foundry as tf

sys.path.insert(0, os.path.join(tf.ROOT, "tests", "parity"))
import compare  # noqa: E402
import jail  # noqa: E402
import stub  # noqa: E402

AT = "2026-11-18T12:00:00+09:00"
# What the made-up state makes one stream pass say (docs/watch-behaviour.md); a line lost here is a behaviour lost.
SAID = ("event red report: PR opened", "event asked outbox: Slack review-remind", "event timer time:", "event conflict pr-conflict:",
        "event _foreman housekeeping:", "github: API budget low", "pr example-org/app#2 (red): OPEN review=REVIEW_REQUIRED ci=failure",
        "pr example-org/app#7 (merged): MERGED", "scheduled ask ob-10 should be out since", "owner card d-0002 (close / reassign",
        "no live unit: owner card d-0003 (adopt / drop)", "session lead-red (red): running -> lost", "crons recreate now: 1",
        "foreman restart needed", "cards due (1): d-1", "launch ready-1 (", "unit bare is queued with no repo",
        "unit nobody waiting_others waits on nothing", "unit question waiting_owner waits on nothing", "sync obs: 1 unit(s) behind",
        "outbox review-ask due: 2 for U1")


needs_jail = unittest.skipUnless(shutil.which("sandbox-exec"), "compare.py needs sandbox-exec (macOS)")


@needs_jail
class Parity(unittest.TestCase):
    def run_it(self, old, new, ats=(AT,)):
        log = []
        checked, bad, said = compare.compare(old, new, list(ats), say=log.append)
        return checked, bad, said, "\n".join(log)

    def test_the_same_version_gives_no_difference_and_the_state_says_most_lines(self):
        checked, bad, said, log = self.run_it(os.environ.get("FOUNDRY_PARITY_OLD") or tf.ROOT, tf.ROOT)
        self.assertEqual((checked, bad), (len(compare.COMMANDS), 0), log)
        first, steady, again = (said[(AT, n)] for n in range(3))
        for words in SAID:
            self.assertIn(words, first)
        self.assertEqual(first.count("event red report:"), 1)
        self.assertIn("event red report:", steady)  # `--once` says it but does not record that it did
        self.assertEqual(again, "")  # the steady stream does: re-armed for the same foreman, it repeats nothing

    def test_a_changed_line_is_found(self):
        other = os.path.join(compare.SCRATCH, f"parity-other-{os.getpid()}")
        self.addCleanup(shutil.rmtree, other, True)
        shutil.copytree(tf.ROOT, other, ignore=lambda d, ns: [n for n in ns if n in ("tests", ".git", "docs", "__pycache__")
                                                              or n.startswith(".foundry-")])
        p = os.path.join(other, "scripts", "watchers.py")
        with open(p) as f:
            text = f.read()
        with open(p, "w") as f:
            f.write(text.replace("a slot is free", "a slot is open"))
        _, bad, _, log = self.run_it(tf.ROOT, other)
        self.assertGreater(bad, 0)
        self.assertIn("a slot is open", log)


@needs_jail
class Jail(unittest.TestCase):
    """2026-12-27: a comparison deleted drafts from real worktrees, because only gh, claude and git had stand-ins."""

    def setUp(self):
        # Below the test session's own directory, which test_foundry removes at exit.
        self.base = os.path.realpath(tempfile.mkdtemp(dir=tf.SESSION_DIR, prefix="jail-"))
        self.work = os.path.join(self.base, "work")
        self.draft = os.path.join(self.base, "other", ".foundry-x", "note.md")
        os.makedirs(self.work)
        os.makedirs(os.path.dirname(self.draft))
        with open(self.draft, "w") as f:
            f.write("draft")

    def test_the_proof_holds_with_the_jail_and_fails_without_it(self):
        self.assertTrue(jail.proven(self.work))
        self.assertFalse(jail.proven(self.work, lambda argv, work: argv))
        self.assertFalse(jail.proven(self.work, lambda argv, work: jail.wrap(argv, work, network=True)))
        self.assertFalse(jail.proven(self.work, lambda argv, work: None))

    def test_foundrys_own_delete_step_cannot_reach_out(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import housekeep; "
                "housekeep._drop(sys.argv[2], ['.foundry-x/note.md'])")
        argv = [sys.executable, "-B", "-c", code, tf.SCRIPTS, os.path.join(self.base, "other")]
        r = subprocess.run(jail.wrap(argv, self.work), capture_output=True, text=True)
        self.assertIn("PermissionError", r.stderr)
        self.assertTrue(os.path.exists(self.draft))
        # The same step does delete once the draft lies inside the allowed directory: the jail is what stopped it.
        subprocess.run(jail.wrap(argv, self.base), check=True)
        self.assertFalse(os.path.exists(self.draft))

    def test_nothing_starts_without_the_proof(self):
        with mock.patch.object(jail, "proven", return_value=False), mock.patch.object(compare.subprocess, "run") as run:
            with self.assertRaises(compare.Refused):
                compare.compare(tf.ROOT, tf.ROOT, [AT], say=lambda x: None)
        run.assert_not_called()


@needs_jail
class Recorded(tf.Base):
    """A state as `foundry state export` writes it, naming a finished unit's worktree below the owner's home. That home is
    a directory of this test, named in HOME; the whole of it is removed with the test session's directory."""

    def setUp(self):
        super().setUp()
        own = os.path.realpath(tempfile.mkdtemp(dir=tf.SESSION_DIR, prefix="recorded-"))
        self.home, self.out = os.path.join(own, "home"), os.path.join(own, "export")
        self.wt = os.path.join(self.home, "work", "wt", "app", "finished")
        os.makedirs(os.path.join(self.wt, ".foundry-finished"))
        with open(os.path.join(self.wt, ".foundry-finished", "note.md"), "w") as f:
            f.write("the owner's draft")
        self.env["HOME"] = self.home
        with open(os.path.join(self.dir, "repos.json"), "w") as f:
            json.dump({"app": {"path": "~/work/app", "default_branch": "main", "slug": "example-org/app"}}, f)
        self.record("unit.new", id="finished", title="Finished", kind="project", repo="app")
        self.record("unit.worktree", id="finished", repo="app", branch="foundry/finished", path=self.wt)
        self.record("unit.status", id="finished", status="done")
        self.foundry("state", "export", self.out, "--by", "owner")

    def tree(self):
        return {p: os.stat(p).st_mtime_ns for d, subs, ns in os.walk(self.home) for p in (os.path.join(d, n) for n in subs + ns)}

    def run_it(self, gh):
        """[(warm-up?, what a command left)] and the log, after checking that the home did not change."""
        before, seen, foundry, log = self.tree(), [], compare.Pass.foundry, []

        def spy(p, cmd, roots):
            seen.append((p.record, foundry(p, cmd, roots)))
            return seen[-1][1]
        with mock.patch.dict(os.environ, HOME=self.home), mock.patch.object(compare, "COMMANDS", compare.COMMANDS[:2]), \
                mock.patch.object(compare.Pass, "foundry", spy):
            checked, bad, _ = compare.compare(tf.ROOT, tf.ROOT, [AT], self.out, gh=gh, say=log.append)
        self.assertEqual((checked, bad), (2, 0), "\n".join(log))
        self.assertEqual(self.tree(), before)
        self.assertEqual([warm for warm, _ in seen], [True, True, False, False, False, False])
        return seen, "\n".join(log)

    def test_the_passes_work_on_stand_ins_and_the_home_stays_as_it_was(self):
        seen, log = self.run_it([sys.executable, "-c", "import sys; sys.exit(1)"])
        self.assertIn("failed (pr view)", log)  # said, so that two versions that both got no answer do not look compared
        for warm, got in seen:
            self.assertNotIn(self.home, "".join(got.values()))
            self.assertIn("<HOME>/work/wt/app/finished", got["file journal.jsonl"])
            self.assertNotIn("REFUSED", got["calls"])
            if not warm:
                self.assertNotIn("NOT ON THE TAPE", got["calls"])

    def test_the_cleanup_of_a_merged_unit_runs_on_the_stand_in_only(self):
        merged = json.dumps({"state": "MERGED", "number": 1, "url": "https://github.com/example-org/app/pull/1", "headRefOid": "0" * 40})
        seen, _ = self.run_it([sys.executable, "-c", f"import sys; print({merged!r}) if sys.argv[1:3] == ['pr', 'view'] else sys.exit(1)"])
        for _, got in seen:
            self.assertNotIn("note.md", got["worktree files"], got.get("file reclaim.json"))  # what deleted real drafts on 2026-12-27
            self.assertIn('"hk.done"', got["file journal.jsonl"])


class Stub(unittest.TestCase):
    def test_only_reads_pass(self):
        for args in (["pr", "view", "1", "-R", "o/r"], ["api", "repos/o/r/tags"], ["api", "repos/o/r/tags", "-i"],
                     ["api", "graphql", "-f", "query=query { viewer { login } }"]):
            self.assertTrue(stub.reads(args), args)
        for args in (["pr", "merge", "1"], ["pr", "edit", "1"], ["api", "repos/o/r/issues", "-f", "a=b"], ["api", "x", "-XPOST"],
                     ["api", "x", "--method=DELETE"], ["api", "graphql", "-f", "query=mutation { x }"], [],
                     ["api", "graphql", "-f", "query=query A { x } mutation B { y }"]):
            self.assertFalse(stub.reads(args), args)


class Export(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        for name in ("watch-github.json", "gateway-env.json", "enforce.log"):
            with open(os.path.join(self.dir, name), "a") as f:
                f.write("{}")
        os.makedirs(os.path.join(self.dir, "owner-nonce"), exist_ok=True)
        self.out = os.path.join(tf.SESSION_DIR, f"export-{os.path.basename(self.dir)}")
        self.addCleanup(shutil.rmtree, self.out, True)

    def state(self):
        out = {}
        for name in os.listdir(self.dir):
            p = os.path.join(self.dir, name)
            if os.path.isfile(p) and name != ".lock":
                with open(p, "rb") as f:
                    out[name] = f.read()
        return out

    def test_a_copy_of_the_listed_files_and_the_state_untouched(self):
        self.foundry("unit", "show", "alpha")  # whatever a first read writes (prefs.materialized) is written
        before = self.state()
        _, res = self.foundry("state", "export", self.out, "--by", "owner")
        self.assertEqual(self.state(), before)
        self.assertEqual(res["files"], sorted(os.listdir(self.out)))
        self.assertLessEqual({"journal.jsonl", "snapshot.json", "watch-github.json"}, set(res["files"]))
        for name in ("gateway-env.json", "enforce.log", "owner-nonce"):
            self.assertNotIn(name, res["files"])
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o700)
        with open(os.path.join(self.out, "snapshot.json")) as f:
            self.assertIn("alpha", json.load(f)["units"])

    def test_it_never_writes_over_anything_or_into_the_state(self):
        os.makedirs(self.out)
        for dest in (self.out, os.path.join(self.dir, "copy"), self.dir, os.path.join(self.out, "no", "such")):
            self.foundry("state", "export", dest, ok=(2,))
        self.assertEqual(os.listdir(self.out), [])

    def test_a_foundry_session_may_not_run_it(self):
        for role in ("foreman", "line-lead"):
            self.env.update(FOUNDRY_ROLE=role, FOUNDRY_SESSION="1")
            self.foundry("state", "export", self.out, ok=(2,))
        self.assertFalse(os.path.exists(self.out))


if __name__ == "__main__":
    unittest.main()
