"""Model-free watcher: poll every open wait once, record an event for each change.

The foreman runs it in its Monitor stream (`foundry watch stream --kind all`; see watchers.py). `poll` is the
one-shot form: the waits plus the sweep domain watchers (sweep.cycle). It never spawns a model; the stream prints
the events it writes as `event ...` lines, which wake the foreman.
"""

import argparse
import datetime as dt
import json
import os
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import graph  # noqa: E402


# The PR state each poll saw, by ref: poll_waits reads it to clear the waits of a merged or closed PR.
PR_STATE = {}
PR_WAITS = ("pr-review", "pr-merge", "ci", "mergeable")
UNSETTLED = ("", "UNKNOWN", "BLOCKED")  # a mergeable wait clears on any other mergeStateStatus
DONE_PR = ("MERGED", "CLOSED")
PR_REF_RE = re.compile(r"^[\w.-]+/[\w.-]+#\d+$")
DEPLOY_REF_RE = re.compile(r"^deploy:([^@\s]+)@([^@\s]+)$")
TICKET_REF_RE = re.compile(r"^[A-Z][A-Z0-9]+-\d+$")


def known_apps(snap=None):
    """App names a deploy wait may name: registry repos (short names), each entry's `apps`, and every app a
    `foundry unit deployed` already recorded. Empty when nothing is registered (then no name is refused)."""
    try:
        import launcher
        rs = launcher.load_repos()
    except Exception:
        rs = {}
    out = set()
    for k, v in rs.items():
        out.add(k.rsplit("/", 1)[-1])
        out.update((v or {}).get("apps") or [] if isinstance(v, dict) else [])
    for k in ((snap or {}).get("refs") or {}):
        m = DEPLOY_REF_RE.match(k)
        if m:
            out.add(m.group(1))
    return out


def wait_problem(kind, ref, until, apps=None):
    """Why no watcher would ever resolve this wait, or None."""
    if kind == "battery":  # the pressure cycle clears it when the stop ends
        import battery
        return None if battery.holds(cl.load()) else battery.wait_problem()
    if kind == "approval":
        return None if re.fullmatch(r"ap-[\w-]+", ref or "") else f"--kind approval needs --ref ap-<id> (got {ref!r})"
    if kind in PR_WAITS:
        if not ref or not PR_REF_RE.match(ref):
            return f"--kind {kind} needs --ref owner/repo#<number> (got {ref!r}): the watcher polls that PR"
        return None
    if until:
        return None  # the watcher records an event when it is due
    if kind == "deploy-window":
        m = DEPLOY_REF_RE.match(ref or "")
        if not m:
            return ("--kind deploy-window needs --until <ISO time>, or --ref deploy:<app>@<env> that "
                    f"`foundry unit deployed` resolves (got {ref!r})")
        apps = known_apps() if apps is None else apps
        if apps and m.group(1) not in apps:
            return (f"unknown app {m.group(1)!r} in {ref}: no `foundry unit deployed --app` would match it; use one of "
                    f"{', '.join(sorted(apps))}, or --until <ISO time>")
        return None
    if kind == "jira" and TICKET_REF_RE.match(ref or "") and os.environ.get("FOUNDRY_JIRA_STATUS_CMD"):
        return None
    return f"--kind {kind} without --until is never looked at again: add --until <ISO time> for when to check"


def _t(key):
    import i18n
    return i18n.t("board." + key)


def unwatched(snap, u, apps=None):
    """Why a waiting_* unit has nothing that will move it, or None: a waiting_others unit with no wait (or only
    waits no watcher resolves), a waiting_owner unit with no open question, card, permission request or owner to-do."""
    if u.get("held") or u.get("blocked_by"):
        return None
    if u["status"] == "waiting_others":
        if not u["waits"]:
            return _t("unwatched_no_target")
        apps = known_apps(snap) if apps is None else apps
        if all(wait_problem(w["kind"], w.get("ref"), w.get("until"), apps) for w in u["waits"]):
            return _t("unwatched_unwatched")
        return None
    if u["status"] == "waiting_owner":
        uid = u["id"]
        open_q = any(d.get("unit") == uid and d.get("answer") is None for d in (snap.get("decisions") or {}).values())
        open_q = open_q or any(c.get("unit") == uid and c.get("answer") is None
                               for k in ("cards", "triage_cards") for c in (snap.get(k) or {}).values())
        open_q = open_q or any(a.get("unit") == uid and a.get("answer") is None and not a.get("gave_up")
                               for a in (snap.get("approvals") or {}).values())
        open_q = open_q or any(t.get("unit") == uid and not t.get("closed") for t in (snap.get("owner_todos") or {}).values())
        return None if open_q else _t("unwatched_no_question")
    return None


# One github cycle reads every PR it needs in a few GraphQL queries instead of one `gh pr view` process per PR:
# endpoint security agents inspect each process start, and each `gh pr view` also spends a rate-limit point.
# PR_CACHE holds that cycle's answers (cycle_github clears it); RATE holds a pause after GitHub said to slow down.
PR_CACHE = {}
PARTIAL = {}  # views of PRs with too many checks for the batch: everything but the checks (gh_pr reads those)
PR_CACHE_TTL = 90
BATCH_SIZE = 25
# GraphQL points left below which the stream stops reading until the reset (leads share the token). Above it and
# under pollplan.BUDGET_FLOOR only the fast tier (waits, release units, live leads) is read.
RATE_FLOOR = 50
RATE = {"until": None}
ZERO_TIME = "0001-01-01T00:00:00Z"  # what gh prints for a check run not started or not finished
PR_FIELDS = """state reviewDecision headRefOid headRefName title createdAt mergedAt isDraft mergeStateStatus author { login }
reviewRequests(first: 100) { nodes { requestedReviewer { __typename
  ... on User { login } ... on Bot { login } ... on Mannequin { login } ... on Team { name slug: combinedSlug } } } }
latestReviews(first: 100) { nodes { author { __typename login } state submittedAt } }
timelineItems(last: 50, itemTypes: [READY_FOR_REVIEW_EVENT, REVIEW_REQUESTED_EVENT]) { nodes { __typename
  ... on ReadyForReviewEvent { createdAt }
  ... on ReviewRequestedEvent { createdAt requestedReviewer { __typename ... on User { login } } } } }
commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) {
  pageInfo { hasNextPage }
  nodes { __typename
    ... on CheckRun { name status conclusion startedAt completedAt detailsUrl
                      checkSuite { workflowRun { workflow { name } } } }
    ... on StatusContext { context state targetUrl createdAt } } } } } } }"""
# Review threads for prefs review.auto_address_own_prs / auto_rereview: only each thread's last comment (one nested
# connection, a small window), enough to tell a new reply, who started the thread (replyTo is the first comment) and
# whom the last comment answers (the one before it: a bot's ack of the owner's reply does not wake).
THREAD_FIELDS = """reviewThreads(last: 30) { nodes { id isResolved comments(last: 2) { nodes {
  databaseId author { __typename login } replyTo { author { login } } } } } }"""


def rate_paused(now=None):
    until = RATE["until"]
    now = now or dt.datetime.now(dt.timezone.utc)
    if until and now < until:
        return until
    RATE["until"] = None
    return None


def _pause(until=None):
    RATE["until"] = until or dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=10)


def _rollup(pr):
    """The gh `--json statusCheckRollup` list from the GraphQL commit rollup; None when it has more than one page."""
    nodes = (pr.get("commits") or {}).get("nodes") or []
    ctx = (((nodes[0].get("commit") or {}).get("statusCheckRollup") or {}).get("contexts") or {}) if nodes else {}
    if (ctx.get("pageInfo") or {}).get("hasNextPage"):
        return None
    out = []
    for c in ctx.get("nodes") or []:
        if c.get("__typename") == "StatusContext":
            out.append({"__typename": "StatusContext", "context": c.get("context"), "state": c.get("state"),
                        "targetUrl": c.get("targetUrl"), "startedAt": c.get("createdAt")})
        else:
            wf = (((c.get("checkSuite") or {}).get("workflowRun") or {}).get("workflow") or {}).get("name") or ""
            out.append({"__typename": "CheckRun", "name": c.get("name"), "status": c.get("status"),
                        "conclusion": c.get("conclusion") or "", "startedAt": c.get("startedAt") or ZERO_TIME,
                        "completedAt": c.get("completedAt") or ZERO_TIME, "detailsUrl": c.get("detailsUrl"),
                        "workflowName": wf})
    return out


def _threads(pr):
    """[{id, resolved, last, by, by_type, prev, starter}] from a GraphQL reviewThreads window (prev: the author of the
    comment before the last, "" when the last is the first); None when it was not asked."""
    if "reviewThreads" not in pr:
        return None
    out = []
    for t in (pr.get("reviewThreads") or {}).get("nodes") or []:
        nodes = (((t or {}).get("comments") or {}).get("nodes")) or [None]
        last = nodes[-1]
        if not last:
            continue
        by = (last.get("author") or {}).get("login") or ""
        prev = (((nodes[-2] or {}).get("author") or {}).get("login") or "") if len(nodes) > 1 else ""
        starter = ((last.get("replyTo") or {}).get("author") or {}).get("login") if last.get("replyTo") else by
        out.append({"id": t.get("id"), "resolved": bool(t.get("isResolved")), "last": last.get("databaseId"),
                    "by": by, "by_type": (last.get("author") or {}).get("__typename"), "prev": prev,
                    "starter": starter or ""})
    return out


def _clock(pr):
    """{ready, asked}: when the PR last came out of draft, and when each person (no team, no bot) was last asked for a
    review. None when the timeline was not read."""
    if "timelineItems" not in pr:
        return None
    ready, asked = None, {}
    for e in (pr.get("timelineItems") or {}).get("nodes") or []:  # oldest first
        who = (e or {}).get("requestedReviewer") or {}
        if (e or {}).get("__typename") == "ReadyForReviewEvent":
            ready = e.get("createdAt")
        elif who.get("__typename") == "User" and who.get("login"):
            asked[who["login"]] = e.get("createdAt")
    return {"ready": ready, "asked": asked}


def _view(pr, viewer=None, partial=False):
    """A GraphQL pullRequest in the shape `gh pr view --json` prints, or None to read it the slow way. `viewer` (the
    token's login), `reviewThreads` and `clock` are extra: the slow way has none of them.
    partial: a view without the checks instead of None."""
    rollup = _rollup(pr)
    if rollup is None and not partial:
        return None
    reqs = [n["requestedReviewer"] for n in (pr.get("reviewRequests") or {}).get("nodes") or []
            if n.get("requestedReviewer")]
    return {"state": pr.get("state"), "reviewDecision": pr.get("reviewDecision") or "",
            "headRefOid": pr.get("headRefOid"), "headRefName": pr.get("headRefName"), "title": pr.get("title"),
            "createdAt": pr.get("createdAt"), "mergedAt": pr.get("mergedAt"), "isDraft": pr.get("isDraft"),
            "mergeStateStatus": pr.get("mergeStateStatus"), "reviewRequests": reqs,
            "latestReviews": [{**r, "author": r.get("author") or {"login": ""}}  # a deleted account reviews as null
                              for r in (pr.get("latestReviews") or {}).get("nodes") or []],
            "statusCheckRollup": rollup, "author": pr.get("author") or {"login": ""}, "viewer": viewer,
            "reviewThreads": _threads(pr), "clock": _clock(pr)}


def threads_wanted():
    """Whether the batch asks for review threads: either review-feedback pref on (both default true)."""
    try:
        import prefs
        rv = prefs.load().get("review") or {}
    except Exception:
        return True
    return rv.get("auto_address_own_prs", True) is not False or rv.get("auto_rereview", True) is not False


def gh_prs(refs, threads=None):
    """Fill PR_CACHE for refs with GraphQL queries of BATCH_SIZE PRs. A ref it could not read stays out of the cache
    (gh_pr reads it alone). A rate-limit answer, or fewer than RATE_FLOOR points left, pauses reading until GitHub's
    reset time; while paused nothing is asked. threads: ask for review threads too (None: threads_wanted())."""
    refs = [r for r in dict.fromkeys(refs) if r not in PR_CACHE and PR_REF_RE.match(r)]
    if not refs:
        return
    for ref in refs:
        PARTIAL.pop(ref, None)
    fields = PR_FIELDS + (" " + THREAD_FIELDS if (threads_wanted() if threads is None else threads) else "")
    gh = shlex.split(os.environ.get("FOUNDRY_GH", "gh"))
    for i in range(0, len(refs), BATCH_SIZE):
        if rate_paused():
            return
        chunk = refs[i:i + BATCH_SIZE]
        parts = []
        for k, ref in enumerate(chunk):
            repo, num = ref.split("#", 1)
            owner, name = repo.split("/", 1)
            parts.append(f"p{k}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
                         f"{{ pullRequest(number: {int(num)}) {{ {fields} }} }}")
        query = "query { rateLimit { remaining resetAt } viewer { login } " + " ".join(parts) + " }"
        try:
            r = subprocess.run([*gh, "api", "graphql", "-f", f"query={query}"], capture_output=True, text=True,
                               timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            return
        if "rate limit" in (r.stderr or "").lower():
            _pause()
            return
        try:
            body = json.loads(r.stdout or "null") or {}
        except ValueError:
            return
        if not isinstance(body, dict):
            return
        if any((e or {}).get("type") == "RATE_LIMITED" for e in body.get("errors") or []):
            _pause()
            return
        data = body.get("data") or {}
        now = time.monotonic()
        viewer = (data.get("viewer") or {}).get("login") or None
        for k, ref in enumerate(chunk):
            pr = ((data.get(f"p{k}") or {}).get("pullRequest")) or None
            view = _view(pr, viewer) if pr else None
            if view:
                PR_CACHE[ref] = (now, view)
                PR_STATE[ref] = view.get("state")
            elif pr:
                PARTIAL[ref] = _view(pr, viewer, partial=True)
        rl = data.get("rateLimit") or {}
        if isinstance(rl.get("remaining"), int) and rl["remaining"] < RATE_FLOOR:
            _pause(cl.parse_ts(rl.get("resetAt")))
            return


def batch_view(ref):
    """What the last gh_prs read of a PR, its checks possibly missing, or None."""
    return PR_CACHE[ref][1] if ref in PR_CACHE else PARTIAL.get(ref)


def gh_pr(ref):
    hit = PR_CACHE.get(ref)
    if hit and time.monotonic() - hit[0] < PR_CACHE_TTL:
        return hit[1]
    until = rate_paused()
    if until:
        raise RuntimeError(f"GitHub rate limit: reading paused until {cl.iso(until)}")
    repo, num = ref.split("#", 1)
    gh = shlex.split(os.environ.get("FOUNDRY_GH", "gh"))
    r = subprocess.run([*gh, "pr", "view", num, "-R", repo, "--json",
                        "state,reviewDecision,headRefOid,headRefName,statusCheckRollup,latestReviews,title,createdAt,mergedAt,"
                        "isDraft,reviewRequests,mergeStateStatus,author"],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        if "rate limit" in r.stderr.lower():
            _pause()
        raise RuntimeError(r.stderr.strip()[:300])
    out = json.loads(r.stdout)
    if (PARTIAL.get(ref) or {}).get("clock") is not None:
        out["clock"] = PARTIAL[ref]["clock"]
    PR_STATE[ref] = out.get("state")
    PR_CACHE[ref] = (time.monotonic(), out)  # poll_waits reads the same PR in this cycle: one process, not two
    return out


RED = ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STARTUP_FAILURE")


def latest_checks(rollup):
    """One entry per check (workflow + name, or status context): its newest run by start then completion time.
    A run cancelled because a later run of the same check replaced it (a re-push, a label event) is not that
    check's result; the newest one is."""
    newest = {}
    for c in rollup or []:
        key = (c.get("__typename"), c.get("workflowName"), c.get("name") or c.get("context"))
        when = (c.get("startedAt") or "", c.get("completedAt") or "")
        if key not in newest or when >= newest[key][0]:
            newest[key] = (when, c)
    return [c for _, c in newest.values()]


# Finished buckets: a ci wait fires on these. `needs_approval` is the name review_gate had before 0.1.153.
CI_DONE = ("success", "failure", "review_gate", "workflow_approval", "needs_approval")


def ci_bucket(rollup, human=None):
    """none | pending | failure | review_gate | workflow_approval | success.

    review_gate: every red check is one of prefs review.human_approval_checks (validate-review); a reviewer's
    approval clears it, not a fix. workflow_approval: the other red checks are all ACTION_REQUIRED, i.e. GitHub
    holds the workflow runs until someone with write access approves them ("Approve and run workflows")."""
    if human is None:
        import review
        human = review.human_checks()
    states, red = [], []
    for c in latest_checks(rollup):
        s = (c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        if s == "CANCELLED":
            s = "PENDING"  # the newest run of this check was cancelled and nothing reran it yet: not a failure
        states.append(s)
        if s in RED:
            red.append((c.get("name") or c.get("context") or "", s))
    if not states:
        return "none"
    if any(s in ("", "PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED", "WAITING") for s in states):
        return "pending"
    if red:
        rest = [s for n, s in red if n not in human]
        if not rest:
            return "review_gate"
        return "workflow_approval" if all(s == "ACTION_REQUIRED" for s in rest) else "failure"
    return "success"


def deployed_since(fact, since):
    """A deploy fact clears a deploy-window wait only when it was recorded after the wait was added: an older deploy
    (before the unit's merge) would clear it at once, and a lead re-adding the wait would loop."""
    if not fact:
        return False
    t, s = cl.parse_ts(fact.get("ts") or ""), cl.parse_ts(since or "")
    return t is None or s is None or t >= s  # journal times are whole seconds


def observe(w, now, snap=None):
    """Return (fingerprint, summary_if_event_worthy) for one wait, or (None, None) when it can't be polled."""
    kind = w["kind"]
    if kind == "approval":  # answered on the board / `foundry approve`; approve.wake_records clears it at once
        a = ((snap or {}).get("approvals") or {}).get(w.get("ref") or "") or {}
        if a.get("answer"):
            return "answered", f"{w['ref']} answered {a['answer']} by {a.get('by') or '?'}"
        return "open", None
    if kind == "deploy-window" and not w.get("until") and DEPLOY_REF_RE.match(w.get("ref") or ""):
        app, _, env = w["ref"][len("deploy:"):].rpartition("@")
        if deployed_since(((snap or {}).get("refs") or {}).get(f"deploy:{app}@{cl.norm_env(env)}"), w.get("since")):
            return "deployed", f"{w['ref']} is recorded as deployed"
        return "not-deployed", None
    if kind in PR_WAITS:
        pr = gh_pr(w["ref"])
        if kind == "mergeable":
            st = str(pr.get("mergeStateStatus") or "")
            if st in UNSETTLED:
                return f"unsettled:{st}", None
            return "mergeable", f"{w['ref']} merge state is {st}: merge it with the head pinned"
        if kind == "pr-merge":
            return pr["state"], f"{w['ref']} is {pr['state']}"
        if kind == "ci":
            b = ci_bucket(pr.get("statusCheckRollup"))
            fp = f"{b}@{pr['headRefOid'][:7]}"
            return fp, (f"CI on {w['ref']} ({pr['headRefOid'][:7]}): {b}"
                        if b in CI_DONE else None)
        reviews = sorted(f"{r['author']['login']}:{r['state']}" for r in pr.get("latestReviews") or [])
        fp = f"{pr['state']}|{pr.get('reviewDecision')}|{','.join(reviews)}"
        return fp, f"{w['ref']} review changed: {pr.get('reviewDecision') or 'no decision'} ({', '.join(reviews) or 'no reviews'}), PR {pr['state']}"
    if kind in ("time", "deploy-window", "team", "jira") and w.get("until"):
        due = cl.parse_ts(w["until"])
        if due is None:  # stored before `wait add` validated it: say so once, never raise on every poll
            return "invalid-until", (f"{kind} wait {w.get('ref') or ''} has an unreadable until {w['until']!r}: "
                                     "re-add it with an ISO time (foundry wait add ... --until 2026-11-19T09:00)")
        if due.tzinfo is None:
            due = due.replace(tzinfo=cl.zone())
        if now >= due:
            return "due", f"{kind} wait {w.get('ref') or ''} reached {w['until']}: {w.get('note') or ''}".strip()
        return "not-due", None
    if kind == "jira":
        cmd = os.environ.get("FOUNDRY_JIRA_STATUS_CMD")  # optional: a command printing the issue's status
        if not cmd:
            return None, None
        r = subprocess.run([cmd, w["ref"]], capture_output=True, text=True, timeout=60)
        st = r.stdout.strip()
        return st, f"{w['ref']} is now {st}"
    return None, None


def _moot_asks(snap, uid, ref, state):
    """`decision.answer` records withdrawing the unit's open "who reviews <ref>" asks once that PR is done."""
    num = "#" + ref.split("#", 1)[-1]
    out = []
    for d in (snap.get("decisions") or {}).values():
        q = d.get("question") or ""
        if d.get("answer") is None and d.get("unit") == uid and d["key"].endswith(":reviewer") and \
                (ref in q or f"{num} " in q + " " or f"{num})" in q):
            why = f"{ref} {state.lower()}"
            out.append(("decision.answer", {"key": d["key"], "answer": f"withdrawn: {why}", "unit": uid,
                                            "by": "foundry", "withdrawn": why}))
    return out


def poll_waits(snap, now, errors=None):
    """(records, new events) for every open wait whose observation changed.

    A merged or closed PR also clears the unit's review / merge / CI waits on it (the change event is still
    recorded) and withdraws the unit's open reviewer ask about it."""
    records = []
    errors = [] if errors is None else errors
    done = set()
    for u in snap["units"].values():
        if u.get("status") in graph.CLOSED:  # a finished unit's leftover waits move nothing: never polled
            continue
        for w in u["waits"]:
            try:
                fp, summary = observe(w, now, snap)
            except Exception as ex:  # one bad PR must not stop the rest
                errors.append(f"{u['id']}/{w['wid']}: {ex}")
                continue
            finished = w["kind"] in PR_WAITS and PR_STATE.get(w.get("ref")) in DONE_PR
            if fp in ("deployed", "answered", "mergeable"):
                records.append(("wait.clear", {"id": u["id"], "wid": w["wid"]}))
                finished = True
            elif finished:
                records.append(("wait.clear", {"id": u["id"], "wid": w["wid"]}))
                if (u["id"], w["ref"]) not in done:
                    done.add((u["id"], w["ref"]))
                    records += _moot_asks(snap, u["id"], w["ref"], PR_STATE[w["ref"]])
            if fp is None or fp == w.get("fingerprint"):
                continue
            records.append(("wait.seen", {"id": u["id"], "wid": w["wid"], "fingerprint": fp}))
            first_look = w.get("fingerprint") is None and w["kind"] in ("pr-review", "pr-merge")
            if summary and not first_look:
                eid = cl.new_id("ev", u["id"], w["wid"], fp)
                records.append(("event", {"eid": eid, "unit": u["id"], "wid": w["wid"], "kind": w["kind"],
                                          "ref": w.get("ref"), "summary": summary}))
            parent = u.get("parent")
            if parent and parent in snap["units"] and (fp == "deployed" or (finished and PR_STATE.get(w.get("ref")) == "MERGED")):
                records.append(("event", {"eid": cl.new_id("ev", parent, "child", u["id"], w["wid"], fp),
                                          "unit": parent, "wid": None, "kind": "child", "ref": u["id"],
                                          "summary": f"child unit {u['id']}: {summary or w.get('ref')}"}))
            if finished:  # the clear goes after this wait's event
                records.remove(("wait.clear", {"id": u["id"], "wid": w["wid"]}))
                records.append(("wait.clear", {"id": u["id"], "wid": w["wid"]}))
    return records, [r for op, r in records if op == "event"]


def poll(notify=False):
    snap = cl.load()
    errors = []
    records, new = poll_waits(snap, cl.now(), errors)
    if records:
        cl.append_many(records)
    changed = bool(records)
    try:  # the domain watchers (sessions, worktrees, docker, PC pressure): cheap, no model
        import sweep
        res = sweep.cycle(notify)
        if res["event"]:
            new.append(res["event"])
        changed = changed or bool(res["event"] or res["cleanup"]) or res["level"] != snap["pressure"]["level"]
    except Exception as ex:  # a broken sweep must not stop the wait polling
        errors.append(f"sweep: {ex}")
    if changed:
        import board
        board.write_all(cl.load())
    with open(cl.path("watch.log"), "a") as f:
        f.write(json.dumps({"ts": cl.iso(), "events": len(new), "errors": errors}, ensure_ascii=False) + "\n")
    if notify and new:
        msg = f"foundry: {len(new)} event(s) for " + ", ".join(sorted({e['unit'] for e in new}))
        cl.desktop_notify("foundry", msg)
    return new, errors


def main():
    if sys.argv[1:2] == ["stream"]:
        import foundry
        return foundry.main(["watch", *sys.argv[1:]])
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["poll"])
    p.add_argument("--notify", action="store_true")
    a = p.parse_args()
    new, errors = poll(a.notify)
    print(json.dumps({"events": new, "errors": errors}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
