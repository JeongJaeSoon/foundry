"""Model routing: one table (defaults/models.json) gives every spawn its model and effort.

A lead names the kind of work on a `KIND:` line of the Agent prompt, beside `UNIT:`; the table gives the model and
effort, and the PreToolUse hook writes them into the call. The same hook refuses the spawns that break
"one ticket, one worker": a second impl hand on a unit, a new fix hand while the first one can still be messaged,
and a verify with no `PR:` line or on a PR whose recorded CI is red. An `ESCALATION: <reason>` line, a retry with
the same prompt, a resume and anything it cannot read pass.
"""

import hashlib
import json
import os
import re

import foundrylib as cl
import roles

TABLE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "defaults", "models.json")
# Header lines stay on their own line: `[ \t]` never lets a value run on into the next line.
KIND_RE = re.compile(r"^[ \t]*KIND:[ \t]*([\w-]+)[ \t]*$", re.M | re.I)
PR_RE = re.compile(r"^[ \t]*PR:[ \t]*([\w.-]+/[\w.-]+)#(\d+)[ \t]*$", re.M | re.I)
ESCALATION_RE = re.compile(r"^[ \t]*ESCALATION:[ \t]*(\S.*)$", re.M | re.I)
LIVE = ("running", "stopped")  # a stopped subagent of the same session still wakes on SendMessage
PENDING_FRESH_S = 30 * 60

_TABLE = None


def table():
    global _TABLE
    if _TABLE is None:
        with open(TABLE_PATH) as f:
            _TABLE = json.load(f)
    return _TABLE


def prompt_hash(prompt):
    return hashlib.sha256(" ".join((prompt or "").split()).encode()).hexdigest()[:16]


def header(prompt):
    """(kind or None, pr ref or None, escalation reason or None) from the prompt's header lines."""
    p = prompt or ""
    k, pr, esc = KIND_RE.search(p), PR_RE.search(p), ESCALATION_RE.search(p)
    return (k.group(1).lower() if k else None, f"{pr.group(1)}#{pr.group(2)}" if pr else None,
            esc.group(1).strip() if esc else None)


def kind_for(target, kind=None):
    t = table()
    return kind or t["default_kind"].get(target) or t["default_kind"]["*"]


def route(caller, target, kind=None):
    """{model, effort, kind} the table gives this spawn, {error} for an unknown kind, or None when the table does
    not govern it (outside foundry, the foreman's configured extra agents)."""
    t = table()
    if target in t["roles"]:
        return dict(t["roles"][target], kind=None)
    if caller not in (roles.LEAD, roles.BOSS) and target != "foundry:advisor":
        return None
    k = kind_for(target, kind)
    row = t["kinds"].get(k)
    if not row:
        return {"error": f"unknown KIND {k!r}; the table (defaults/models.json) has: {', '.join(sorted(t['kinds']))}"}
    return {"model": row["model"], "effort": row["effort"], "kind": k}


def effort_for(row, asked):
    """The table's effort, or the caller's when it is an escalation step the table allows for that model."""
    if asked and asked in table()["escalation_effort"].get(row["model"], []):
        return asked
    return row["effort"]


def _open_pr(snap, uid):
    return any(p.get("state") == "OPEN" for p in (snap["units"].get(uid) or {}).get("prs") or [])


def _pr_ci(snap, ref):
    repo, num = ref.split("#", 1)
    for u in snap["units"].values():
        for p in u.get("prs") or []:
            if p.get("repo") == repo and p.get("number") == int(num):
                return p.get("ci")
    return None


def _prior(snap, uid, tool_use_id, now):
    """Earlier spawns on this unit that carry a kind: started agents, and fresh unbound PreToolUse records."""
    out = [dict(a, started_ts=a.get("started")) for a in (snap.get("agents") or {}).values()
           if a.get("unit") == uid and a.get("kind")]
    for p in snap.get("pending_spawns") or []:
        t = cl.parse_ts(p.get("ts"))
        if (p.get("unit") == uid and p.get("kind") and not p.get("bound") and p.get("tool_use_id") != tool_use_id
                and t and (now - t).total_seconds() < PENDING_FRESH_S):
            out.append(dict(p, status="spawned", started_ts=p.get("ts")))
    return out


def blocks(snap, uid, session, kind, prompt, tool_use_id=None, now=None):
    """(deny reason or None, note for the log). Only lead and boss spawns come here."""
    _, pr, esc = header(prompt)
    rules = table()["rules"]
    if kind in rules["verify_kinds"]:
        if not pr:
            return (f"A {kind} hand needs the PR it checks: put a `PR: owner/repo#n` line in the prompt "
                    "(verify a pushed PR, after its CI is green)."), "verify without PR"
        ci = _pr_ci(snap, pr)
        if ci == "failure":
            return (f"CI on {pr} is red (recorded ci=failure): fix it first, then verify. If it has gone green "
                    f"since, `foundry pr refresh {pr}` records that."), "verify on red CI"
        return None, f"verify {pr} ci={ci or 'unrecorded'}"
    if kind not in rules["impl_kinds"] or not uid:
        return None, "no rule" if uid else "no unit"
    if esc:
        return None, f"escalation: {esc[:120]}"
    now = now or cl.now()
    prior = _prior(snap, uid, tool_use_id, now)
    phash = prompt_hash(prompt)
    if any(a.get("phash") == phash for a in prior):
        return None, "retry of the same prompt"
    impl = [a for a in prior if a.get("kind") in rules["impl_kinds"]]
    if kind == "impl":
        window = rules["impl_window_hours"] * 3600
        recent = [a for a in impl if (t := cl.parse_ts(a.get("started_ts"))) and (now - t).total_seconds() < window]
        first = (recent or impl or [None])[0]
        if first and (recent or _open_pr(snap, uid)):
            who = first.get("name") or first.get("agent_id") or first.get("type")
            return (f"Unit {uid} already has its implementation hand ({who}); one ticket, one worker. Send the next "
                    "step to that hand (SendMessage), or spawn a `KIND: fix` hand if it is gone. A deliberate "
                    "restart after a failed escalation carries an `ESCALATION: <why>` line."), "second impl"
    live = [a for a in impl if a.get("session") == session and a.get("status") in LIVE + ("spawned",)]
    if kind == "fix" and live:
        who = live[0].get("name") or live[0].get("agent_id")
        return (f"The hand that implemented unit {uid} ({who}) can still be messaged: send it the findings with "
                "SendMessage so it fixes its own work. A fresh hand needs an `ESCALATION: <why>` line."), "fix while original lives"
    return None, "first of its kind"
