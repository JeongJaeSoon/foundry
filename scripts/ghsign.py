"""Signs what an agent posts to GitHub through `gh`, in the PreToolUse hook (0.1.197).

`command(cmd, cwd)` returns the Bash command with the signature added, or None to leave it as it is. The agent's own words
and files never change: an inline body gets the signature as one more quoted piece at its end, a body file is replaced
by a signed temporary copy, a heredoc gets one more line. Anything this module cannot read for certain (an expansion in
the body, a file the same command may still write, an unknown shell form) stays unsigned: an unsigned post beats a
broken one.
"""

import fnmatch
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import tempfile
import time

import sync

POSTS = {"pr": ("create", "new", "edit", "comment", "review"), "issue": ("create", "new", "edit", "comment")}
BODY_MAX = 65536  # GitHub refuses a longer body
FILE_MAX = 1 << 20
KEEP_COPY_S = 86400
BOTS = {"claude", "codex", "copilot", "cursor", "dependabot", "renovate"}  # beside prefs review.bot_logins
BOT_COMMAND = re.compile(r"(?:/[a-z][\w-]*|@([\w-]+)(?:\[bot\])?)(?: [\w:=./#-]+){0,5}", re.A)


class Unsure(Exception):
    """The command holds something this module does not read for certain."""


# ---------- reading the shell ----------

OPS = re.compile(r"&&|\|\||\|&|;;|[;&|()\n]")
REDIRECT = re.compile(r"&>>?|\d*(?:<<<|<<-|<<|<>|<&|>>|>&|>\||<|>)")
DELIMITER = re.compile(r"[ \t]*(['\"]?)(\w+)\1(?=[\s;&|()<>]|$)")
CAT_HEREDOC = re.compile(r"\$\(\s*cat[ \t]+<<[ \t]*(['\"]?)(\w+)\1[ \t]*\n")
CAT_FILE = re.compile(r"\$\(\s*(?:cat[ \t]+|<[ \t]*)([\w.~/][\w./@%+-]*)\s*\)")
EXPANDS = re.compile(r"[$`\\]")
COMPOUND = {"if", "then", "else", "elif", "for", "while", "until", "do", "case", "select", "function", "{", "[["}


class Word:
    """One shell word: its span, its parts (text, or ("file", path) for `$(cat path)`), or parts None when its value
    is not known before the shell runs. runs: it holds some other command substitution."""

    def __init__(self, src, start, end, parts, runs):
        self.src, self.start, self.end, self.parts, self.runs = src, start, end, parts, runs

    @property
    def text(self):
        if self.parts is None or any(not isinstance(x, str) for x in self.parts):
            return None
        return "".join(self.parts)


class Segment:
    def __init__(self, before):
        self.before, self.after, self.words, self.redirects, self.docs = before, "", [], [], []


class Lexer:
    def __init__(self, cmd):
        self.s, self.n = cmd, len(cmd)

    def segments(self):
        s, i, out, seg, waiting = self.s, 0, [], Segment(""), []
        while i < self.n:
            if s[i] in " \t":
                i += 1
                continue
            if s.startswith("\\\n", i):
                i += 2
                continue
            if s[i] == "#":
                i = s.find("\n", i) if "\n" in s[i:] else self.n
                continue
            m = REDIRECT.match(s, i)
            if m:
                op, i = m.group().lstrip("0123456789"), m.end()
                if op in ("<", ">") and s.startswith("(", i):
                    raise Unsure("process substitution")
                if op == "<<-":
                    raise Unsure("tab-stripping heredoc")
                if op == "<<":
                    d = DELIMITER.match(s, i)
                    if not d:
                        raise Unsure("heredoc delimiter")
                    waiting.append((seg, d.group(2), bool(d.group(1))))
                    i = d.end()
                    continue
                while i < self.n and s[i] in " \t":
                    i += 1
                w = self.word(i)
                seg.redirects.append((op, w))
                i = w.end
                continue
            m = OPS.match(s, i)
            if m:
                i = m.end()
                if m.group() == "\n":
                    for owner, delim, quoted in waiting:
                        text, start, end, i = self.heredoc(i, delim)
                        owner.docs.append({"text": text, "end": end, "start": start,
                                           "literal": quoted or not EXPANDS.search(text)})
                    waiting = []
                seg.after = m.group()
                out.append(seg)
                seg = Segment(m.group())
                continue
            w = self.word(i)
            seg.words.append(w)
            i = w.end
        if waiting:
            raise Unsure("heredoc without a body")
        return [x for x in out + [seg] if x.words or x.redirects]

    def heredoc(self, i, delim):
        """(text, its start, its end, the index after the delimiter line)."""
        m = re.compile(rf"^{re.escape(delim)}$", re.M).search(self.s, i)
        if not m:
            raise Unsure("heredoc without its end")
        return self.s[i:m.start()], i, m.start(), m.end()

    def word(self, i):
        s, start, parts, known, self.runs = self.s, i, [], True, False
        bare = ""  # the unquoted characters: only those glob or expand braces
        while i < self.n and s[i] not in " \t\n;&|()<>":
            c = s[i]
            if c == "'":
                j = s.find("'", i + 1)
                if j < 0:
                    raise Unsure("open quote")
                parts.append(s[i + 1:j])
                i = j + 1
            elif c == '"':
                i, got = self.double(i + 1)
                known = known and got is not None
                parts += got or []
            elif c == "\\":
                if i + 1 >= self.n:
                    raise Unsure("trailing backslash")
                parts.append("" if s[i + 1] == "\n" else s[i + 1])
                i += 2
            elif s.startswith("$'", i):
                i, known = self.ansi(i + 2), False
            elif c in "$`":
                i, got = self.expansion(i)
                known = known and got == ["$"]  # unquoted, the shell splits what it expands
                parts += got or []
            else:
                bare += c
                parts.append(c)
                i += 1
        if i == start:
            raise Unsure(f"no word at {s[i:i + 5]!r}")
        if re.search(r"[*?\[]|\{[^}]*(?:,|\.\.)", bare):
            known = False
        if s[start] == "~":
            if s.startswith("~/", start) and parts[0] == "~":
                parts[0] = os.path.expanduser("~")
            else:
                known = False
        return Word(s[start:i], start, i, parts if known else None, self.runs)

    def double(self, i):
        """After an opening double quote: (the index after the closing one, parts or None)."""
        s, parts, known = self.s, [], True
        while i < self.n:
            c = s[i]
            if c == '"':
                return i + 1, parts if known else None
            if c == "\\" and i + 1 < self.n:
                nxt = s[i + 1]
                parts.append("" if nxt == "\n" else nxt if nxt in '$`"\\' else c + nxt)
                i += 2
            elif c in "$`":
                i, got = self.expansion(i)
                known = known and got is not None
                parts += got or []
            else:
                parts.append(c)
                i += 1
        raise Unsure("open double quote")

    def ansi(self, i):
        while i < self.n:
            if self.s[i] == "'":
                return i + 1
            i += 2 if self.s[i] == "\\" else 1
        raise Unsure("open $' quote")

    def expansion(self, i):
        """At a `$` or a backtick: (the index after it, parts or None when its value is not known)."""
        s = self.s
        if s[i] == "`":
            self.runs, i = True, i + 1
            while i < self.n and s[i] != "`":
                i += 2 if s[i] == "\\" else 1
            if i >= self.n:
                raise Unsure("open backtick")
            return i + 1, None
        m = CAT_HEREDOC.match(s, i)
        if m:
            text, _, _, j = self.heredoc(m.end(), m.group(2))
            close = re.compile(r"\s*\)").match(s, j)
            if not close:
                raise Unsure("more after a heredoc in a substitution")
            return close.end(), [text.rstrip("\n")] if m.group(1) or not EXPANDS.search(text) else None
        m = CAT_FILE.match(s, i)
        if m:
            return m.end(), [("file", os.path.expanduser(m.group(1)))]
        if s.startswith("$(", i):
            self.runs = True
            return self.parens(i + 2), None
        if s.startswith("${", i):
            j = s.find("}", i)
            if j < 0 or re.search(r"['\"`{(]", s[i + 2:j]):
                raise Unsure("parameter expansion")
            return j + 1, None
        if re.match(r"\$[\w@*#?$!-]", s[i:i + 2]):
            return i + 2, None
        return i + 1, ["$"]

    def parens(self, i):
        start, depth = i, 1
        while i < self.n:
            c = self.s[i]
            if c == "'":
                i = self.s.find("'", i + 1)
                if i < 0:
                    break
            elif c == '"':
                i = self.double(i + 1)[0]
                continue
            elif c == "\\":
                i += 1
            elif c == "`":
                i = self.expansion(i)[0]
                continue
            elif c in "()":
                depth += 1 if c == "(" else -1
                if not depth:
                    inner = self.s[start:i]
                    if "<<" in inner or re.search(r"\bcase\b|#", inner):
                        raise Unsure("substitution")
                    return i + 1
            i += 1
        raise Unsure("open substitution")


# ---------- which files the command itself may change ----------

QUIET = {"echo", "printf", "true", ":", "sleep", "pwd", "mkdir", "ls", "cat", "head", "tail", "grep", "wc"}
QUIET_GIT = {"add", "commit", "push", "fetch", "status", "log", "diff", "rev-parse"}
MOVES = {"pushd", "popd", "source", ".", "eval"}
OUT_OPS = (">", ">>", ">|", "&>", "&>>", "<>")


class Files:
    """What a path holds when a later part of the command reads it."""

    def __init__(self, cwd, subshell):
        self.cwd, self.subshell = cwd, subshell
        self.disk = True  # nothing so far may have changed a file
        self.written = {}  # path -> text, from `cat > path <<'EOF'` earlier in this command
        self.compound = False

    def path(self, p):
        if not os.path.isabs(p):
            if not self.cwd:
                raise Unsure("unknown directory")
            p = os.path.join(self.cwd, p)
        return os.path.normpath(p)

    def read(self, p):
        p = self.path(p)
        if self.compound:
            raise Unsure("file in a compound command")
        if p in self.written:
            return self.written[p]
        if not self.disk or not os.path.isfile(p) or os.path.getsize(p) > FILE_MAX:
            raise Unsure("file")
        with open(p, encoding="utf-8", newline="") as f:
            return f.read()

    def after(self, seg, words):
        """Account for a segment that ran before the next one."""
        prog = words[0].text if words else ""
        verb = words[1].text if len(words) > 1 else None
        outs = [w for op, w in seg.redirects if w.text != "/dev/null" and
                (op in OUT_OPS or op == ">&" and not re.fullmatch(r"\d+|-", w.src))]
        if prog in COMPOUND:
            self.compound = True
        if any(w.runs for w in seg.words + [w for _, w in seg.redirects]):
            pass
        elif prog == "cd" and len(words) == 2 and not outs:
            to = words[1].text
            here = not self.subshell and to and not to.startswith("-") and seg.after in ("&&", ";", "\n", "") \
                and seg.before not in ("|", "||", "&")
            self.cwd = self.path(to) if here and (self.cwd or os.path.isabs(to)) else None
            if self.cwd and not os.path.isdir(self.cwd):
                self.cwd = None
            return
        elif prog == "cat" and len(words) == 1 and len(seg.docs) == 1 and len(seg.redirects) == 1 \
                and seg.redirects[0][0] == ">" and outs and outs[0].text and seg.docs[0]["literal"] \
                and seg.before not in ("|", "||", "&") and seg.after not in ("|", "&"):
            self.written[self.path(outs[0].text)] = seg.docs[0]["text"]
            return
        elif not outs and (not words or prog in QUIET or prog == "git" and verb in QUIET_GIT or
                           prog == "gh" and verb in ("pr", "issue", "api") and "checkout" not in [w.src for w in words]):
            return
        self.disk = False
        self.written.clear()
        if prog in MOVES or prog is None or prog == "cd":
            self.cwd = None


# ---------- the signature ----------

def _bot_command(body, p):
    logins = {str(x).lower().removesuffix("[bot]") for x in (p.get("review") or {}).get("bot_logins") or []} | BOTS
    found = [BOT_COMMAND.fullmatch(x.strip()) for x in body.strip().splitlines() if x.strip()]
    return all(m and (m.group(1) is None or m.group(1).lower() in logins) for m in found)


def addition(body, p):
    """The signature line for this GitHub text, or None: empty, only bot commands, signed already, or too long."""
    if not body.strip() or _bot_command(body, p) or sync.is_signed(body, p):
        return None
    foot = sync.footer(p, "github")
    return foot if len(body) + len(foot) + 2 <= BODY_MAX else None


def _signed(body, p):
    foot = addition(body, p)
    return f"{body.rstrip()}\n\n{foot}\n" if foot else None


def _signed_json(text, p):
    """An API request with its body and its inline comments signed, or None when nothing changes."""
    try:
        data = json.loads(text)
    except ValueError:
        raise Unsure("request JSON")
    if not isinstance(data, dict):
        raise Unsure("request JSON")
    changed = False
    comments = data.get("comments")
    for d in [data] + (comments if isinstance(comments, list) else []):
        new = _signed(d["body"], p) if isinstance(d, dict) and isinstance(d.get("body"), str) else None
        if new:
            d["body"], changed = new.rstrip("\n"), True
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n" if changed else None


def _copy(text, name):
    """A private temporary file with this text; the same text and name give the same path, so a command that is asked
    about again reads the same."""
    d = os.path.join(tempfile.gettempdir(), f"foundry-signed-{os.getuid()}")
    os.makedirs(d, mode=0o700, exist_ok=True)
    st = os.lstat(d)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
        raise Unsure("temporary directory")
    for f in os.listdir(d):
        old = os.path.join(d, f)
        try:
            if time.time() - os.lstat(old).st_mtime > KEEP_COPY_S:
                os.unlink(old)
        except OSError:
            pass
    name = re.sub(r"[^\w.-]", "_", os.path.basename(name))[-80:]
    path = os.path.join(d, f"{hashlib.sha256(text.encode()).hexdigest()[:16]}-{name}")
    fd, tmp = tempfile.mkstemp(dir=d)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)
    return path


# ---------- the gh call ----------

class Arg:
    """A flag's value: the word that holds it and how much of that word is the flag (`--body=`) or key (`body=`)."""

    def __init__(self, word, skip=0):
        self.word, self.skip = word, skip

    def value(self, files):
        if self.word.parts is None:
            raise Unsure("expansion")
        parts = [x if isinstance(x, str) else files.read(x[1]).rstrip("\n") for x in self.word.parts]
        return "".join(parts)[self.skip:]


API_VALUE_FLAGS = {"-X": "--method", "-f": "--raw-field", "-F": "--field", "-H": "--header", "-q": "--jq",
                   "-t": "--template", "-p": "--preview"}
API_LONG = set(API_VALUE_FLAGS.values()) | {"--input", "--cache", "--hostname"}
API_TEXT = re.compile(r"^(?:https://api\.github\.com)?/?repos/([^/]+/[^/]+)/(?:issues|pulls)(?:/[^?]*)?$")
GRAPHQL_TEXT = re.compile(r"\b(?:add|update|submit|create)\w*(?:Comment|Reply|Review|Thread|Issue|PullRequest)\b")
SLUG_URL = re.compile(r"^https://github\.com/([^/]+/[^/]+)/(?:pull|issues)/\d+")


def _stdin(seg):
    if len(seg.docs) != 1 or not seg.docs[0]["literal"] or any(op.startswith("<") for op, _ in seg.redirects):
        raise Unsure("stdin")
    return seg.docs[0]


def _text_edit(arg, body, p):
    foot = addition(body, p)
    return [(arg.word.end, arg.word.end, shlex.quote(f"\n\n{foot}"))] if foot else []


def _file_edit(arg, path, prefix, seg, files, p, make):
    """Edits for a body (or request) read from a file or from this segment's heredoc."""
    if path == "-":
        doc = _stdin(seg)
        new = make(doc["text"], p)
        if new and EXPANDS.search(new) and not EXPANDS.search(doc["text"]):
            raise Unsure("signature in a heredoc")  # an unquoted delimiter would expand it
        return [(doc["start"], doc["end"], new)] if new else []
    new = make(files.read(path), p)
    return [(arg.word.start, arg.word.end, prefix + shlex.quote(_copy(new, path)))] if new else []


def _post_edits(words, seg, files, p):
    """`gh pr|issue <verb>`: exactly one body flag, spelled in full or as a separate short flag."""
    found, repo, url, i = [], None, None, 0
    while i < len(words):
        w, nxt = words[i], words[i + 1] if i + 1 < len(words) else None
        src = w.src
        i += 1
        if src in ("--title", "-t"):
            i += 1
        elif src in ("--body", "-b", "--body-file", "-F", "--repo", "-R"):
            if not nxt:
                raise Unsure("flag without a value")
            i += 1
            if src in ("--repo", "-R"):
                repo = nxt.text or "?"
            else:
                found.append((src in ("--body-file", "-F"), Arg(nxt), ""))
        elif src.startswith(("--body=", "--body-file=")):
            flag = src.split("=", 1)[0] + "="
            found.append((flag == "--body-file=", Arg(w, len(flag)), flag))
        elif src.startswith("--repo="):
            repo = (w.text or "=?").split("=", 1)[1]
        elif src == "--" or re.match(r"-[bFR]", src):
            raise Unsure("flag form")
        elif w.text and SLUG_URL.match(w.text):
            url = SLUG_URL.match(w.text).group(1)
    if len(found) != 1 or _unsigned_repo(repo or url, files, p):
        return []
    is_file, arg, prefix = found[0]
    value = arg.value(files)
    return _file_edit(arg, value, prefix, seg, files, p, _signed) if is_file else _text_edit(arg, value, p)


def _api_edits(words, seg, files, p):
    """`gh api`: a body field or an --input file of a write to issues or pulls, or a GraphQL comment mutation."""
    method, fields, inputs, ends, i = None, [], [], [], 0
    while i < len(words):
        w, src = words[i], words[i].src
        i += 1
        flag, eq, _ = src.partition("=")
        flag = API_VALUE_FLAGS.get(flag, flag)
        if flag in API_LONG:
            if eq and src.startswith("--"):
                arg = Arg(w, len(flag) + 1)
            elif eq or i >= len(words):
                raise Unsure("flag form")
            else:
                arg, i = Arg(words[i]), i + 1
            if flag == "--method":
                method = arg.value(files).upper()
            elif flag in ("--field", "--raw-field"):
                fields.append((flag == "--field", arg))
            elif flag == "--input":
                inputs.append(arg)
        elif re.match(r"-[XfFHqtp]", src):
            raise Unsure("flag form")
        elif not src.startswith("-"):
            ends.append(w.text)
    if len(ends) != 1 or not ends[0] or (method or "POST") not in ("POST", "PATCH", "PUT"):
        return []
    bodies, query = [], ""
    for typed, arg in fields:
        if arg.word.parts is None:
            if re.match(r"(?:--(?:raw-)?field=)?['\"]?(?:body|comments\[\]\[body\]|query)=", arg.word.src):
                raise Unsure("expansion")
            continue
        head = "".join(x if isinstance(x, str) else "\0" for x in arg.word.parts)[arg.skip:]
        key = head.partition("=")[0]
        if key not in ("body", "comments[][body]", "query"):
            continue
        val = Arg(arg.word, arg.skip + len(key) + 1)
        if key == "query":
            query = val.value(files)
            if typed and query.startswith("@"):
                query = files.read(query[1:]) if query != "@-" else ""
        else:
            bodies.append((typed, val, key))
    rest = API_TEXT.match(ends[0])
    if ends[0] == "graphql":
        if "mutation" not in query or not GRAPHQL_TEXT.search(query):
            return []
    elif not rest or ends[0].endswith("/merge"):
        return []
    slug = rest.group(1) if rest and "{" not in rest.group(1) and ":" not in rest.group(1) else None
    if _unsigned_repo(slug, files, p):
        return []
    edits = []
    for typed, val, key in bodies:
        text = val.value(files)
        if typed and text.startswith("@"):
            if val.word.text is None:
                raise Unsure("a file named by an expansion")
            flag = val.word.text[:val.skip - len(key) - 1]
            edits += _file_edit(val, text[1:], flag + shlex.quote(key + "=@"), seg, files, p, _signed)
        else:
            edits += _text_edit(val, text, p)
    if not bodies and len(inputs) == 1 and rest:
        prefix = "--input=" if inputs[0].skip else ""
        edits += _file_edit(inputs[0], inputs[0].value(files), prefix, seg, files, p, _signed_json)
    return edits


def _unsigned_repo(slug, files, p):
    """Whether prefs sync.github.unsigned_repos names the repository, or it cannot be told while the list is set."""
    globs = [str(x).lower() for x in ((p.get("sync") or {}).get("github") or {}).get("unsigned_repos") or []]
    if not globs or "*" in globs:
        return bool(globs)
    if not slug and files.cwd:
        r = subprocess.run(["git", "-C", files.cwd, "remote", "get-url", "origin"], capture_output=True, text=True,
                           timeout=5)
        slug = r.stdout.strip().removesuffix(".git").replace(":", "/") if r.returncode == 0 else None
    slug = "/".join((slug or "").split("/")[-2:]).lower()
    return not re.fullmatch(r"[\w.-]+/[\w.-]+", slug) or any(fnmatch.fnmatch(slug, g) for g in globs)


def command(cmd, cwd, p):
    """The command with every GitHub text in it signed, or None when nothing changes."""
    if not re.search(r"\bgh\b", cmd or ""):
        return None
    try:
        segs = Lexer(cmd).segments()
    except Unsure:
        return None
    files = Files(cwd, any(s.before in "()" and s.before or s.after in "()" and s.after for s in segs))
    edits = []
    for seg in segs:
        words = list(seg.words)
        env = {}
        while words and re.match(r"[A-Za-z_]\w*=", words[0].src):
            w = words.pop(0)
            env[w.src.split("=", 1)[0]] = w
        try:
            if len(words) > 2 and words[0].src == "gh" and "GH_REPO" not in env:
                if words[2].src in POSTS.get(words[1].src, ()):
                    edits += _post_edits(words[3:], seg, files, p)
                elif words[1].src == "api":
                    edits += _api_edits(words[2:], seg, files, p)
        except (Unsure, OSError, UnicodeDecodeError, subprocess.SubprocessError):
            pass  # this call stays as it is; another one in the same command may still be signed
        try:
            files.after(seg, words)
        except Unsure:
            files.disk, files.cwd = False, None
            files.written.clear()
    if not edits:
        return None
    for start, end, new in sorted(edits, reverse=True):
        cmd = cmd[:start] + new + cmd[end:]
    return cmd
