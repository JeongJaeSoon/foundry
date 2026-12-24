"""0.1.197: the PreToolUse hook signs every text posted to GitHub through gh, in every session. Each case runs the real
hook, then the command it returns in bash and zsh with a fake gh that prints the texts GitHub would get."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import gitpolicy  # noqa: E402
import prefs  # noqa: E402

SIG = "![made by a test](https://example.com/sig.png)"
SIGNED = f"\n\n{SIG}"
TEXT = "🤖 made by a test"
SHELLS = [s for s in ("bash", "zsh") if shutil.which(s)]
FAKE_GH = r'''#!/usr/bin/env python3
import json, sys
a, got, i = sys.argv[1:], [], 0
def read(p):
    return sys.stdin.read() if p == "-" else open(p, encoding="utf-8").read()
while i < len(a):
    flag, eq, val = a[i].partition("=") if a[i].startswith("--") else (a[i], "", "")
    if flag in ("--body", "-b", "--body-file", "-F", "-f", "--field", "--raw-field", "--input", "--title", "-t"):
        if not eq:
            i += 1
            val = a[i]
        if a[0] == "api" and flag in ("-f", "-F", "--field", "--raw-field"):
            k, _, v = val.partition("=")
            if flag in ("-F", "--field") and v.startswith("@"):
                v = read(v[1:])
            got.append([k, v])
        elif flag == "--input":
            got.append(["input", json.loads(read(val))])
        elif flag in ("--body", "-b"):
            got.append(["body", val])
        elif flag in ("--body-file", "-F"):
            got.append(["body", read(val)])
    i += 1
print(json.dumps({"argv": a, "got": got}))
'''


class GitHubSignature(tf.Base):
    def setUp(self):
        super().setUp()
        self.set_prefs()
        self.session = "plain"  # no foundry session: the owner's ordinary ones are signed too
        self.work = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.bin = os.path.join(self.dir, "fakebin")
        os.makedirs(self.bin)
        gh = os.path.join(self.bin, "gh")
        with open(gh, "w") as f:
            f.write(FAKE_GH)
        os.chmod(gh, 0o755)

    def set_prefs(self, **github):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump({"sync": {"comment_footer": TEXT, "github": {"footer": SIG, **github}}}, f)

    def file(self, text, name="body.md"):
        path = os.path.join(self.work, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def rewritten(self, cmd, **ti):
        out = self.hook("PreToolUse", raw=True, tool_name="Bash", tool_input={"command": cmd, **ti}, cwd=self.work,
                        session_id=self.session)
        hso = (out or {}).get("hookSpecificOutput") or {}
        self.assertNotIn("permissionDecision", hso)
        if "updatedInput" in hso:
            self.assertEqual({k: v for k, v in hso["updatedInput"].items() if k != "command"}, ti)
            return hso["updatedInput"]["command"]
        return None

    def run_in(self, shell, cmd):
        r = subprocess.run([shell, "-c", cmd], cwd=self.work, capture_output=True, text=True,
                           env={**os.environ, "PATH": self.bin + os.pathsep + os.environ["PATH"]})
        self.assertEqual(r.returncode, 0, r.stderr)
        return [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")]

    def posted(self, cmd):
        """What gh gets from the hook's command, the same in every shell; the other arguments are untouched."""
        new = self.rewritten(cmd)
        self.assertIsNotNone(new, cmd)
        runs = [self.run_in(s, new) for s in SHELLS]
        self.assertTrue(all(r == runs[0] for r in runs), runs)
        return [g for call in runs[0] for g in call["got"]]

    def body(self, cmd):
        (_, value), = [g for g in self.posted(cmd) if g[0] == "body"]
        return value

    def unsigned(self, cmd):
        self.assertIsNone(self.rewritten(cmd), cmd)

    # ---- the commands ----

    def test_an_inline_body_of_every_command(self):
        for call in ("pr create --title t", "pr edit 5", "pr comment 5", "pr review 5 --comment", "issue create -t t",
                     "issue edit 5", "issue comment 5"):
            for flag in ("--body 'it is done'", '-b "it is done"', "--body='it is done'"):
                self.assertEqual(self.body(f"gh {call} -R o/r {flag}"), "it is done" + SIGNED)
        self.assertEqual(self.body("gh pr comment 5 --body done --edit-last"), "done" + SIGNED)
        self.assertEqual(self.body("GH_TOKEN=x gh pr comment 5 --body \"cost \\$5 'q'\""), "cost $5 'q'" + SIGNED)

    def test_a_body_file_is_copied_never_changed(self):
        path = self.file("step one\n", "it's a body.md")
        for form in ("--body-file {}", "-F {}", "--body-file={}"):
            for name in ('"it\'s a body.md"', '"' + path + '"'):
                self.assertEqual(self.body("gh pr create -t t " + form.format(name)), f"step one{SIGNED}\n")
        with open(path) as f:
            self.assertEqual(f.read(), "step one\n")
        a, b = (self.rewritten(f'gh pr comment 5 -F "{path}"') for _ in range(2))
        self.assertEqual(a, b)  # asked again, the command is the same
        copy = next(w for w in shlex.split(a) if "foundry-signed" in w)
        self.assertEqual(os.stat(copy).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(copy)).st_mode & 0o777, 0o700)

    def test_heredocs(self):
        body = 'a "b" $c `d` (e) it\'s\n\n- f'
        sub = f"\"$(cat <<'EOF'\n{body}\nEOF\n)\""
        self.assertEqual(self.body(f"gh pr create --title t --body {sub} --draft"), body + SIGNED)
        self.assertEqual(self.body(f"gh pr create --title t --body-file - <<'EOF'\n{body}\nEOF"), body + SIGNED + "\n")
        self.assertEqual(self.body(f"cat > new.md <<'EOF'\n{body}\nEOF\ngh pr create --body-file new.md"),
                         body + SIGNED + "\n")
        with open(os.path.join(self.work, "new.md")) as f:
            self.assertEqual(f.read(), body + "\n")
        self.file("from a file\n")
        self.assertEqual(self.body('gh pr comment 5 --body "$(cat body.md)"'), "from a file" + SIGNED)

    def test_review_replies_through_the_api(self):
        path = self.file("fixed\n")
        reply = "gh api repos/o/r/pulls/5/comments/9/replies"
        self.assertEqual(self.body(f"{reply} -f body='fixed'"), "fixed" + SIGNED)
        self.assertEqual(self.body(f"{reply} -F body=@body.md"), f"fixed{SIGNED}\n")
        self.assertEqual(self.body(f"{reply} --field=body=@{path}"), f"fixed{SIGNED}\n")
        self.assertEqual(self.body("gh api -X PATCH 'repos/{owner}/{repo}/issues/comments/9' -f body=fixed"),
                         "fixed" + SIGNED)
        q = ("mutation($body: String!) { addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: \"T\", "
             "body: $body}) { comment { url } } }")
        self.assertEqual(self.body(f"gh api graphql -f query='{q}' -F body=@body.md"), f"fixed{SIGNED}\n")

    def test_an_api_input_file(self):
        review = {"event": "COMMENT", "body": "see below", "comments": [
            {"path": "a.py", "line": 3, "body": "한글 `x`"}, {"path": "b.py", "line": 4, "body": f"ok{SIGNED}"}]}
        path = self.file(json.dumps(review), "review.json")
        (_, got), = self.posted("gh api repos/o/r/pulls/5/reviews --input review.json")
        want = json.loads(json.dumps(review))
        want["body"] += SIGNED
        want["comments"][0]["body"] += SIGNED
        self.assertEqual(got, want)
        with open(path) as f:
            self.assertEqual(json.load(f), review)
        doc = json.dumps({"body": "x\ny"})
        self.assertEqual(self.posted(f"gh api repos/o/r/issues/5/comments --input - <<'EOF'\n{doc}\nEOF"),
                         [["input", {"body": "x\ny" + SIGNED}]])

    # ---- chains, and what is not certain ----

    def test_a_chain_keeps_its_other_parts(self):
        self.file("x\n")
        got = self.rewritten("cd . && gh pr comment 5 --body 'one' 2>&1 | tail -1; gh pr comment 6 -b \"$V\" # gh pr\n"
                             "gh issue comment 7 --body two")
        self.assertEqual(got.count(SIG), 2)
        self.assertTrue(got.startswith("cd . && gh pr comment 5 --body 'one''"))
        self.assertIn("' 2>&1 | tail -1; gh pr comment 6 -b \"$V\" # gh pr\ngh issue comment 7 --body two'", got)
        os.makedirs(os.path.join(self.work, "sub"))
        self.file("in sub\n", "sub/s.md")
        self.assertEqual(self.body("cd sub && gh pr comment 5 -F s.md"), f"in sub{SIGNED}\n")

    def test_what_is_not_certain_stays_as_it_is(self):
        self.file("x\n")
        for cmd in ('gh pr comment 5 --body "$BODY"', 'gh pr comment 5 --body "at `date`"', "gh pr comment 5 --body a*",
                    "gh pr comment 5 --body $(cat body.md)", 'gh pr comment 5 --body "$(make text)"',
                    "gh pr comment 5 --body $'a\\nb'", "gh pr comment 5 -bdone", "gh pr comment 5 --body a --body b",
                    "gh pr comment 5 --body-file missing.md", "make body.md && gh pr comment 5 --body-file body.md",
                    "echo new > body.md; gh pr comment 5 -F body.md", "sed -i s/x/y/ body.md && gh pr comment 5 -F body.md",
                    "echo hi | gh pr comment 5 --body-file -", "cat <<EOF | gh pr comment 5 -F -\nhi\nEOF",
                    "gh pr comment 5 --body-file - <<EOF\nat $(date)\nEOF", "gh pr comment 5 --body 'open",
                    "if true; then cd /; fi; gh pr comment 5 -F body.md", "gh pr checkout 5 && gh pr comment 5 -F body.md",
                    "diff <(gh pr view 5) x && gh pr comment 5 --body a", "gh api repos/o/r/issues/5/comments --input body.md",
                    'gh api repos/o/r/issues/5/comments -f body="$B"', "gh api -X \"$M\" repos/o/r/issues/5/comments -f body=a"):
            self.unsigned(cmd)

    def test_a_gh_command_that_is_only_text_is_not_touched(self):
        for cmd in ("cat > doc.md <<'EOF'\ngh pr comment 5 --body 'x'\nEOF", "echo \"gh pr comment 5 --body 'x'\"",
                    "git commit -m \"run gh pr comment 5 --body 'x'\"", "# gh pr comment 5 --body x"):
            self.unsigned(cmd)

    def test_calls_that_post_no_text(self):
        for cmd in ("gh pr view 5", "gh pr merge 5 --squash --body 'commit text'", "gh pr review 5 --approve",
                    "gh pr create --fill", "gh pr edit 5 --add-label x", "gh api repos/o/r/pulls/5/comments",
                    "gh api -X GET repos/o/r/issues -f body=x", "gh api -X PUT repos/o/r/pulls/5/merge -f body=x",
                    "gh api repos/o/r/git/tags -f body=x", "gh api graphql -f query='query { viewer { login } }' -f body=x",
                    "gh pr edit 5 --title --body"):
            self.unsigned(cmd)

    # ---- never twice, never on these ----

    def test_no_second_signature(self):
        for sig in (SIG, TEXT, "🤖 Claude Code が作成", "![made by a test](https://example.com/old/sig.png)",
                    "🤖 Generated with [Claude Code](https://claude.com/claude-code)", "Generated with Claude Code"):
            for tail in ("", "\n", "\n\n<!-- marker -->\n"):
                self.file(f"done\n\n{sig}{tail}")
                self.unsigned("gh pr comment 5 --body-file body.md")
        self.unsigned(self.rewritten("gh pr comment 5 --body done"))
        self.assertEqual(self.body(f"gh pr comment 5 --body 'not at the end: {SIG} here'"),
                         f"not at the end: {SIG} here" + SIGNED)

    def test_bot_commands_and_empty_bodies(self):
        for body in ("@coderabbitai approve", "@coderabbitai full review", "@dependabot rebase", "/retest", "", " "):
            self.unsigned(f"gh pr comment 5 --body '{body}'")
        for body in ("@coderabbitai この指摘は対応済みです", "@someone please look", "@coderabbitai approve\n\nfixed it all"):
            self.assertEqual(self.body(f"gh pr comment 5 --body '{body}'"), body + SIGNED)
        self.file("x" * 65530)
        self.unsigned("gh pr comment 5 --body-file body.md")  # GitHub would refuse it signed

    def test_repositories_the_owner_leaves_out(self):
        self.set_prefs(unsigned_repos=["skip/*"])
        for cmd in ("gh pr comment 5 -R skip/r --body a", "gh pr comment 5 --repo=github.com/Skip/r --body a",
                    "gh pr comment https://github.com/skip/r/pull/5 --body a", "gh api repos/skip/r/issues/5/comments -f body=a",
                    "gh pr comment 5 --body a", 'gh pr comment 5 -R "$R" --body a'):  # the last two: not known
            self.unsigned(cmd)
        self.assertEqual(self.body("gh pr comment 5 -R o/r --body a"), "a" + SIGNED)
        subprocess.run(["git", "init", "-q", self.work], check=True)
        subprocess.run(["git", "-C", self.work, "remote", "add", "origin", "git@github.com:o/r.git"], check=True)
        self.assertEqual(self.body("gh pr comment 5 --body a"), "a" + SIGNED)
        self.assertTrue(prefs.validate({"sync": {"github": {"unsigned_repos": "o/r"}}}))

    def test_an_approve_body_keeps_its_commit(self):
        sha = "0123456789ab"
        argv = gitpolicy.segments(self.rewritten(f"gh pr review 5 -R o/r --approve --body 'approved at {sha}'"))[0]
        self.assertIn(sha, gitpolicy._flag_value(argv, "--body"))

    def test_a_foundry_session_is_signed_too_and_a_refusal_wins(self):
        self.session = "S1"
        self.file("x\n")
        self.assertEqual(self.body("gh pr comment 5 -R o/r --body-file body.md"), f"x{SIGNED}\n")
        out = self.hook("PreToolUse", raw=True, tool_name="Bash", cwd=self.work,
                        tool_input={"command": "git status && gh pr comment 5 -R o/r --body a"})
        self.assertTrue(self.denied(out), out)
        self.assertNotIn("updatedInput", out["hookSpecificOutput"])


if __name__ == "__main__":
    import unittest
    unittest.main()
