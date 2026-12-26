"""Stands in for gh while compare.py runs on a recorded state: `stub.py <args>`.

A read is answered from the tape. Only the warm-up pass ($PARITY_RECORD set) may ask the real gh, and puts the answer on
the tape; the compared passes get what is there or a failure, so both versions see the same GitHub. Anything but a read is
refused. Every call is logged with how it went, so two versions are also compared by what they asked."""

import hashlib
import json
import os
import re
import subprocess
import sys


def reads(args):
    if args[:2] in (["pr", "view"], ["pr", "list"], ["pr", "diff"], ["repo", "view"], ["search", "prs"], ["search", "issues"], ["auth", "status"]):
        return True
    if args[:2] == ["api", "graphql"]:
        query = next((a.split("=", 1)[1] for a in args if a.startswith("query=")), "")
        return bool(re.match(r"\s*(query\b|\{)", query)) and "mutation" not in query
    return args[:1] == ["api"] and not any(a.startswith(("-X", "--method", "-f", "-F", "--field", "--raw-field", "--input"))
                                           for a in args)


def answer(args):
    """(how it went, exit code, stdout, stderr)"""
    if not reads(args):
        return "REFUSED", 1, "", "parity stub: REFUSED\n"
    where = os.path.relpath(os.getcwd(), os.path.realpath(os.environ["HOME"]))  # gh reads the repository from it
    key = json.dumps([where, *args])
    path = os.path.join(os.environ["PARITY_TAPE"], hashlib.sha256(key.encode()).hexdigest()[:24] + ".json")
    if not os.path.exists(path):
        if not os.environ.get("PARITY_RECORD"):
            return "NOT ON THE TAPE", 1, "", "parity stub: NOT ON THE TAPE\n"
        r = subprocess.run([*json.loads(os.environ["PARITY_REAL_GH"]), *args], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, env={**os.environ, "HOME": os.environ["PARITY_HOME"]})
        with open(path, "w") as f:
            json.dump([r.returncode, r.stdout, r.stderr], f)
    with open(path) as f:
        rc, out, err = json.load(f)
    return "failed" if rc else "answered", rc, out, err


def main():
    args = sys.argv[1:]
    how, rc, out, err = answer(args)
    with open(os.environ["PARITY_CALLS"], "a") as f:
        f.write(json.dumps([how, *args], ensure_ascii=False) + "\n")
    sys.stdout.write(out)
    sys.stderr.write(err)
    return rc


if __name__ == "__main__":
    sys.exit(main())
