"""`foundry state export <dir>`: a copy of the recorded state in a new directory, for looking at it or for running another
version of foundry on it (tests/parity/compare.py) without touching the real one.

The owner's act: the copy holds unit texts, card questions, Slack texts and PR names in a place the state guards do not
cover. The state itself is only read, under the journal lock, so the copy is one moment."""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

# By name, so a file added later is not copied by accident. Never the owner nonces, trust backups, gateway names or logs.
FILES = ("journal.jsonl", "snapshot.json", "prefs.json", "prefs.valid.json", "prefs.materialized", "config.json", "repos.json",
         "repo_tags.json", "metrics.jsonl", "battery-said.json", "reviewer-load.json", "sweep-announced.json", "reclaim.json",
         "owner-digest.json")
WATCH = "watch-"  # the streams' own side files (what was said, what was read): watch-*.json


def names(src):
    return sorted(n for n in os.listdir(src) if os.path.isfile(os.path.join(src, n))
                  and (n in FILES or n.startswith(WATCH) and n.endswith(".json")))


def export(dest):
    """Copy the listed files into `dest`, which must not exist yet and must lie outside the state directory."""
    src = os.path.realpath(cl.state_dir())
    dest = os.path.abspath(os.path.expanduser(dest))
    real = os.path.realpath(dest)
    if os.path.commonpath([src, real]) == src:
        return {"error": f"refused: {dest} is inside the state directory"}
    if os.path.lexists(dest):
        return {"error": f"refused: {dest} exists already; name a new directory"}
    if not os.path.isdir(os.path.dirname(dest)):
        return {"error": f"refused: {os.path.dirname(dest)} is not a directory"}
    os.mkdir(dest, 0o700)  # this user only
    with cl.locked():
        got = names(src)
        for n in got:
            shutil.copy2(os.path.join(src, n), os.path.join(dest, n))
    return {"exported": dest, "files": got, "bytes": sum(os.path.getsize(os.path.join(dest, n)) for n in got),
            "note": "It holds unit, card and Slack texts: delete the directory when you are done with it."}


def cmd(a):
    err = cl.require_owner("exporting a copy of the state")
    if err:
        print(err, file=sys.stderr)
        return 2
    res = export(a.dir)
    if "error" in res:
        print(res["error"], file=sys.stderr)
        return 2
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


def add_cli(sp):
    s = sp.add_parser("state", help="the recorded state as files").add_subparsers(dest="sub", required=True)
    e = s.add_parser("export", help="copy the state into a new directory (the owner's act); the state is only read")
    e.add_argument("dir", help="a directory that does not exist yet, outside the state directory")
    e.add_argument("--by", choices=("owner",))
    e.set_defaults(func=cmd)
