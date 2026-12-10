"""Which tracked PRs the github stream reads in a cycle (prefs github_poll), so the shared GitHub token lasts.

fast   read every cycle: an open unit waits on the PR (review, CI, merge), the PR is approved (the owner merges it
       next), its unit waits on the owner, is an open release unit or has a live lead, the PR changed within fast_window_min, it was never read, or `foundry pr refresh` marked it.
slow   an open PR with none of those: read after slow_steps_min[n] minutes, n = reads in a row with no change
       (reset to fast by any change). Quiet hours (prefs slack_quiet) stretch it to quiet_max_min, a low API budget to
       budget_low_max_min; the fast tier is never stretched.
done   merged: read every merged_check_min, closed: every closed_check_min (a reopen), unless a wait names it.

The budget comes from `gh api rate_limit`, which GitHub does not count. watch-github-tiers.json holds each PR's last
read, change and idle count across stream restarts; watch-github-force.json holds `foundry pr refresh` marks, written
only by the CLI and read only by the stream."""

import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import graph  # noqa: E402
import prefs  # noqa: E402

TIERS = "watch-github-tiers.json"
FORCE = "watch-github-force.json"
DEFAULTS = {"fast_window_min": 120, "slow_steps_min": [4, 8, 15], "quiet_max_min": 30, "merged_check_min": 360,
            "closed_check_min": 60, "budget_low": 1000, "budget_low_max_min": 60}
BUDGET_FLOOR = 300  # points left (core or GraphQL) below which the slow and done tiers are not read at all
DONE = ("MERGED", "CLOSED")
FORCE_KEEP_H = 24


def conf(p):
    return {**DEFAULTS, **((p or {}).get("github_poll") or {})}


def core(fp):
    """A fingerprint without its version suffix: a FP_VERSION bump re-records every PR but is no change."""
    return re.sub(r"\|v\d+$", "", fp or "")


def _read(path, default):
    try:
        with open(cl.path(path)) as f:
            d = json.load(f)
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def force(ref, now=None):
    """`foundry pr refresh <ref>`: the stream reads the PR in its next cycle and treats it as just changed."""
    now = now or cl.now()
    marks = {r: t for r, t in _read(FORCE, {}).items()
             if (cl.parse_ts(t) or now) > now - dt.timedelta(hours=FORCE_KEEP_H)}
    marks[ref] = cl.iso(now)
    cl.write_atomic(cl.path(FORCE), json.dumps(marks))


def budget():
    """{"core", "graphql": points left, "reset": the earlier reset} from GitHub's free rate_limit endpoint, or None."""
    gh = shlex.split(os.environ.get("FOUNDRY_GH", "gh"))
    try:
        r = subprocess.run([*gh, "api", "rate_limit"], capture_output=True, text=True, timeout=20)
        res = json.loads(r.stdout or "null")["resources"]
        out = {k: int(res[k]["remaining"]) for k in ("core", "graphql")}
        out["reset"] = cl.iso(dt.datetime.fromtimestamp(min(int(res[k]["reset"]) for k in ("core", "graphql")),
                                                        dt.timezone.utc))
        return out
    except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, KeyError):
        return None


def budget_level(b, c):
    """ok, low (slow tier stretched) or floor (slow and done tiers skipped)."""
    if not b:
        return "ok"
    left = min(b["core"], b["graphql"])
    return "floor" if left < BUDGET_FLOOR else "low" if left < c["budget_low"] else "ok"


def waited(snap):
    """PR refs an open unit waits on (review, CI, merge): their change is what a parked lead wakes on."""
    import watch
    return {w["ref"] for u in snap["units"].values() if u.get("status") not in graph.CLOSED
            for w in u.get("waits") or [] if w.get("kind") in watch.PR_WAITS and w.get("ref")}


def fast_reason(snap, uid, ent, now, c, waits, ref, fp=""):
    if ref in waits:
        return "wait"
    if (str(fp).split("|") + ["", ""])[1].upper() == "APPROVED":  # approved and open: the owner merges it next
        return "approved"
    u = snap["units"].get(uid) or {}
    if u.get("status") == "waiting_owner":
        return "owner"
    if u.get("status") not in graph.CLOSED:
        import release
        if release.is_release_unit(u):
            return "release"
        if cl.lead_live(snap, u):
            return "lead"
    changed = cl.parse_ts(ent.get("changed") or "")
    if changed and now - changed < dt.timedelta(minutes=c["fast_window_min"]):
        return "recent"
    return None


def slow_minutes(ent, c, quiet, level):
    steps = [x for x in c["slow_steps_min"] if x > 0] or DEFAULTS["slow_steps_min"]
    m = steps[min(int(ent.get("idle") or 0), len(steps) - 1)]
    if quiet:
        m = max(m, c["quiet_max_min"])
    if level == "low":
        m = max(m, c["budget_low_max_min"])
    return m


def plan(snap, refs, seen, tiers, marks, now, p, level="ok"):
    """{ref: tier} for the refs to read this cycle (refs: {ref: unit}). Tiers: new, forced, wait, release, lead,
    recent (fast), slow, done."""
    c = conf(p)
    waits = waited(snap)
    quiet = prefs.in_window(now, p["slack_quiet"], prefs.tz(p))
    out = {}
    for ref, uid in refs.items():
        ent = tiers.get(ref) or {}
        mark = marks.get(ref)
        if mark and mark > (ent.get("forced") or ""):
            out[ref] = "forced"
            continue
        if not seen.get(ref) or not ent.get("read"):
            out[ref] = "new"
            continue
        why = fast_reason(snap, uid, ent, now, c, waits, ref, seen[ref])
        state = str(seen[ref]).split("|", 1)[0].upper()
        if why == "wait" or (why and state not in DONE):
            out[ref] = why
            continue
        if level == "floor":
            continue
        last = cl.parse_ts(ent["read"])
        if state in DONE:
            every, tier = c["merged_check_min" if state == "MERGED" else "closed_check_min"], "done"
        else:
            every, tier = slow_minutes(ent, c, quiet, level), "slow"
        if not last or now - last >= dt.timedelta(minutes=every):
            out[ref] = tier
    return out


def after_read(tiers, ref, old_fp, new_fp, now, tier, marks):
    """Record one read: a change (or a refresh mark) resets the PR to fast, no change backs it off a step."""
    ent = tiers.setdefault(ref, {})
    if tier == "forced" or not old_fp or core(old_fp) != core(new_fp):  # a first look counts as a change
        ent["changed"] = cl.iso(now)
        ent["idle"] = 0
    elif tier in ("slow", "done"):
        ent["idle"] = int(ent.get("idle") or 0) + 1
    if tier == "forced":
        ent["forced"] = marks.get(ref)
    ent["read"] = cl.iso(now)


def prune(tiers, refs):
    """Drop PRs the stream no longer tracks; keep the budget note."""
    return {k: v for k, v in tiers.items() if k in refs or k.startswith("_")}
