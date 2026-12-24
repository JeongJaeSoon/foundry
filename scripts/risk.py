"""The low-risk class: PRs the merge policy keeps for the owner that merge without his order, because code read the diff
and found nothing in it for him to decide. Off until the owner sets prefs `merge.low_risk.enabled` (a `merge` key: the
foreman cannot set it, not even with a quote).

`foundry risk check <owner/repo#n>` judges the PR from git itself (its head against the merge base, never the caller's
word) and records the answer with the head, the merge base and a hash of the rules. The merge hook accepts only a record
that still matches all three, and still wants an approving review, green checks and a CLEAN state.

Every changed file must fall in one class, or the PR is not low risk:
  docs     *.md, *.rst, *.adoc and images under docs/, added or modified; never files agents read as instructions
  comment  Python whose syntax tree is unchanged, YAML where only whole comment lines differ; never a comment a tool acts
           on (noqa, nosec, an image policy marker, a template expression, ...)
  dev      YAML under `merge.low_risk.dev_paths` where only the values of existing keys change, none of them sensitive
  render   a production file whose `merge.low_risk.render` command prints the same for the merge base and the head
A sensitive path (secrets, logins, IAM, network, security, audit, CI) is never low risk; neither is a removed, renamed,
binary or mode-changed file, nor anything this module cannot read with certainty.
"""

import ast
import difflib
import fnmatch
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tokenize

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

STATE = {"risk": {}}
RENDER_TIMEOUT_S = 120
MAX_FILES = 100

# Matched as substrings of a lowercased path, or of the key path of a changed YAML value.
SENSITIVE = ("secret", "credential", "password", "passwd", "token", "apikey", "api_key", "api-key", "private", "cert", "tls",
             "iam", "rbac", "role", "permission", "privilege", "policy", "policies", "auth", "sso", "saml", "oidc", "login",
             "session", "account", "principal", "security", "audit", "network", "firewall", "ingress", "egress", "cidr",
             "waf", "vpc", "dns")
# Sensitive in a value's key path only: where traffic goes, and what is kept or deleted.
SENSITIVE_KEY = SENSITIVE + ("arn", "host", "url", "uri", "endpoint", "domain", "port", "key", "prune", "selfheal", "delete",
                             "deletion", "reclaim", "retention", "ttl", "expire", "storage", "volume", "database", "backup",
                             "user", "group", "command", "args", "repository", "registry", "schedule", "suspend", "logging")
NEVER = (".github/*", "*/.github/*", ".circleci/*", ".gitlab-ci.yml", "*codeowners", ".git*", "*/.git*")
# Markdown that agents follow is behaviour, not documentation.
INSTRUCTIONS = ("*claude*", "*agents.md", "agents/*", "*/agents/*", "*skill*", "*prompt*", "commands/*", "*/commands/*",
                "*copilot*", "*cursor*", "*gemini.md")
DOC_EXT = (".md", ".rst", ".adoc")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")
DIRECTIVE_RE = re.compile(r"(?i)^#!|coding[:=]|noqa|nosec|nosonar|type:|pragma|pylint|pyright|mypy|ruff|flake8|isort|fmt:|yapf|"
                          r"gitleaks|trivy|checkov|tfsec|kics|semgrep|snyk|yamllint|kube-?linter|polaris|renovate|dependabot|"
                          r"x-release|release-please|yaml-language-server|\$schema|\$\w|\{\{|\{%|"
                          r"\b(?:ignore|disable|enable|allow|skip|suppress)\b")
SAFE_KINDS = ("deployment", "horizontalpodautoscaler", "configmap", "cronjob", "kustomization")
KIND_RE = re.compile(r"^\s*(?:-\s+)?[\"']?kind[\"']?\s*:\s*[\"']?([\w.-]+)", re.M)
KEY_RE = re.compile(r"^(\s*)(?:- +)?([\"']?)([\w./-]+)\2\s*:(?:\s+(.*))?$")
VALUE_RE = re.compile(r"^(?:\"[^\"\\{}]*\"|'[^'{}]*'|[\w./:+%-]+)$")
BLOCK_RE = re.compile(r"(?:^|\s)[|>][-+0-9]*\s*$")


def _op_checked(s, r, ts):
    s["risk"][str(r["pr"]).lower()] = {k: r.get(k) for k in ("pr", "unit", "head", "merge_base", "rules", "low", "files",
                                                           "why")} | {"ts": ts}


OPS = {"risk.checked": _op_checked}


def conf(mp):
    return (mp or {}).get("low_risk") or {}


def rules_hash(repo, mp):
    """Changes whenever anything that shaped the verdict does: the prefs it read, the repo's policy, this code."""
    import gitpolicy
    with open(os.path.abspath(__file__), "rb") as f:
        code = hashlib.sha256(f.read()).hexdigest()
    c = conf(mp)
    what = [c.get("dev_paths"), c.get("render"), gitpolicy.owner_paths(repo, mp), gitpolicy.merge_mode(repo, mp), code]
    return hashlib.sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]


def _globs(entries, repo, field="paths"):
    import gitpolicy
    return [(g, e) for e in entries or [] if isinstance(e, dict)
            and any(fnmatch.fnmatch(n, str(e.get("repo") or "")) for n in gitpolicy._names(repo)) for g in e.get(field) or []]


def _match(path, globs):
    return any(fnmatch.fnmatch(path.lower(), g) for g in globs)


def _word(text, words):
    return next((w for w in words if w in text.lower()), None)


# ---------- comments ----------

def yaml_lines(text):
    """[(kind, line)] with kind code | comment | block (inside a block scalar, where # is content), or None when a
    quoted or block scalar makes the line kinds uncertain."""
    out, block = [], None
    for line in text.split("\n"):
        body = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if block is not None and (not body or indent > block):
            out.append(("block", line))
            continue
        block = None
        if body.startswith("#"):
            out.append(("comment", line))
            continue
        if "\t" in line[:indent + 1]:
            return None
        plain = line.replace("\\\\", "").replace('\\"', "")
        if plain.count('"') % 2 or plain.count("'") % 2:
            return None  # maybe a quoted scalar over several lines
        code = re.sub(r"\s#.*$", "", line)
        if BLOCK_RE.search(code):
            block = indent
        elif re.search(r":\s+[|>]", code):
            return None
        out.append(("code", line))
    return out


def yaml_split(text):
    rows = yaml_lines(text)
    if rows is None:
        return None
    code, notes = [], []
    for kind, line in rows:
        if kind == "comment":
            notes.append((len(code), line.strip()))
        else:
            code.append(line)
    return code, notes


def python_split(text):
    """(syntax tree without positions, [(place, comment)]), or None when it does not parse."""
    try:
        tree, notes, n = ast.dump(ast.parse(text)), [], 0
        for t in tokenize.generate_tokens(io.StringIO(text).readline):
            if t.type == tokenize.COMMENT:
                notes.append((n, t.string.strip()))
            elif t.type not in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
                n += 1
    except (SyntaxError, ValueError, tokenize.TokenError, RecursionError):
        return None
    return tree, notes


def comment_only(path, old, new):
    """None when only comments nobody's tool reads differ, else why not."""
    split = python_split if path.endswith(".py") else yaml_split if path.endswith((".yaml", ".yml")) else None
    if not split:
        return "comment-only is judged for Python and YAML only"
    a, b = split(old), split(new)
    if a is None or b is None:
        return "its comments cannot be told from its content with certainty"
    if a[0] != b[0]:
        return "it changes more than comments"
    hit = next((n for _, n in set(a[1]) ^ set(b[1]) if DIRECTIVE_RE.search(n)), None)
    return f"it changes a comment a tool may act on: {hit[:80]}" if hit else None


# ---------- dev values ----------

def key_paths(rows):
    """The dotted key path of each code line (its parents by indentation)."""
    out, stack = [], []
    for kind, line in rows:
        m = KEY_RE.match(line) if kind == "code" else None
        if m:
            at = len(line) - len(line.lstrip(" -"))
            while stack and stack[-1][0] >= at:
                stack.pop()
            stack.append((at, m.group(3)))
        out.append(".".join(k for _, k in stack) if m else None)
    return out


def values_only(path, old, new):
    """None when the change only swaps plain values of existing, unsensitive keys, else why not."""
    if not path.endswith((".yaml", ".yml")):
        return "dev settings are judged for YAML only"
    a, b = yaml_lines(old), yaml_lines(new)
    if a is None or b is None:
        return "its values cannot be read with certainty"
    kinds = {k.lower() for t in (old, new) for k in KIND_RE.findall(t)}
    if kinds - set(SAFE_KINDS):
        return f"it holds a {sorted(kinds - set(SAFE_KINDS))[0]} resource"
    pa, pb = key_paths(a), key_paths(b)
    for op, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        if op != "replace" or i2 - i != j2 - j:
            return "it adds or removes lines"
        for x, y in zip(range(i, i2), range(j, j2)):
            m, n = KEY_RE.match(a[x][1]), KEY_RE.match(b[y][1])
            if a[x][0] != "code" or b[y][0] != "code" or not m or not n or pa[x] != pb[y] or \
                    a[x][1][:m.start(4)] != b[y][1][:n.start(4)] or m.group(4) is None or n.group(4) is None:
                return "it changes more than the values of existing keys"
            if not VALUE_RE.match(m.group(4).strip()) or not VALUE_RE.match(n.group(4).strip()):
                return f"the value of {pb[y]} is not a plain one"
            old_v, new_v = m.group(4).strip().strip("\"'"), n.group(4).strip().strip("\"'")
            if n.group(3).lower() == "image" and old_v.rpartition(":")[0] != new_v.rpartition(":")[0]:
                return f"{pb[y]} names another image, not another tag"
            word = _word(pb[y], SENSITIVE_KEY)
            if word:
                return f"it changes {pb[y]} ({word})"
    return None


# ---------- the verdict ----------

def _is_doc(path):
    p = path.lower()
    return not _match(p, INSTRUCTIONS) and (p.endswith(DOC_EXT) or p.endswith(IMAGE_EXT) and
                                            (p.startswith("docs/") or "/docs/" in p))


def judge_file(f, repo, mp, rendered):
    """(class, None) or (None, why it is the owner's). f: {path, status, modes, old, new}; rendered(path) -> None | why."""
    import gitpolicy
    path = f["path"]
    word = _word(path, SENSITIVE)
    if word or _match(path, NEVER):
        return None, f"a sensitive path ({word or 'repository or CI rules'})"
    if f["status"] not in ("M", "A") or set(f["modes"]) - {"100644", "100755", "000000"}:
        return None, "it is removed, renamed or not a regular file"
    if f["status"] == "M" and len(set(f["modes"])) > 1:
        return None, "its file mode changes"
    dev = any(fnmatch.fnmatch(path, g) for g, _ in _globs(conf(mp).get("dev_paths"), repo))
    prod = any(fnmatch.fnmatch(path, g) for g in gitpolicy.owner_paths(repo, mp)) or (
        gitpolicy.merge_mode(repo, mp) == "owner" and not dev and not _is_doc(path))
    if prod:
        why = "a new file on a production path" if f["status"] == "A" else rendered(path)
        return ("render", None) if why is None else (None, why)
    if _is_doc(path):
        return "docs", None
    if f["status"] == "A":
        return None, "a new file that is not documentation"
    if f["old"] is None or f["new"] is None:
        return None, "it is not UTF-8 text"
    note = comment_only(path, f["old"], f["new"])
    if note is None:
        return "comment", None
    if not dev:
        return None, note
    why = values_only(path, f["old"], f["new"])
    return ("dev", None) if why is None else (None, why)


def _git(main, *args, text=True):
    import launcher
    r = subprocess.run([*launcher.git_bin(), "-C", main, *args], capture_output=True, timeout=180)
    if r.returncode:
        raise ValueError(f"git {args[0]} failed: {r.stderr.decode('utf-8', 'replace').strip()[-200:]}")
    return r.stdout.decode("utf-8") if text else r.stdout


def _blob(main, sha):
    if set(sha) == {"0"}:
        return None
    try:
        return _git(main, "cat-file", "blob", sha)
    except UnicodeDecodeError:
        return None


def changed_files(main, base, head):
    raw = _git(main, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", "--no-ext-diff", base, head).split("\0")
    out = []
    for meta, path in zip(raw[::2], raw[1::2]):
        m1, m2, s1, s2, status = meta.lstrip(":").split(" ")
        out.append({"path": path, "status": status[0], "modes": (m1, m2) if status[0] == "M" else (m2 if status[0] == "A" else m1,),
                    "old": _blob(main, s1) if m1 != "160000" else None, "new": _blob(main, s2) if m2 != "160000" else None})
    return out


class Renders:
    """Runs the owner's render commands on the two trees, each distinct command once."""

    def __init__(self, main, base, head, repo, mp):
        self.main, self.shas, self.rules = main, (base, head), _globs(conf(mp).get("render"), repo)
        self.tmp, self.done = None, {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        if self.tmp:
            self.tmp.cleanup()

    def _trees(self):
        if not self.tmp:
            self.tmp = tempfile.TemporaryDirectory(prefix="render-", dir=cl.state_dir())
            for name, sha in zip(("base", "head"), self.shas):
                with tarfile.open(fileobj=io.BytesIO(_git(self.main, "archive", "--format=tar", sha, text=False))) as t:
                    t.extractall(os.path.join(self.tmp.name, name), filter="data")
        return [os.path.join(self.tmp.name, n) for n in ("base", "head")]

    def _run(self, argv, tree):
        env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}  # no tokens for the PR's templates
        r = subprocess.run(argv, cwd=tree, env=env, capture_output=True, timeout=RENDER_TIMEOUT_S, stdin=subprocess.DEVNULL)
        if r.returncode:
            raise ValueError(f"exit {r.returncode}")
        return r.stdout

    def __call__(self, path):
        """None when every command for this path prints the same for both trees, else why the file is the owner's."""
        rules = [e for g, e in self.rules if fnmatch.fnmatch(path, g)]
        if not rules:
            return "a production path with no render command (prefs merge.low_risk.render) to prove nothing changes"
        for e in rules:
            argv = tuple(str(a).replace("{dir}", os.path.dirname(path) or ".") for a in e["cmd"])
            if argv not in self.done:
                try:
                    a, b = [self._run(argv, t) for t in self._trees()]
                    self.done[argv] = "its render command printed nothing" if not a.strip() else \
                        None if a == b else "the rendered production output changes"
                except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError) as ex:
                    self.done[argv] = f"its render command failed: {ex}"[:200]
            if self.done[argv]:
                return self.done[argv]
        return None


def judge(ref, mp=None):
    """The verdict on a PR as it is on GitHub now: {pr, head, merge_base, rules, low, files, why}."""
    import gitpolicy
    mp = gitpolicy._merge_prefs() if mp is None else mp
    slug, num = ref.split("#")
    repo = gitpolicy.repo_by_ref(slug)
    if not repo or repo.get("owner_only") or not repo.get("path"):
        raise ValueError(f"{slug} is not a registered repo foundry may merge in: its PRs stay the owner's")
    pr = gitpolicy._gh_pr_view(slug, num, "headRefOid,baseRefName,state")
    if not isinstance(pr, dict) or not pr.get("headRefOid") or not pr.get("baseRefName"):
        raise ValueError(f"could not read {ref} from GitHub")
    main, remote = os.path.expanduser(repo["path"]), repo.get("remote") or "origin"
    _git(main, "fetch", "--no-tags", remote, f"refs/pull/{num}/head")
    head = _git(main, "rev-parse", "FETCH_HEAD").strip()
    if head != pr["headRefOid"]:
        raise ValueError(f"{ref} moved while it was read: run this again")
    _git(main, "fetch", "--no-tags", remote, f"refs/heads/{pr['baseRefName']}")
    base = _git(main, "merge-base", _git(main, "rev-parse", "FETCH_HEAD").strip(), head).strip()
    files = changed_files(main, base, head)
    out = {"pr": ref, "head": head, "merge_base": base, "rules": rules_hash(repo, mp), "files": []}
    if not files or len(files) > MAX_FILES:
        return out | {"low": False, "why": f"it changes {len(files)} files"}
    with Renders(main, base, head, repo, mp) as rendered:
        for f in files:
            cls, why = judge_file(f, repo, mp, rendered)
            out["files"].append({"path": f["path"], "class": cls, "why": why})
    bad = [f for f in out["files"] if not f["class"]]
    return out | {"low": not bad, "why": f"{bad[0]['path']}: {bad[0]['why']}" if bad else None}


def refusal(snap, repo, slug, num, sha, mp):
    """None when the merge gate may take this PR as low risk; else why not, or "" while the owner has not turned it on.
    The record must match the head, the merge base GitHub sees now, and today's rules."""
    import gitpolicy
    if conf(mp).get("enabled") is not True:
        return ""
    ref = f"{slug}#{num}"
    rec = (snap.get("risk") or {}).get(ref.lower())
    again = f"run `foundry risk check {ref}`"
    if not rec:
        return f"it was not checked for the low-risk class: {again}"
    if not gitpolicy._same_sha(rec.get("head"), sha) or rec.get("rules") != rules_hash(repo, mp):
        return f"its low-risk check is for another head or older rules: {again}"
    if not rec.get("low"):
        return f"it is not low risk ({rec.get('why')})"
    pr = gitpolicy._gh_pr_view(slug, num, "headRefOid,baseRefName")
    if not isinstance(pr, dict) or pr.get("headRefOid") != rec["head"]:
        return f"its head is not the one checked: {again}"
    cmp_ = gitpolicy._gh_api(f"repos/{slug}/compare/{pr.get('baseRefName')}...{rec['head']}")
    now = ((cmp_ or {}).get("merge_base_commit") or {}).get("sha") if isinstance(cmp_, dict) else None
    if now != rec.get("merge_base"):
        return f"its merge base moved since the check, or GitHub could not say: {again}"
    return None


# ---------- CLI ----------

def cmd_check(a):
    refs = cl.norm_pr(a.ref)
    if len(refs) != 1:
        print(f"refused: name one PR as owner/repo#n, not {a.ref!r}", file=sys.stderr)
        return 2
    import gitpolicy
    mp = gitpolicy._merge_prefs()
    try:
        v = judge(refs[0], mp)
    except (ValueError, OSError, subprocess.SubprocessError, UnicodeDecodeError) as ex:
        print(f"not low risk: {ex}", file=sys.stderr)
        return 2
    cl.append("risk.checked", unit=os.environ.get("FOUNDRY_UNIT"), **v)
    on = conf(mp).get("enabled") is True
    print(json.dumps(v | {"enabled": on, "next": (
        "approved, green and CLEAN it merges through the usual gate with no owner order" if v["low"] and on else
        "the owner has not turned the low-risk class on: the PR needs his order as before" if v["low"] else
        "the usual rules apply")}, ensure_ascii=False, indent=1))
    return 0


def cmd_rules(a):
    """What the owner is asked to agree to, as the code applies it."""
    import gitpolicy
    c = conf(gitpolicy._merge_prefs())
    print(json.dumps({"enabled": c.get("enabled") is True, "dev_paths": c.get("dev_paths"), "render": c.get("render"),
                      "classes": ["docs", "comment", "dev", "render"], "doc_types": DOC_EXT + IMAGE_EXT,
                      "never_paths": list(SENSITIVE) + list(NEVER), "never_docs": INSTRUCTIONS,
                      "never_keys": SENSITIVE_KEY, "dev_kinds": SAFE_KINDS}, ensure_ascii=False, indent=1))
    return 0


def add_cli(sp):
    s = sp.add_parser("risk", help="the low-risk class of the merge gate (prefs merge.low_risk)").add_subparsers(
        dest="sub", required=True)
    c = s.add_parser("check", help="judge a PR's diff and record the verdict at its head")
    c.add_argument("ref", metavar="OWNER/REPO#N")
    c.set_defaults(func=cmd_check)
    s.add_parser("rules", help="the rules as the code applies them").set_defaults(func=cmd_rules)
