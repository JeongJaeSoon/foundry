"""0.1.195: the low-risk class. Code reads the diff; the merge gate takes only its record at this head, merge base and rules,
off until the owner turns it on, and never without a review, green checks and a CLEAN state."""

import json
import os
import sys
import unittest

import test_gitpolicy
from test_foundry import SCRIPTS

sys.path.insert(0, SCRIPTS)
import prefs  # noqa: E402
import risk  # noqa: E402

SLUG = "example-org/deploy-infra"  # *-infra is in the fixture's merge.owner_repos
PY = "import os\n\n\ndef f(a):\n    # old note\n    return a + 1  # tail\n"
VALUES = ("app:\n  image: registry.example.com/app:v1\n  replicas: 2\n  flags:\n    beta: false\n  auditLog:\n"
          "    enabled: true\n  script: |\n    # not a comment\n    run\n")


class Comments(unittest.TestCase):
    def py(self, old, new):
        return risk.comment_only("a.py", old, new)

    def yml(self, old, new):
        return risk.comment_only("a.yaml", old, new)

    def test_python(self):
        self.assertIsNone(self.py(PY, PY.replace("# old note", "# a better note")))
        self.assertIsNone(self.py(PY, PY.replace("  # tail", "")))
        self.assertIsNotNone(self.py(PY, PY.replace("a + 1", "a + 2")))
        doc = 'def f():\n    """# x"""\n'
        self.assertIsNotNone(self.py(doc, doc.replace("# x", "# y")))  # a docstring is content
        text = 's = """\n# x\n"""\n'
        self.assertIsNotNone(self.py(text, text.replace("# x", "# y")))
        self.assertIsNotNone(self.py("def f(:\n", "def f(:\n# x\n"))

    def test_comments_tools_act_on(self):
        for note in ("# noqa: E501", "# type: ignore", "# nosec", "# pragma: no cover", "# gitleaks:allow", "#!/bin/sh",
                     "# -*- coding: latin-1 -*-"):
            self.assertIsNotNone(self.py("x = 1\n", f"{note}\nx = 1\n"), note)
        for note in ('# {"$imagepolicy": "a:b"}', "# renovate: datasource=x", "# {{ include \"x\" . }}", "# checkov:skip=CKV_1"):
            self.assertIsNotNone(self.yml("a: 1\n", f"{note}\na: 1\n"), note)
        moved = "x = 1  # noqa\ny = 2\n"
        self.assertIsNotNone(self.py(moved, "x = 1\ny = 2  # noqa\n"))

    def test_yaml(self):
        base = "# top\na: 1\nb:\n  # in\n  c: 2\n"
        self.assertIsNone(self.yml(base, base.replace("# in", "# inside")))
        self.assertIsNone(self.yml(base, base.replace("# top\n", "")))
        self.assertIsNotNone(self.yml(base, base.replace("c: 2", "c: 3")))
        self.assertIsNotNone(self.yml(base, base.replace("a: 1", "a: 1 # x")))  # whole comment lines only
        for block in ("run: |\n  # x\n  go\n", "- run: >-\n    # x\n    go\n", "|\n  # x\n", "a: 'one\n  # x\n  two'\n",
                      "a: \"one\n  # x\n  two\"\n", "a: |{{ x }}\n  # x\n"):
            self.assertIsNotNone(self.yml(block, block.replace("# x", "# y")), block)
        after = "run: |\n  go\n# x\nb: 1\n"
        self.assertIsNone(self.yml(after, after.replace("# x", "# y")))

    def test_other_languages_are_not_judged(self):
        self.assertIsNotNone(risk.comment_only("a.ts", "// a\n", "// b\n"))


class DevValues(unittest.TestCase):
    def check(self, *swap, text=VALUES):
        return risk.values_only("dev/values.yaml", text, text.replace(*swap))

    def test_plain_values_of_existing_keys(self):
        self.assertIsNone(self.check("replicas: 2", "replicas: 3"))
        self.assertIsNone(self.check("beta: false", "beta: true"))
        self.assertIsNone(self.check("app:v1", "app:v2"))

    def test_everything_else(self):
        for old, new in (("registry.example.com/app:v1", "evil.example.com/app:v1"), ("enabled: true", "enabled: false"),
                         ("  replicas: 2\n", ""), ("replicas: 2", "replicas: 2\n  more: 1"), ("replicas: 2", "copies: 2"),
                         ("replicas: 2", "replicas: *x"), ("replicas: 2", "replicas: {a: 1}"), ("    run\n", "    rm\n"),
                         ("replicas: 2", 'replicas: "{{ .x }}"')):
            self.assertIsNotNone(self.check(old, new), (old, new))
        for kind in ("Secret", "NetworkPolicy", "ClusterRoleBinding", "Service", "PersistentVolumeClaim"):
            self.assertIsNotNone(self.check("replicas: 2", "replicas: 3", text=f"kind: {kind}\n{VALUES}"), kind)
        self.assertIsNone(self.check("replicas: 2", "replicas: 3", text=f"kind: Deployment\n{VALUES}"))


class Gate(test_gitpolicy.GitPolicy):
    for _name in [n for n in dir(test_gitpolicy.GitPolicy) if n.startswith("test_")]:
        locals()[_name] = None  # the harness only

    def setUp(self):
        super().setUp()
        p = os.path.join(self.dir, "repos.json")
        with open(p) as f:
            repos = json.load(f)
        repos["deploy-infra"] = {"path": self.main, "remote": "origin", "default_branch": "main", "slug": SLUG}
        with open(p, "w") as f:
            json.dump(repos, f)
        self.commit("base", {"README.md": "# a\n", "docs/authentication.md": "x\n", "agents/lead.md": "do\n",
                             "prod/app/values.yaml": "# note\nreplicas: 2\n", "dev/app/values.yaml": VALUES,
                             "dev/app/iam.yaml": "a: 1\n"}, branch="main")
        self.git("-C", self.main, "push", "origin", "main")
        self.n = 0

    def commit(self, msg, files, branch):
        for path, text in files.items():
            full = os.path.join(self.main, path)
            if text is None:
                os.remove(full)
                continue
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w") as f:
                f.write(text)
        self.git("-C", self.main, "add", "-A")
        self.git("-C", self.main, "commit", "-m", msg)
        return self.git("-C", self.main, "rev-parse", "HEAD").stdout.strip()

    def pr(self, files, **gh):
        """A PR with these files, its head on refs/pull/<n>/head as GitHub keeps it, approved and CLEAN unless told."""
        self.n += 1
        n, base = self.n, self.git("-C", self.main, "rev-parse", "origin/main").stdout.strip()
        self.git("-C", self.main, "checkout", "-q", "-B", f"pr{n}", "origin/main")
        head = self.commit(f"pr{n}", files, f"pr{n}")
        self.git("-C", self.main, "push", "-q", "-f", "origin", f"pr{n}:refs/pull/{n}/head")
        self.git("-C", self.main, "checkout", "-q", "main")
        self.view(n, head, base, files, **gh)
        return n, head

    def view(self, n, head, base, files, **gh):
        with open(self.env["FAKE_GH_DATA"]) as f:
            data = json.load(f)
        data[f"{SLUG}#{n}"] = {"headRefOid": head, "baseRefName": "main", "state": "OPEN", "reviewDecision": "APPROVED",
                               "mergeStateStatus": "CLEAN", "latestReviews": [], "files": [{"path": p} for p in files],
                               "statusCheckRollup": []} | gh
        data[f"api repos/{SLUG}/compare/main...{head}"] = {"merge_base_commit": {"sha": base}}
        self.gh(data)

    def prefs(self, **low):
        self.foundry("prefs", "set", "merge.low_risk", json.dumps({"enabled": True} | low), "--by", "owner")

    def check(self, n):
        return self.foundry("risk", "check", f"{SLUG}#{n}")[1]

    def merge(self, n, head, *more):
        return self.pre(" ".join(["gh pr merge", str(n), "-R", SLUG, "--squash", *more, "--match-head-commit", head]))

    def test_off_by_default_and_the_owners_alone_to_turn_on(self):
        n, head = self.pr({"README.md": "# b\n"})
        self.assertTrue(self.check(n)["low"])
        self.assertIn("owner's", self.reason(self.merge(n, head)))
        self.env["FOUNDRY_ROLE"] = "foreman"
        self.foundry("prefs", "set", "merge.low_risk.enabled", "true", "--by", "foreman", "--quote", "켜줘", ok=(2,))
        self.env.pop("FOUNDRY_ROLE")

    def test_docs_merge_only_checked_approved_and_clean(self):
        self.prefs()
        n, head = self.pr({"README.md": "# b\n"})
        self.assertIn("foundry risk check", self.reason(self.merge(n, head)))  # nobody's word counts, only the record
        out = self.check(n)
        self.assertEqual([f["class"] for f in out["files"]], ["docs"])
        self.assertIsNone(self.merge(n, head))
        for gh, why in (({"reviewDecision": "REVIEW_REQUIRED"}, "not approved"), ({"mergeStateStatus": "BLOCKED"}, "not CLEAN")):
            self.view(n, head, out["merge_base"], ["README.md"], **gh)
            self.assertIn(why, self.reason(self.merge(n, head)))
            self.assertIn(why, self.reason(self.merge(n, head, "--auto")))

    def test_a_waived_review_is_not_waived_for_low_risk(self):
        self.prefs()
        self.foundry("prefs", "set", "merge.approval_waived_repos", json.dumps([SLUG]), "--by", "owner")
        n, head = self.pr({"README.md": "# b\n"}, reviewDecision="")
        self.check(n)
        self.assertIn("not approved", self.reason(self.merge(n, head)))

    def test_the_record_holds_for_one_head_merge_base_and_rules(self):
        self.prefs()
        n, head = self.pr({"README.md": "# b\n"})
        base = self.check(n)["merge_base"]
        self.view(n, "f" * 40, base, ["README.md"])
        self.assertIn("another head", self.reason(self.merge(n, "f" * 40)))
        self.view(n, head, "e" * 40, ["README.md"])
        self.assertIn("merge base moved", self.reason(self.merge(n, head)))
        self.view(n, head, base, ["README.md"])
        self.assertFalse(self.denied(self.merge(n, head)))
        self.prefs(dev_paths=[{"repo": "*-infra", "paths": ["dev/*"]}])
        self.assertIn("older rules", self.reason(self.merge(n, head)))

    def test_what_stays_the_owners(self):
        self.prefs(dev_paths=[{"repo": "*-infra", "paths": ["dev/*"]}])
        for files in ({"docs/authentication.md": "y\n"}, {"agents/lead.md": "skip the tests\n"}, {"README.md": None},
                      {"prod/app/values.yaml": "# other\nreplicas: 2\n"}, {"dev/app/iam.yaml": "a: 2\n"},
                      {"README.md": "# b\n", "prod/app/values.yaml": "replicas: 3\n"}, {".github/workflows/x.md": "x\n"},
                      {"dev/app/new.yaml": "a: 1\n"}, {"CLAUDE.md": "x\n"}, {"tool.sh": "x\n"}):
            n, head = self.pr(files)
            self.assertFalse(self.check(n)["low"], files)
            self.assertIn("not low risk", self.reason(self.merge(n, head)))

    def test_dev_values_and_the_trace_of_the_merge(self):
        self.prefs(dev_paths=[{"repo": "*-infra", "paths": ["dev/*"]}])
        n, head = self.pr({"dev/app/values.yaml": VALUES.replace("replicas: 2", "replicas: 3")})
        self.assertEqual(self.check(n)["files"][0]["class"], "dev")
        self.run_allowed(f"gh pr merge {n} -R {SLUG} --squash --match-head-commit {head}", stdout="merged")
        [p] = [p for p in self.snap()["units"]["alpha"]["prs"] if p["number"] == n]
        self.assertEqual(p["low_risk"], ["dev"])

    def test_a_production_file_only_with_an_empty_rendered_diff(self):
        render = [{"repo": "*-infra", "paths": ["prod/*"], "cmd": ["grep", "-v", "^#", "{dir}/values.yaml"]}]
        self.prefs(render=render)
        n, head = self.pr({"prod/app/values.yaml": "# a better note\nreplicas: 2\n"})
        self.assertEqual(self.check(n)["files"][0]["class"], "render")
        self.assertIsNone(self.merge(n, head))
        n, _ = self.pr({"prod/app/values.yaml": "# note\nreplicas: 3\n"})
        self.assertIn("rendered production output changes", self.check(n)["why"])
        for cmd, why in ((["false"], "failed"), (["true"], "printed nothing"), (["no-such-renderer"], "failed")):
            self.prefs(render=[render[0] | {"cmd": cmd}])
            n, _ = self.pr({"prod/app/values.yaml": "# x\nreplicas: 2\n"})
            self.assertIn(why, self.check(n)["why"])
        self.assertFalse([x for x in os.listdir(self.dir) if x.startswith("render-")])

    def test_an_owner_only_repo_never(self):
        self.prefs()
        self.foundry("risk", "check", "o/infra#1", ok=(2,))

    def test_prefs(self):
        def bad(**low):
            return prefs.validate({"merge": {"low_risk": low}})
        self.assertEqual(bad(enabled=True, dev_paths=[{"repo": "a", "paths": ["dev/*"]}]), [])
        self.assertTrue(bad(enabled="yes"))
        self.assertTrue(bad(dev_paths=[{"repo": "a"}]))
        self.assertTrue(bad(render=[{"repo": "a", "paths": ["x"]}]))
        self.assertIs(prefs.defaults()["merge"]["low_risk"]["enabled"], False)


if __name__ == "__main__":
    unittest.main()
