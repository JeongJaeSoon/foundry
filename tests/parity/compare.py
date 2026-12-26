"""Run two versions of foundry on copies of one recorded state and compare what they print, journal, write and call.

    python3 tests/parity/compare.py --old <checkout> --new <checkout> [--state <copy of a state dir>] --at <ISO time> ...

Without --state both run on the made-up state of state.py, against the suite's gh and claude doubles. With one (made by
`foundry state export`):

- every path below the owner's home is rewritten to a directory of the pass, and small git repositories and worktrees are
  made there in place of the real ones;
- gh answers come from a tape that one warm-up pass recorded; the compared passes have no network;
- claude is the double, and lists the sessions the state calls live.

Whatever the state, every pass runs in jail.py: the kernel refuses any change outside the pass's own directory, and nothing
starts unless that was just shown to work. For each --at time (FOUNDRY_NOW) both versions get a fresh copy and run each
command below in turn. Copies live under ~/.local/state/foundry-tests and are removed at the end. Exit 1 on any
difference. tests/test_parity_01198.py runs it on the made-up state."""

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import jail  # noqa: E402

TESTS = os.path.dirname(HERE)
SCRATCH = os.path.expanduser("~/.local/state/foundry-tests")
STREAM = ["watch", "stream", "--kind", "all"]
COMMANDS = ([*STREAM, "--once"], [*STREAM, "--max-minutes", "2.3"],  # 2.3 min: one full steady tick, then its deadline
            [*STREAM, "--max-minutes", "2.3"],  # re-armed: what the first one said is not said again
            ["up", "--check"], ["up"], ["pr", "age", "--dry-run"], ["inventory", "--json"], ["report", "handover"],
            ["decide", "digest"], ["intake", "status"], ["board", "--format", "json"])
SKIP = {"archive", "handoffs", "import", "settings-proposal", "streams", "trust-backups", "owner-nonce", "journal.jsonl.1",
        "enforce.log.1", "watch.log.1", "metrics-cache.json"}
LIVE = ("launching", "running", "idle")
GIT_ENV = {**{f"GIT_{who}_{k}": v for who in ("AUTHOR", "COMMITTER")
              for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"), ("DATE", "2026-01-01T00:00:00Z"))},
           "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}


class Refused(Exception):
    pass


def files(state):
    out = {}
    for name in sorted(os.listdir(state)):
        p = os.path.join(state, name)
        if name not in SKIP and not name.startswith(".") and not name.endswith(".lock") and os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                out[name] = f.read()
    return out


class Pass:
    """One version's own directory: state/ (a copy, its paths rewritten), fs/ (what stands for the home), calls."""

    def __init__(self, work, name, root, frozen, at, gh, record=False):
        self.dir, self.root, self.record = os.path.join(work, name), root, record
        self.state, self.fs, self.calls = (os.path.join(self.dir, x) for x in ("state", "fs", "calls.jsonl"))
        for d in (self.state, self.fs, os.path.join(self.dir, "tmp")):
            os.makedirs(d)
        # the warm-up also writes the tape, which lies beside the passes
        self.writable = work if record else self.dir
        if not jail.proven(self.writable):
            raise Refused("refused: this machine cannot show that a pass is unable to change anything outside its directory "
                          "(sandbox-exec, macOS only)")
        home = os.path.expanduser("~")
        for name_, text in files(frozen).items():
            with open(os.path.join(self.state, name_), "w", encoding="utf-8") as f:
                f.write(text.replace(home + "/", self.fs + "/").replace(home + '"', self.fs + '"'))
        self.env = self._env(work, at, gh)

    def _env(self, work, at, gh):
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("FOUNDRY_", "CLAUDE", "GIT_"))}
        sample = os.path.join(self.dir, "sample.json")
        with open(sample, "w") as f:
            json.dump({"load_per_cpu": 0.5, "mem_reclaimable_pct": 50, "disk_free_gb": 200, "docker_cpu_pct": 0}, f)
        return {**keep, **GIT_ENV, "HOME": self.fs, "PARITY_HOME": os.path.expanduser("~"), "TMPDIR": os.path.join(self.dir, "tmp"),
                "FOUNDRY_STATE_DIR": self.state, "FOUNDRY_NOW": at, "FOUNDRY_CLAUDE": f"{sys.executable} {TESTS}/fake_claude.py",
                "FOUNDRY_GH": f"{sys.executable} {HERE}/stub.py" if gh else f"{sys.executable} {TESTS}/fake_gh.py",
                "FAKE_GH_DATA": os.path.join(work, "gh.json"), "FAKE_CLAUDE_DATA": os.path.join(work, "claude.json"),
                "FAKE_CLAUDE_LOG": self.calls, "FOUNDRY_DOCKER": "false", "FOUNDRY_LSOF": "false",
                "FOUNDRY_NOTIFY_CMD": "true", "FOUNDRY_CAFFEINATE": "true", "FOUNDRY_BATTERY_FAKE": "{}",
                "FOUNDRY_SAMPLE_JSON": sample, "FOUNDRY_MCP_FAKE": json.dumps({"connected": []}), "FOUNDRY_TEST_ANCESTORS": "[]",
                "FOUNDRY_MANAGED_SETTINGS": os.path.join(work, "none.json"), "PYTHONDONTWRITEBYTECODE": "1",
                "FOUNDRY_TRANSCRIPTS": os.path.join(self.dir, "none"), "PARITY_TAPE": os.path.join(work, "tape"),
                "PARITY_CALLS": self.calls, "PARITY_REAL_GH": json.dumps(gh or []), **({"PARITY_RECORD": "1"} if self.record else {})}

    def run(self, argv, check=False):
        return subprocess.run(jail.wrap(argv, self.writable, network=self.record), env=self.env, capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, cwd=self.dir, check=check)

    def make_worktrees(self):
        """A repository for each registered one and a linked worktree, with a draft in it, for each the state names. The
        same commits in every pass: fixed dates and names."""
        with open(os.path.join(self.state, "snapshot.json"), encoding="utf-8") as f:
            snap = json.load(f)
        try:
            with open(os.path.join(self.state, "repos.json"), encoding="utf-8") as f:
                repos = json.load(f)
        except (OSError, ValueError):
            repos = {}
        paths = {}
        for name, r in repos.items():
            p = str((r or {}).get("path") or "").replace("~/", self.fs + "/", 1)
            if p.startswith(self.fs + "/") and not os.path.exists(p):
                paths[name] = p
                self.run(["git", "init", "-q", "-b", (r or {}).get("default_branch") or "main", p], check=True)
                self.run(["git", "-C", p, "commit", "-q", "--allow-empty", "-m", "start"], check=True)
                if r.get("slug"):  # `gh pr view <branch>` reads the repository from it; nothing is fetched
                    self.run(["git", "-C", p, "remote", "add", r.get("remote") or "origin",
                              f"https://github.com/{r['slug']}.git"], check=True)
                    self.run(["git", "-C", p, "update-ref", f"refs/remotes/{r.get('remote') or 'origin'}/"
                              f"{r.get('default_branch') or 'main'}", "HEAD"], check=True)
        for uid, u in sorted(snap["units"].items()):
            for w in [u.get("worktree") or {}, *(u.get("worktrees") or [])]:
                p, main = str(w.get("path") or ""), paths.get(w.get("repo"))
                if main and p.startswith(self.fs + "/") and not os.path.exists(p) and w.get("branch"):
                    if self.run(["git", "-C", main, "worktree", "add", "-q", "-b", w["branch"], p]).returncode == 0:
                        os.makedirs(os.path.join(p, f".foundry-{uid}"), exist_ok=True)
                        with open(os.path.join(p, f".foundry-{uid}", "note.md"), "w") as f:
                            f.write("draft\n")

    def normal(self, text, roots):
        """What must differ between two passes: their directories, process ids and ages."""
        for a, b in ((self.state, "<STATE>"), (self.fs, "<HOME>"), (self.dir, "<PASS>"), *((r, "<ROOT>") for r in roots)):
            text = text.replace(a, b)
        return re.sub(r'"(pid|age_min)": ?\d+', r'"\1": 0', text)

    def foundry(self, cmd, roots):
        open(self.calls, "w").close()
        r = self.run([sys.executable, os.path.join(self.root, "scripts", "foundry.py"), *cmd])
        with open(self.calls, encoding="utf-8") as f:
            calls = f.read()
        tree = "\n".join(sorted(os.path.join(d, n) for d, subs, ns in os.walk(self.fs) for n in ns + subs if "/.git" not in d))
        got = {"exit": str(r.returncode), "stdout": r.stdout, "stderr": r.stderr, "calls": calls, "worktree files": tree,
               **{"file " + k: v for k, v in files(self.state).items()}}
        return {k: self.normal(v, roots) for k, v in got.items()}


def outside(calls):
    """How the outside calls went: two versions that both got no answer agree without having shown much."""
    n = {}
    for x in calls.splitlines():
        try:
            how, *args = json.loads(x)
        except (ValueError, TypeError):
            how, args = "", []
        if how not in ("answered", "failed", "REFUSED", "NOT ON THE TAPE"):
            how = "to a double"
        elif how != "answered":
            how += f" ({'api' if args[:1] == ['api'] else ' '.join(args[:2])})"  # never a repository's name
        n[how] = n.get(how, 0) + 1
    return f"{sum(n.values())} outside calls" + (": " + ", ".join(f"{v} {k}" for k, v in sorted(n.items())) if n else "")


def without_new_keys(valid, old_root, new_root):
    """prefs.valid.json is the merged prefs, so a new version's copy also holds its new keys: drop each one that is still
    at its shipped default (any other value stays, and shows as a difference)."""
    shipped = []
    for root in (old_root, new_root):
        with open(os.path.join(root, "defaults", "prefs.json")) as f:
            shipped.append(json.load(f))

    def drop(d, old, new):
        return {k: drop(v, old[k], new[k]) if isinstance(v, dict) and isinstance(old.get(k), dict) and k in new else v
                for k, v in d.items() if k in old or k not in new or v != new[k]}
    return json.dumps(drop(json.loads(valid), *shipped), ensure_ascii=False, indent=1)


def flat(value, path=""):
    """A JSON value as sorted `path = leaf` lines, so a difference names its field."""
    if isinstance(value, dict) and value:
        return [x for k in sorted(value) for x in flat(value[k], f"{path}.{k}")]
    if isinstance(value, list) and value:
        return [x for i, v in enumerate(value) for x in flat(v, f"{path}[{i}]")]
    return [f"{path} = {json.dumps(value, ensure_ascii=False)}"]


def made_up(work, scripts):
    """The state of state.py, in work/frozen."""
    env = {**os.environ, "FOUNDRY_STATE_DIR": os.path.join(work, "frozen"), "FOUNDRY_NOW": "2026-11-18T12:00:00+09:00",
           "HOME": os.path.join(work, "frozen-home"), "PYTHONDONTWRITEBYTECODE": "1", "FAKE_GH_DATA": os.path.join(work, "gh.json"),
           "FAKE_CLAUDE_DATA": os.path.join(work, "claude.json")}
    subprocess.run(jail.wrap([sys.executable, os.path.join(HERE, "state.py"), scripts], work), check=True, env=env)


def recorded(work, state):
    """A copy of an exported state in work/frozen, and the sessions it calls live as what claude lists."""
    frozen = os.path.join(work, "frozen")
    os.makedirs(frozen)
    for name, text in files(state).items():
        with open(os.path.join(frozen, name), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(frozen, "snapshot.json"), encoding="utf-8") as f:
        sessions = json.load(f)["sessions"].values()
    with open(os.path.join(work, "claude.json"), "w") as f:
        json.dump({"agents": [{"name": s["name"], "kind": "bg", "sessionId": s.get("session_id"), "id": s.get("bg_id"),
                               "status": "idle" if s["state"] == "idle" else "busy"} for s in sessions if s.get("state") in LIVE]}, f)


def compare(old, new, ats, state=None, gh=None, show=20, say=print):
    """(comparisons, different ones, {(at, n): old stdout}). gh: the argv the warm-up asks (default: the gh on PATH)."""
    roots = [os.path.abspath(old), os.path.abspath(new)]
    os.makedirs(SCRATCH, exist_ok=True)
    work = os.path.realpath(tempfile.mkdtemp(dir=SCRATCH, prefix="parity-"))
    os.makedirs(os.path.join(work, "tape"))
    checked, bad, said = 0, 0, {}
    try:
        if not jail.proven(work):
            raise Refused("refused: this machine cannot show that a pass is unable to change anything outside its directory "
                          "(sandbox-exec, macOS only)")
        frozen = os.path.join(work, "frozen")
        if state:
            gh = gh or [shutil.which("gh") or "false"]
            recorded(work, state)
        else:
            gh = None
            made_up(work, os.path.join(roots[0], "scripts"))
        for i, at in enumerate(ats):
            if state:
                warm = Pass(work, f"{i}-warm", roots[0], frozen, at, gh, record=True)
                warm.make_worktrees()
                for cmd in COMMANDS:
                    warm.foundry(cmd, roots)
            sides = []
            for side, root in zip(("old", "new"), roots):  # one after the other at one path: some ids are hashes of paths
                p = Pass(work, "pass", root, frozen, at, gh)
                if state:
                    p.make_worktrees()
                sides.append([p.foundry(cmd, roots) for cmd in COMMANDS])
                os.rename(p.dir, os.path.join(work, f"{i}-{side}"))
            for n, (cmd, a, b) in enumerate(zip(COMMANDS, *sides)):
                if "file prefs.valid.json" in b:
                    b["file prefs.valid.json"] = without_new_keys(b["file prefs.valid.json"], *roots)
                for got in (a, b):
                    for key in ("file board.json", *(["stdout"] if cmd[0] == "board" else [])):
                        if got.get(key):
                            got[key] = "\n".join(flat(json.loads(got[key])))
                said[(at, n)] = a["stdout"]
                diffs = [k for k in sorted(set(a) | set(b)) if a.get(k) != b.get(k)]
                checked, bad = checked + 1, bad + bool(diffs)
                say(f"{'DIFF' if diffs else 'same'}  {at}  {' '.join(cmd)}  (exit {a['exit']}, {len(a['stdout'].splitlines())} lines, "
                    f"{outside(a['calls'])})")
                for k in diffs:
                    d = list(difflib.unified_diff((a.get(k) or "").splitlines(), (b.get(k) or "").splitlines(), lineterm="", n=0))
                    say(f"    {k}: {sum(x[:1] in '+-' and x[:3] not in ('+++', '---') for x in d)} line(s) differ")
                    if show:
                        say("\n".join("      " + x[:300] for x in d[2:2 + show]))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return checked, bad, said


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--old", required=True)
    a.add_argument("--new", required=True)
    a.add_argument("--state", help="a copy made by `foundry state export`; its content is shown in differences unless --counts")
    a.add_argument("--at", action="append", required=True)
    a.add_argument("--print", action="store_true", help="also print what the streams said")
    a.add_argument("--counts", action="store_true", help="name what differs, without its text")
    a = a.parse_args()
    try:
        checked, bad, said = compare(a.old, a.new, a.at, a.state, show=0 if a.counts else 20)
    except Refused as ex:
        print(ex, file=sys.stderr)
        return 2
    if a.print:
        for (at, n), out in said.items():
            if COMMANDS[n][:2] == ["watch", "stream"]:
                print(f"--- {at} {' '.join(COMMANDS[n])}\n{out}")
    print(f"{checked} comparisons, {bad} different")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
