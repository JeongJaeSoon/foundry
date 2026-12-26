"""Run two versions of foundry on copies of one recorded state and compare what they print, journal, write and call.

    python3 tests/parity/compare.py --old <checkout> --new <checkout> [--state <copy of a state dir>] --at <ISO time> ...

Without --state both run on the made-up state of state.py, against the suite's gh and claude doubles. With one, gh and
claude go through stub.py, which only reads. For each --at time (FOUNDRY_NOW) both versions start from the same copy and
run each command below in turn. Copies live under ~/.local/state/foundry-tests and are removed at the end. Exit 1 on any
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
TESTS = os.path.dirname(HERE)
SCRATCH = os.path.expanduser("~/.local/state/foundry-tests")
STREAM = ["watch", "stream", "--kind", "all"]
COMMANDS = ([*STREAM, "--once"], [*STREAM, "--max-minutes", "2.3"],  # 2.3 min: one full steady tick, then its deadline
            [*STREAM, "--max-minutes", "2.3"],  # re-armed: what the first one said is not said again
            ["up", "--check"], ["up"], ["pr", "age", "--dry-run"], ["inventory", "--json"], ["report", "handover"],
            ["decide", "digest"], ["intake", "status"], ["board", "--format", "json"])
SKIP = {"archive", "handoffs", "import", "settings-proposal", "streams", "trust-backups", "owner-nonce", "journal.jsonl.1",
        "enforce.log.1", "watch.log.1", "metrics-cache.json"}


def copy_state(src, dst):
    os.makedirs(dst)
    for name in os.listdir(src):
        p = os.path.join(src, name)
        if name not in SKIP and not name.startswith(".") and not name.endswith(".lock") and os.path.isfile(p):
            shutil.copy2(p, os.path.join(dst, name))


def env_for(work, side, at, recorded):
    keep = {k: v for k, v in os.environ.items() if not k.startswith(("FOUNDRY_", "CLAUDE"))}
    home = os.path.join(work, side + "-home")
    os.makedirs(home, exist_ok=True)
    stub = f"{sys.executable} {os.path.join(HERE, 'stub.py')}"
    calls = os.path.join(work, side + "-calls.jsonl")
    sample = os.path.join(work, "sample.json")
    with open(sample, "w") as f:
        json.dump({"load_per_cpu": 0.5, "mem_reclaimable_pct": 50, "disk_free_gb": 200, "docker_cpu_pct": 0}, f)
    gh, claude = stub + " gh", stub + " claude"
    if not recorded:
        gh, claude = (f"{sys.executable} {os.path.join(TESTS, x)}" for x in ("fake_gh.py", "fake_claude.py"))
    return {**keep, "HOME": home, "PARITY_HOME": os.path.expanduser("~"), "FOUNDRY_STATE_DIR": os.path.join(work, side),
            "FOUNDRY_NOW": at, "FOUNDRY_GH": gh, "FOUNDRY_CLAUDE": claude, "FOUNDRY_GIT": stub + " git",
            "FAKE_GH_DATA": os.path.join(work, "gh.json"), "FAKE_CLAUDE_DATA": os.path.join(work, "claude.json"),
            "FAKE_CLAUDE_LOG": calls, "FOUNDRY_DOCKER": "false", "FOUNDRY_LSOF": "false", "FOUNDRY_NOTIFY_CMD": "true",
            "FOUNDRY_CAFFEINATE": "true", "FOUNDRY_WORKTREE_DIRS": "", "FOUNDRY_BATTERY_FAKE": "{}",
            "FOUNDRY_SAMPLE_JSON": sample, "FOUNDRY_MCP_FAKE": json.dumps({"connected": []}), "FOUNDRY_TEST_ANCESTORS": "[]",
            "FOUNDRY_MANAGED_SETTINGS": os.path.join(work, "none.json"), "PYTHONDONTWRITEBYTECODE": "1",
            "FOUNDRY_TRANSCRIPTS": os.path.expanduser("~/.claude/projects") if recorded else os.path.join(work, "none"),
            "PARITY_TAPE": os.path.join(work, "tape"), "PARITY_CALLS": calls,
            **{f"PARITY_REAL_{t.upper()}": shutil.which(t) or "false" for t in ("gh", "claude", "git")}}


def files(state):
    out = {}
    for name in sorted(os.listdir(state)):
        p = os.path.join(state, name)
        if name not in SKIP and not name.startswith(".") and os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                out[name] = f.read()
    return out


def normal(text, work, side, root):
    """What must differ between two copies: their directories, process ids and ages."""
    for a, b in ((os.path.join(work, side), "<STATE>"), (root, "<ROOT>")):
        text = text.replace(a, b)
    return re.sub(r'"(pid|age_min)": ?\d+', r'"\1": 0', text)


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


def run_side(root, work, side, env, cmd):
    open(env["PARITY_CALLS"], "w").close()
    r = subprocess.run([sys.executable, os.path.join(root, "scripts", "foundry.py"), *cmd], env=env, capture_output=True,
                       text=True, stdin=subprocess.DEVNULL, cwd=work)
    with open(env["PARITY_CALLS"]) as f:
        calls = f.read()
    got = {"exit": str(r.returncode), "stdout": r.stdout, "stderr": r.stderr, "calls": calls,
           **{"file " + k: v for k, v in files(env["FOUNDRY_STATE_DIR"]).items()}}
    return {k: normal(v, work, side, root) for k, v in got.items()}


def compare(old, new, ats, state=None, ignore=(), show=20, say=print):
    """(comparisons, different ones, {command: old stdout}). ignore: result keys a new version may change on purpose."""
    sides = {"old": os.path.abspath(old), "new": os.path.abspath(new)}
    os.makedirs(SCRATCH, exist_ok=True)
    work = tempfile.mkdtemp(dir=SCRATCH, prefix="parity-")
    os.makedirs(os.path.join(work, "tape"))
    checked, bad, said = 0, 0, {}
    try:
        frozen = os.path.join(work, "frozen")  # one frozen copy: a live state moves while this runs
        if state:
            copy_state(state, frozen)
        else:
            subprocess.run([sys.executable, os.path.join(HERE, "state.py"), os.path.join(sides["old"], "scripts")], check=True,
                           env={**env_for(work, "old", ats[0], False), "FOUNDRY_STATE_DIR": frozen})
        for at in ats:
            envs = {}
            for side in sides:
                copy_state(frozen, os.path.join(work, side))
                envs[side] = env_for(work, side, at, bool(state))
            for n, cmd in enumerate(COMMANDS):
                got = {side: run_side(root, work, side, envs[side], cmd) for side, root in sides.items()}
                if "file prefs.valid.json" in got["new"]:
                    got["new"]["file prefs.valid.json"] = without_new_keys(got["new"]["file prefs.valid.json"], *sides.values())
                for side in sides:
                    for key in ("file board.json", *(["stdout"] if cmd[0] == "board" else [])):
                        if got[side].get(key):
                            got[side][key] = "\n".join(flat(json.loads(got[side][key])))
                said[(at, n)] = got["old"]["stdout"]
                diffs = [k for k in sorted(set(got["old"]) | set(got["new"]))
                         if k not in ignore and got["old"].get(k) != got["new"].get(k)]
                checked, bad = checked + 1, bad + bool(diffs)
                say(f"{'DIFF' if diffs else 'same'}  {at}  {' '.join(cmd)}  (exit {got['old']['exit']}, "
                    f"{len(got['old']['stdout'].splitlines())} lines, {len(got['old']['calls'].splitlines())} outside calls)")
                for k in diffs:
                    d = difflib.unified_diff((got["old"].get(k) or "").splitlines(), (got["new"].get(k) or "").splitlines(),
                                             "old " + k, "new " + k, lineterm="", n=0)
                    say("\n".join("    " + x[:300] for x in list(d)[:show]))
            for side in sides:
                shutil.rmtree(os.path.join(work, side))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return checked, bad, said


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--old", required=True)
    a.add_argument("--new", required=True)
    a.add_argument("--state")
    a.add_argument("--at", action="append", required=True)
    a.add_argument("--print", action="store_true", help="also print what the streams said")
    a = a.parse_args()
    checked, bad, said = compare(a.old, a.new, a.at, a.state)
    if a.print:
        for (at, n), out in said.items():
            if COMMANDS[n][:2] == ["watch", "stream"]:
                print(f"--- {at} {' '.join(COMMANDS[n])}\n{out}")
    print(f"{checked} comparisons, {bad} different")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
