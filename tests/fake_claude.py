"""A stand-in for `claude`: logs argv, cwd and CLAUDE_CONFIG_DIR (config_dir, null when absent) to FAKE_CLAUDE_LOG,
answers from the JSON in FAKE_CLAUDE_DATA.

Data keys: bg_id (default "bg1"), resume_id (the id a bare `--bg --resume` answers; default bg_id), bg_out
(overrides the whole --bg stdout), bg_fail, agents (list), agents_by_dir ({config dir or "" when unset: list}, over
agents), agents_fail_dirs (config dirs, "" when unset, whose `agents` listing exits 1), rm_rc, stop_rc, stop_gone
(stop answers "No session matching <id>", exit 1).
"""

import json
import os
import sys

args = sys.argv[1:]
cfg = os.environ.get("CLAUDE_CONFIG_DIR")
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as f:
    f.write(json.dumps({"argv": args, "cwd": os.getcwd(), "config_dir": cfg}) + "\n")
try:
    with open(os.environ["FAKE_CLAUDE_DATA"]) as f:
        data = json.load(f)
except OSError:
    data = {}

if args[:1] == ["agents"]:
    if (cfg or "") in (data.get("agents_fail_dirs") or []):
        print("error: simulated listing failure", file=sys.stderr)
        sys.exit(1)
    by_dir = data.get("agents_by_dir") or {}
    print(json.dumps(by_dir[cfg or ""] if (cfg or "") in by_dir else data.get("agents", [])))
elif args[:1] == ["rm"]:
    print("removed " + args[1])
    sys.exit(data.get("rm_rc", 0))
elif args[:1] == ["stop"]:
    if data.get("stop_gone"):
        print(f"No session matching {args[1]}", file=sys.stderr)
        sys.exit(1)
    print("stopped " + args[1])
    sys.exit(data.get("stop_rc", 0))
elif "--bg" in args:
    if data.get("bg_fail"):
        print(data.get("bg_err") or "error: simulated failure", file=sys.stderr)
        sys.exit(1)
    bid = data.get("bg_id", "bg1")
    if "--resume" in args and "-n" not in args:
        bid = data.get("resume_id", bid)
    print(data.get("bg_out") or f"backgrounded · {bid}")
else:
    sys.exit(2)
