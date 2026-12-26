"""0.1.198: `foundry state export` and tests/parity/compare.py, which runs two versions of foundry on one recorded state.

Here the harness compares this checkout with itself (it must find nothing) and with a copy that prints one other word (it
must find that). Set FOUNDRY_PARITY_OLD to a checkout of an earlier version to compare against that one."""

import json
import os
import shutil
import stat
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, os.path.join(tf.ROOT, "tests", "parity"))
import compare  # noqa: E402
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


class Stub(unittest.TestCase):
    def test_only_reads_pass(self):
        for tool, args in (("gh", ["pr", "view", "1", "-R", "o/r"]), ("gh", ["api", "repos/o/r/tags"]),
                           ("gh", ["api", "graphql", "-f", "query=query { viewer { login } }"]), ("claude", ["agents", "--json"]),
                           ("git", ["-C", "/x", "rev-parse", "HEAD"]), ("git", ["-C", "/x", "worktree", "list"])):
            self.assertTrue(stub.reads(tool, args), args)
        for tool, args in (("gh", ["pr", "merge", "1"]), ("gh", ["pr", "edit", "1"]), ("gh", ["api", "repos/o/r/issues", "-f", "a=b"]),
                           ("gh", ["api", "graphql", "-f", "query=mutation { x }"]), ("claude", ["stop", "x"]),
                           ("gh", ["api", "graphql", "-f", "query=query A { x } mutation B { y }"]), ("claude", ["--bg"]),
                           ("git", ["-C", "/x", "worktree", "add", "y"]), ("git", ["push"]), ("git", ["branch", "-D", "x"]), ("git", [])):
            self.assertFalse(stub.reads(tool, args), args)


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
