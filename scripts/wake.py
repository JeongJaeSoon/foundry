"""The trial of the two ways to wake the foreman (prefs `wake.compare`, off by default).

The stream in use stays the only one that polls, records and acts. With the trial on it also keeps each line it prints in
watch-printed.jsonl, and the foreman arms a second background command beside it, `foundry watch shadow`: it sends nothing
and changes nothing, waits for lines past the last one it handed over, prints them and exits, which is how
`foundry watch stream --kind all --until-line` wakes the foreman. `foundry watch compare` then says which lines reached the
foreman one way only, how late, and how often each way woke him with nothing to say.

It shows the waking on real days. That the exiting stream finds the same lines as the one it replaces is shown by the
tests: both run the same cycles (tests/test_wake_01201.py)."""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

LEDGER = "watch-printed.jsonl"
SHADOW = "watch-shadow.json"  # {"upto": n, "arms": [{"ts", "exit", "lines"}]}
POLL_S = 5
SETTLE_S = 20  # a pass prints over some seconds: hand over once this long passed with no new line
KEEP_ROWS = 5000
LATE_MIN = 10
ARM = {"kind": "shadow", "line": "re-arm: shadow", "tool": "Bash", "command": "foundry watch shadow", "run_in_background": True}


def rows():
    out = []
    try:
        with open(cl.path(LEDGER), encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:  # a line cut by a crash
                    continue
    except OSError:
        pass
    return out


def keep(line):
    """Called by the one stream that holds the instance, so rows are numbered by a single writer."""
    try:
        got = rows()
        row = json.dumps({"n": (got[-1]["n"] if got else 0) + 1, "ts": cl.iso(), "line": line}, ensure_ascii=False) + "\n"
        if len(got) >= KEEP_ROWS:
            cl.write_atomic(cl.path(LEDGER), "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in got[-KEEP_ROWS // 2:]) + row)
        else:
            with open(cl.path(LEDGER), "a", encoding="utf-8") as f:
                f.write(row)
    except OSError as ex:  # the trial never costs a line
        cl.append_log("watch.log", {"stream": "wake", "error": str(ex)[:200]})


def shadow_state():
    try:
        with open(cl.path(SHADOW)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def shadow(max_hours):
    """Wait for lines the stream printed since the last hand-over, print them, and exit. The first run starts at now."""
    st = shadow_state()
    if st is None:
        got = rows()
        st = {"from": got[-1]["n"] if got else 0, "upto": got[-1]["n"] if got else 0, "arms": []}
    arm = {"ts": cl.iso(), "exit": None, "lines": 0}
    st["arms"] = [*st["arms"], arm][-2000:]
    cl.write_atomic(cl.path(SHADOW), json.dumps(st))
    cl.claim_instance("shadow")
    end, seen, still = time.time() + max_hours * 3600, 0, time.time()
    try:
        while cl.owns_instance("shadow"):
            new = [r for r in rows() if r["n"] > st["upto"]]
            if len(new) != seen:
                seen, still = len(new), time.time()
            if (new and time.time() - still >= SETTLE_S) or time.time() >= end:
                for r in new:
                    print(f"[shadow {r['n']}] {r['line']}", flush=True)
                now = cl.iso()
                arm.update(exit=now, lines=len(new))
                st.setdefault("handed", {}).update({str(r["n"]): now for r in new})
                st["handed"] = dict(list(st["handed"].items())[-KEEP_ROWS:])
                st["upto"] = new[-1]["n"] if new else st["upto"]
                cl.write_atomic(cl.path(SHADOW), json.dumps(st))
                if new:
                    print("[shadow] a trial copy: the Monitor stream said these too. Arm `foundry watch shadow` again and do "
                          "nothing else for them.", flush=True)
                return 0
            time.sleep(POLL_S)
        return 0  # a newer shadow took over: it hands the lines over
    finally:
        cl.release_instance("shadow")


def compare(now=None):
    """What each way brought since the trial began."""
    now, st = now or cl.now(), shadow_state()
    if st is None:
        return {"error": "no trial yet: set prefs wake.compare true and arm what `foundry up --check` lists"}
    handed = st.get("handed") or {}
    printed = [r for r in rows() if r["n"] > st["from"]]
    late = lambda r: ((cl.parse_ts(handed[str(r["n"])]) - cl.parse_ts(r["ts"])).total_seconds())  # noqa: E731
    old = [r for r in printed if (now - cl.parse_ts(r["ts"])).total_seconds() > LATE_MIN * 60]
    missed = [r for r in old if str(r["n"]) not in handed]
    delays = sorted(late(r) for r in printed if str(r["n"]) in handed)
    ends = [a for a in st["arms"] if a["exit"]]
    return {"since": st["arms"][0]["ts"] if st["arms"] else None, "until": cl.iso(now), "lines_printed": len(printed),
            "handed_over": len(delays), "missed": [{"n": r["n"], "ts": r["ts"], "line": r["line"]} for r in missed],
            "not_yet": len(printed) - len(delays) - len(missed),
            "delay_s": {"median": delays[len(delays) // 2], "max": delays[-1]} if delays else None,
            "late": sum(d > LATE_MIN * 60 for d in delays), "shadow_wakes": len(ends),
            "shadow_quiet_wakes": sum(not a["lines"] for a in ends)}


def cmd(a):
    if a.sub == "shadow":
        return shadow(a.max_hours)
    res = compare()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 1 if res.get("error") or res["missed"] else 0


def add_watch_cli(w):
    s = w.add_parser("shadow", help="the wake trial (prefs wake.compare): hand over what the stream printed, by exiting")
    s.add_argument("--max-hours", type=float, default=8)
    s.set_defaults(func=cmd)
    w.add_parser("compare", help="the wake trial so far: lines one way missed, delays, quiet wakes").set_defaults(func=cmd)
