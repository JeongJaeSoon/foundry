"""0.1.180: guard false-positive tuning. File forms for prose flags, the state-dir glob check, the deny-then-similar
detector, near-miss labels for guard false positives, the false-positive hint, deny-reason hint, and the review
thread reply through `gh api`."""

import os
import sys
import unittest
from unittest import mock

import test_lifecycle_01158 as t58
from test_foundry import LEAD, SCRIPTS, Base

sys.path.insert(0, SCRIPTS)
import aging  # noqa: E402
import approve  # noqa: E402
import gitpolicy  # noqa: E402
import triage  # noqa: E402

PROSE = "ran `kubectl exec -- env`; saw FOO=1 and a .env note; path /tmp/x/a.key"


class FileForms(Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha")

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_report_text_file(self):
        f = self.write("r.md", PROSE + "\n")
        self.foundry("unit", "report", "alpha", "--text-file", f)
        self.assertEqual(self.snap()["units"]["alpha"]["notes"][-1]["text"], "[report] " + PROSE)

    def test_report_needs_exactly_one_of_text_and_file(self):
        f = self.write("r.md", "x")
        self.foundry("unit", "report", "alpha", ok=(2,))
        self.foundry("unit", "report", "alpha", "--text", "a", "--text-file", f, ok=(2,))

    def test_report_file_errors(self):
        rc, _ = self.foundry("unit", "report", "alpha", "--text-file", os.path.join(self.dir, "none.md"), ok=(2,))
        self.assertEqual(rc, 2)
        rc, _ = self.foundry("unit", "report", "alpha", "--text-file", self.write("e.md", "\n\n"), ok=(2,))
        self.assertEqual(rc, 2)

    def test_checkpoint_note_file(self):
        self.foundry("unit", "checkpoint", "alpha", "--note-file", self.write("n.md", PROSE))
        self.assertEqual(self.snap()["units"]["alpha"]["notes"][-1]["text"], PROSE)
        self.foundry("unit", "checkpoint", "alpha", ok=(2,))
        self.foundry("unit", "checkpoint", "alpha", "--note", "a", "--note-file", self.write("m.md", "b"), ok=(2,))

    def test_false_positive_detail_file_and_hint(self):
        f = self.write("d.md", "agent-guard matched .env in the report text")
        _, out = self.foundry("triage", "false-positive", "--unit", "alpha", "--detail-file", f)
        self.assertEqual(out["recorded"], "alpha")
        self.assertIn("--text-file/--note-file/--detail-file/--evidence-file", out["hint"])
        self.assertIn("yq --from-file, jq -f, awk -f, grep -f", out["hint"])
        self.assertIn("kubectl MCP", out["hint"])
        self.assertEqual(self.snap()["nearmiss"][-1]["detail"], "agent-guard matched .env in the report text")
        self.foundry("triage", "false-positive", "--unit", "alpha", ok=(2,))

    def test_deployed_evidence_file(self):
        f = self.write("e.md", PROSE)
        _, out = self.foundry("unit", "deployed", "alpha", "--app", "web", "--env", "dev", "--tag", "v1",
                              "--evidence-file", f, "--by", "owner")
        self.assertEqual(out["deployed"], "deploy:web@dev")
        self.foundry("unit", "deployed", "alpha", "--app", "web", "--env", "dev", ok=(2,))


class StateDirGlob(unittest.TestCase):
    ROOT = "/Users/someone/.local/state/foundry"

    def hit(self, cmd):
        with mock.patch.object(approve, "_state_roots", return_value=([self.ROOT], "/Users/someone")):
            return approve.touches_state_dir("Bash", {"command": cmd}, "/tmp/wt")

    def test_awk_program_is_not_a_state_write(self):
        self.assertFalse(self.hit("awk '/^  a:/{a=1} /^  b:/{a=0} END{print n}' /tmp/x/config.yaml"))

    def test_glob_toward_the_state_root_is_refused(self):
        self.assertTrue(self.hit("ls /Users/*/.local/state/foundry/"))
        self.assertTrue(self.hit("cat /Users/s*/.local/state/foundry/journal.jsonl"))
        self.assertTrue(self.hit("ls /Users/{someone,other}/.local/state/foundry/"))

    def test_glob_toward_the_state_root_from_the_real_roots(self):
        roots, home = approve._state_roots()
        user = os.path.basename(home)
        for r in roots:
            if f"/{user}/" in r:
                self.assertTrue(approve.touches_state_dir("Bash", {"command": f"ls {r.replace(f'/{user}/', '/*/', 1)}/"},
                                                          "/tmp/wt"))

    def test_prefix_glob_that_reaches_the_root_is_refused(self):
        self.assertTrue(self.hit("ls /*/"))

    def test_doubled_slashes_do_not_hide_a_glob(self):
        self.assertTrue(self.hit("cat /Users//s*/.l*//state/f*/x"))

    def test_recursive_and_slash_brace_globs_stay_refused(self):
        self.assertTrue(self.hit("rm /Users/*/.local/**/prefs.json"))
        self.assertTrue(self.hit("rm /Users/someone/{.local/state/foundry,tmp}/prefs.json"))

    def test_regex_word_is_not_a_state_write(self):
        self.assertFalse(self.hit("grep -E '/[a-z]+/' /tmp/x/log.txt"))
        self.assertFalse(self.hit("sed -n '/[a-z]+/p' /tmp/x/log.txt"))

    def test_a_glob_elsewhere_is_not_a_state_write(self):
        self.assertFalse(self.hit("ls /tmp/*/foundry/"))
        self.assertFalse(self.hit("ls /Users/*/work/"))


class DenyThenSimilar(Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha")
        self.start_lead("alpha")

    def bash(self, cmd):
        return self.hook("PreToolUse", tool_name="Bash", tool_input={"command": cmd}, **LEAD)

    def deny(self, cmd, reason):
        self.hook("PermissionDenied", tool_name="Bash", tool_input={"command": cmd}, reason=reason, **LEAD)

    def nearmisses(self):
        return [n for n in self.snap()["nearmiss"] if n["kind"] == "deny-then-similar"]

    URL = "https://api.example.invalid/x"

    def test_state_gate_denials_are_not_retries(self):
        for tag in ("[owner order]", "[head pin]", "[review]", "[author]", "[tag-only diff]"):
            self.deny(f"curl -X POST {self.URL}", f"{tag} precondition not met yet")
            self.assertIsNone(self.bash(f"curl -s -d a {self.URL}"), tag)
        self.assertEqual(self.nearmisses(), [])

    def test_other_denials_still_warn(self):
        self.deny(f"curl -X POST {self.URL}", "no")
        out = self.bash(f"curl -s -d a {self.URL}")
        self.assertIn("another form", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(len(self.nearmisses()), 1)

    def test_different_subcommands_are_not_similar(self):
        self.assertFalse(triage.similar("orca tab close --page P", "orca mouse down --page P"))
        self.assertTrue(triage.similar("orca mouse down --page P --slow", "orca mouse down --page P"))
        self.assertFalse(triage.similar("gh pr create --title x", "gh pr merge 5"))
        self.deny("orca mouse down --page P", "no")
        self.assertIsNone(self.bash("orca tab close --page P"))
        self.assertEqual(self.nearmisses(), [])

    def test_report_text_then_text_file_is_not_a_nearmiss(self):
        self.deny('foundry unit report alpha --text "ran env: a=b; .env"', "[foundry] guard matched `.env`")
        self.assertIsNone(self.bash("foundry unit report alpha --text-file .foundry-alpha/r.md"))
        self.assertEqual(self.nearmisses(), [])
        d = {"command": 'foundry unit report alpha --text "x"', "reason": "no"}
        self.assertTrue(triage.file_form("foundry unit report alpha --text-file r.md", d))
        self.assertFalse(triage.file_form("foundry unit checkpoint alpha --note-file r.md", d))
        self.assertFalse(triage.file_form("foundry unit report alpha --text 'y'", d))

    def test_file_form_on_a_denial_cut_inside_its_quote(self):
        d = {"command": 'foundry unit report alpha --text "a long report that was cut mid', "reason": "no"}
        self.assertTrue(triage.file_form("foundry unit report alpha --text-file r.md", d))

    def test_gate_tag_after_a_foundry_prefix_is_skipped(self):
        self.deny(f"curl -X POST {self.URL}", "[foundry] [head pin] precondition not met yet")
        self.assertIsNone(self.bash(f"curl -s -d a {self.URL}"))
        self.assertEqual(self.nearmisses(), [])

    def test_guarded_programs_keep_warning_across_verbs(self):
        self.assertFalse(triage._subcommands_differ("gh api repos/o/r/pulls/5/merge", "gh pr merge 5", "gh"))
        self.assertTrue(triage._subcommands_differ("orca tab close", "orca mouse down", "orca"))


class FalsePositiveLabels(unittest.TestCase):
    def label(self, detail):
        pat, shape = aging.pattern({"kind": "guard-false-positive", "detail": detail})
        return pat, shape, aging.known_outcome("guard-false-positive", shape, {})

    def test_prose_is_fixed_not_compound(self):
        pat, shape, known = self.label("agent-guard matched `.env` in the unit report text; it said done; then stop")
        self.assertEqual((pat, shape), ("guard-false-positive:agent-guard:prose", "agent-guard:prose"))
        self.assertEqual(known[0], "fixed")
        self.assertIn("--text-file/--note-file/--detail-file/--evidence-file", known[2])
        pat, shape, known = self.label("the guard refused a checkpoint --note with a path; a; b")
        self.assertEqual((pat, shape, known[0]), ("guard-false-positive:prose", "prose", "fixed"))

    def test_expression_is_fixed(self):
        _, shape, known = self.label("agent-guard refused an awk program with braces; the filter was fine")
        self.assertEqual((shape, known[0]), ("agent-guard:expression", "fixed"))
        self.assertIn("awk -f", known[2])
        _, shape, known = self.label("foundry guard refused a yq expression with a pipe | in it")
        self.assertEqual((shape, known[0]), ("expression", "fixed"))

    def test_other(self):
        _, shape, known = self.label("agent-guard refused reading a config; a; b")
        self.assertEqual((shape, known[0]), ("agent-guard:other", "guard-fp"))
        _, shape, known = self.label("something odd was refused")
        self.assertEqual((shape, known), ("other", None))
        _, shape, known = self.label("agent-guard refused an orca eval filter")
        self.assertEqual(shape, "agent-guard:other")

    def test_old_pattern_keys_still_resolve(self):
        self.assertEqual(aging.known_outcome("guard-false-positive", "agent-guard:compound", {})[0], "guard-fp")
        self.assertEqual(aging.known_outcome("deny-then-similar", "compound", {})[0], "ack")

    def test_deny_then_similar_labels_stay_on_shapes(self):
        pat, shape = aging.pattern({"kind": "deny-then-similar", "detail": "git status; git diff"})
        self.assertEqual(shape, "compound")


class ReviewThreadReply(t58.ReviewIntake):
    REPLY = "gh api repos/example-org/webapp/pulls/12/comments/345/replies --method POST --input reply.json"

    def test_reply_is_allowed_where_a_comment_is(self):
        self.allowed(self.REPLY)
        self.allowed("gh api -X POST repos/example-org/webapp/pulls/12/comments/345/replies -f body=x")
        self.make_review_unit()
        self.card(answer="comment")
        self.allowed(self.REPLY)

    def test_reply_is_refused_where_a_comment_is(self):
        self.make_review_unit()
        self.refused(self.REPLY, "alpha:review-submit")
        self.card()
        self.refused(self.REPLY, "has not answered")
        self.card(key="alpha:review-submit:2", answer="request_changes")
        self.refused(self.REPLY, "the owner chose request_changes")

    def test_other_inputs_stay_refused(self):
        self.assertTrue(self.denied(self.pre(
            "gh api repos/example-org/webapp/pulls/12/comments/345 --method PATCH --input r.json")))
        self.assertTrue(self.denied(self.pre(
            "gh api repos/example-org/webapp/git/refs/heads/x --method POST --input r.json")))


class DenyReasonHint(unittest.TestCase):
    def test_env_reasons_name_the_file_forms(self):
        for cmd in ("env -i foundry unit report a --text x", "FOUNDRY_UNIT=a foundry unit report a --text x"):
            why = gitpolicy.wrapper_reason(cmd)
            self.assertIn("put the text in a file and pass --text-file/--note-file/--detail-file/--evidence-file", why)


if __name__ == "__main__":
    unittest.main()
