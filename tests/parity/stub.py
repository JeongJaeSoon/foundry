"""Stands in for gh, claude and git while tests/parity/compare.py runs two versions of foundry on one recorded state.

`stub.py gh|claude|git <args>`: a read is answered from the recording (made once, through the real program), or passed to
the real git. Anything that could change something outside the copied state is refused. Every call is logged, so two
versions can also be compared by what they tried to do."""

import hashlib
import json
import os
import re
import subprocess
import sys

GIT_READS = {"rev-parse", "rev-list", "status", "log", "remote", "for-each-ref", "merge-base", "ls-files", "diff", "show",
             "cat-file", "check-ignore", "symbolic-ref", "ls-tree", "cherry", "show-ref"}


def git_verb(args):
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in ("-C", "-c") else 1
    return args[i:]


def reads(tool, args):
    if tool == "claude":
        return args[:1] == ["agents"]
    if tool == "git":
        v = git_verb(args)
        return bool(v) and (v[0] in GIT_READS and not (v[0] == "remote" and v[1:2] not in ([], ["-v"], ["get-url"]))
                            or v[:2] == ["worktree", "list"] or v[0] == "branch" and v[1:2] in (["--list"], ["--show-current"]))
    if args[:2] in (["pr", "view"], ["pr", "list"], ["search", "prs"], ["search", "issues"], ["auth", "status"]):
        return True
    if args[:2] == ["api", "graphql"]:
        query = next((a.split("=", 1)[1] for a in args if a.startswith("query=")), "")
        return bool(re.match(r"\s*(query\b|\{)", query)) and "mutation" not in query
    return args[:1] == ["api"] and not set(args) & {"-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"}


def main():
    tool, args = sys.argv[1], sys.argv[2:]
    ok = reads(tool, args)
    with open(os.environ["PARITY_CALLS"], "a") as f:
        f.write(json.dumps([tool, "read" if ok else "REFUSED", *args]) + "\n")
    if not ok:
        print("parity stub: refused", file=sys.stderr)
        return 1
    real = os.environ[f"PARITY_REAL_{tool.upper()}"]
    if tool == "git":
        return subprocess.run([real, *args]).returncode
    key = hashlib.sha256(json.dumps([tool, *args]).encode()).hexdigest()[:24]
    path = os.path.join(os.environ["PARITY_TAPE"], key + ".json")
    if not os.path.exists(path):
        env = {**os.environ, "HOME": os.environ["PARITY_HOME"]}
        r = subprocess.run([real, *args], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
        with open(path, "w") as f:
            json.dump([r.returncode, r.stdout, r.stderr], f)
    with open(path) as f:
        rc, out, err = json.load(f)
    sys.stdout.write(out)
    sys.stderr.write(err)
    return rc


if __name__ == "__main__":
    sys.exit(main())
