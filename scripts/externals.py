"""External work items: work that runs outside foundry (a Devin session, Claude in a Slack thread, any other agent
the owner starts from a thread) shown in its project's block on the board. Foundry only reads it: no message, no
comment, no wait, no event, no outbox row. Items come from the dispatcher (Slack threads, read with the Slack MCP)
and from `foundry external scan` (GitHub PRs the agents opened); the owner or the foreman files them into a
project."""

import datetime as dt
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import graph  # noqa: E402
import i18n  # noqa: E402

WRITERS = ("owner", "foreman", "dispatcher")
FILERS = ("owner", "foreman")  # filing into a project is the foreman's, as for units
OTHER_AGENT = "other"
WAITING = ("owner", "reviewer", "agent", "none")
SCAN_BY = "watch-scan"
SEEN_MAX = 2000
STATE = {"externals": {}, "externals_scan": {"seeded": None, "seen": [], "last": None}}


def _t(text):
    """An aware datetime from an ISO text (Z allowed), or None."""
    return cl.parse_ts(str(text or "").replace("Z", "+00:00")) if text else None


def _later(a, b):
    """The later of two timestamps, as written; None counts as the earliest."""
    ta, tb = _t(a), _t(b)
    if ta is None or tb is None:
        return a if tb is None else b
    return a if ta >= tb else b


# ---------- reducers (records carry `xid`) ----------

def _item(s, xid):
    return (s.setdefault("externals", {})).get(xid)


def _merge(old, new, key=lambda x: x):
    seen = {key(x) for x in old}
    return old + [x for x in dict.fromkeys(new or []) if key(x) not in seen]


def _op_add(s, r, ts):
    s.setdefault("externals", {})[r["xid"]] = {
        "id": r["xid"], "agent": r["agent"], "title": r["title"], "project": r.get("project"),
        "threads": list(r.get("threads") or []), "thread_url": r.get("thread_url"), "prs": list(r.get("prs") or []),
        "session": r.get("session"), "waiting_on": None, "summary": None, "last_activity": r.get("at"),
        "pr_state": {}, "created": ts, "updated": ts, "by": r.get("by"), "closed": None, "dismissed": False}


def _op_link(s, r, ts):
    x = _item(s, r["xid"])
    if not x:
        return
    x["threads"] = _merge(x["threads"], r.get("threads"))
    x["prs"] = _merge(x["prs"], r.get("prs"), key=str.lower)
    x["thread_url"] = x.get("thread_url") or r.get("thread_url")
    x["updated"] = ts


def _op_set(s, r, ts):
    x = _item(s, r["xid"])
    if not x:
        return
    for k in ("title", "session"):
        if r.get(k):
            x[k] = r[k]
    if "project" in r:
        x["project"] = r["project"]
    if r.get("closed") is not None:
        x["closed"] = ts if r["closed"] else None
    if r.get("dismissed") is not None:
        x["dismissed"] = bool(r["dismissed"])
    x["updated"] = ts


def _op_activity(s, r, ts):
    """last_activity only moves forward; an older touch changes neither the waiting-on nor the summary. Newer
    activity reopens a closed item, a dismissed one never."""
    x = _item(s, r["xid"])
    if not x:
        return
    old = x.get("last_activity")
    at = r.get("at")
    newest = _later(old, at)
    if at and newest == at:
        if r.get("waiting_on"):
            x["waiting_on"] = r["waiting_on"]
        if r.get("summary"):
            x["summary"] = r["summary"]
    x["last_activity"] = newest
    closed, t = _t(x.get("closed")), _t(at)
    if closed and t and t > closed and not x.get("dismissed"):
        x["closed"] = None
    x["updated"] = ts


def _op_pr(s, r, ts):
    x = _item(s, r["xid"])
    if x:
        x.setdefault("pr_state", {})[r["ref"]] = {k: r.get(k) for k in ("state", "review", "updated")}
        x["updated"] = ts


def _op_scan(s, r, ts):
    sc = s.setdefault("externals_scan", {"seeded": None, "seen": [], "last": None})
    sc["seen"] = (sc["seen"] + [x for x in r.get("seen") or [] if x not in sc["seen"]])[-SEEN_MAX:]
    sc["seeded"] = sc["seeded"] or ts
    sc["last"] = ts


OPS = {"external.add": _op_add, "external.link": _op_link, "external.set": _op_set,
       "external.activity": _op_activity, "external.pr": _op_pr, "external.scan": _op_scan}


# ---------- sources ----------

def thread_key(url, thread_ts=None):
    """`slack:<channel>/<parent ts digits>` from a message permalink; a reply's permalink with the parent's ts keys on
    the parent. None when the url is no Slack permalink."""
    import intake
    m = intake.SLACK_ARCHIVE_RE.match(str(url or "").split("?", 1)[0].split("#", 1)[0])
    if not m:
        return None
    return f"slack:{m.group(1)}/{(thread_ts or m.group(2)[1:]).replace('.', '')}"


def norm_ref(text):
    refs = cl.norm_pr(str(text or ""))
    return refs[0] if refs else None


def find(snap, threads=(), prs=()):
    """The item (dismissed ones too: they keep matching, so nothing is resurrected) one of whose sources is given."""
    want_pr = {p.lower() for p in prs}
    for x in (snap.get("externals") or {}).values():
        if set(threads) & set(x.get("threads") or []) or want_pr & {p.lower() for p in x.get("prs") or []}:
            return x
    return None


def _xid(agent, source):
    return f"x-{agent}-{hashlib.sha1(source.lower().encode()).hexdigest()[:6]}"


def _known_agents(p):
    return list(((p.get("external") or {}).get("agents") or {})) + [OTHER_AGENT]


def _summary_error(text):
    import report
    s = " ".join((text or "").split())
    if not s or len(s) > 120:
        return None, "refused: --summary is one line of at most 120 characters, in your own words"
    if report.PRONOUN_RE.search(s):
        return None, ("refused: --summary names no one by pronoun (he/she/彼/그녀...): write the work fact only, "
                      "with a name or no subject, and never a personal remark")
    return s, None


def _at(text):
    """An ISO time in the board's zone from an ISO text or a Slack ts (1765870000.123456), or None."""
    text = str(text or "").strip()
    if re.fullmatch(r"\d{9,10}(\.\d+)?", text):
        return cl.iso(dt.datetime.fromtimestamp(float(text), tz=cl.zone()))
    t = _t(text)
    return cl.iso(t.astimezone(cl.zone())) if t else None


# ---------- commands ----------

def _writer(by, action):
    by, err = graph.check_by(by, action)
    if err:
        return None, err
    if by not in WRITERS:
        return None, f"refused: external items are the owner's, the foreman's or the dispatcher's to change, not a {by}'s"
    return by, None


def _write(by, action, decide):
    by, err = _writer(by, action)
    if err:
        return graph.fail(err)
    out, _ = cl.transact(lambda snap: decide(snap, by))
    return graph.fail(out) if isinstance(out, str) else graph.emit(out) or 0


def _unknown(snap, xid):
    known = sorted(snap.get("externals") or {})
    return f"refused: unknown external item {xid}" + (f"; items: {', '.join(known)}" if known else "")


def _one_line(text):
    t = (text or "").strip()
    return t if t and "\n" not in t and "\r" not in t else None


def _sources(threads, thread_ts, refs):
    """(thread keys, thread urls, PR refs, refusal) from --thread/--thread-ts/--pr."""
    import report
    urls = [u.split("?", 1)[0] for u in threads]
    if thread_ts and len(thread_ts) != len(urls):
        return None, None, None, "refused: give one --thread-ts per --thread, in the same order, or none"
    keys = []
    for i, u in enumerate(urls):
        if thread_ts and not report.THREAD_TS_RE.match(thread_ts[i]):
            return None, None, None, "refused: --thread-ts is the parent message ts, like 1795061530.355009"
        k = thread_key(u, thread_ts[i] if thread_ts else None)
        if not k:
            return None, None, None, ("refused: --thread is a Slack message permalink "
                                      "(https://<ws>.slack.com/archives/C.../p...)")
        keys.append(k)
    prs = []
    for x in refs:
        ref = norm_ref(x)
        if not ref:
            return None, None, None, f"refused: --pr {x!r} is not a PR (owner/repo#n or a PR url)"
        prs.append(ref)
    return keys, urls, list(dict.fromkeys(prs)), None


def _held_elsewhere(snap, xid, keys, prs):
    rest = {"externals": {k: v for k, v in (snap.get("externals") or {}).items() if k != xid}}
    return find(rest, keys, prs)


def cmd_add(a):
    import prefs
    import projects
    p = prefs.load()

    def decide(snap, by):
        err = None
        if a.agent not in _known_agents(p):
            err = f"refused: unknown agent {a.agent}; known: {', '.join(_known_agents(p))}"
        title = _one_line(a.title)
        err = err or (None if title else "refused: --title needs one non-empty line")
        keys, urls, prs, bad = _sources(a.thread, a.thread_ts, a.pr) if not err else (None, None, None, None)
        err = err or bad or (None if keys or prs else "refused: give at least one --thread or --pr")
        if not err and a.project:
            err = (None if by in FILERS else "refused: filing an external item into a project is the owner's or "
                   "the foreman's, not a dispatcher's") or projects.unknown_project(snap, a.project)
        if err:
            return err, []
        owner = find(snap, keys, prs)
        if owner:
            # Sources another item already holds stay there; the rest link into the item that matched.
            new_keys = [k for k in keys if k not in owner["threads"] and not _held_elsewhere(snap, owner["id"], [k], [])]
            have = {q.lower() for q in owner["prs"]}
            new_prs = [q for q in prs if q.lower() not in have and not _held_elsewhere(snap, owner["id"], [], [q])]
            recs = [("external.link", {"xid": owner["id"], "threads": new_keys, "prs": new_prs, "by": by,
                                       "thread_url": urls[keys.index(new_keys[0])] if new_keys else None})] \
                if new_keys or new_prs else []
            return {"linked": owner["id"], "threads": new_keys, "prs": new_prs}, recs
        xid = _xid(a.agent, keys[0] if keys else prs[0])
        while xid in snap.get("externals", {}):
            xid += "x"
        rec = {"xid": xid, "agent": a.agent, "title": title, "project": a.project, "threads": keys,
               "thread_url": urls[0] if urls else None, "prs": prs, "session": (a.session or "").strip() or None,
               "by": by}
        return {"external": xid, "agent": a.agent, "title": title, "project": a.project, "by": by}, [
            ("external.add", rec)]
    return _write(a.by, "recording an external work item", decide)


def cmd_set(a):
    def decide(snap, by):
        x = (snap.get("externals") or {}).get(a.xid)
        if not x:
            return _unknown(snap, a.xid), []
        title = _one_line(a.title) if a.title is not None else None
        flags = {"closed": True if a.close else False if a.reopen else None, "dismissed": True if a.dismiss else None}
        err = None
        if a.title is not None and not title:
            err = "refused: --title needs one non-empty line"
        if not err and (a.project or a.no_project):
            import projects
            err = (None if by in FILERS else "refused: filing an external item into a project is the owner's or "
                   "the foreman's, not a dispatcher's") or (projects.unknown_project(snap, a.project)
                                                            if a.project else None)
        _, _, prs, bad = _sources([], [], a.pr)
        err = err or bad
        if not err and not any((title, a.project, a.no_project, a.session, prs, a.close, a.reopen, a.dismiss)):
            err = "refused: give --title, --project, --no-project, --session, --pr, --close, --reopen or --dismiss"
        if err:
            return err, []
        recs, rec = [], {"xid": a.xid, "by": by}
        if title and title != x["title"]:
            rec["title"] = title
        if a.project and a.project != x.get("project"):
            rec["project"] = a.project
        if a.no_project and x.get("project"):
            rec["project"] = None
        if a.session and a.session.strip() != x.get("session"):
            rec["session"] = a.session.strip()
        for k, v in flags.items():
            if v is not None and v != bool(x.get(k)):
                rec[k] = v
        changed = sorted(k for k in rec if k not in ("xid", "by"))
        if changed:
            recs.append(("external.set", rec))
        have = {q.lower() for q in x.get("prs") or []}
        if [q for q in prs if q.lower() not in have]:
            recs.append(("external.link", {"xid": a.xid, "prs": prs, "by": by}))
            changed.append("prs")
        return {"external": a.xid, "changed": changed, "by": by}, recs
    return _write(a.by, f"changing external item {a.xid}", decide)


def cmd_touch(a):
    at = _at(a.at)

    def decide(snap, by):
        x = (snap.get("externals") or {}).get(a.xid)
        if not x:
            return _unknown(snap, a.xid), []
        if not at:
            return "refused: --at is an ISO time or a Slack ts like 1765870000.123456", []
        summary = None
        if a.summary is not None:
            summary, err = _summary_error(a.summary)
            if err:
                return err, []
        rec = {"xid": a.xid, "at": at, "waiting_on": a.waiting_on, "summary": summary, "source": by}
        return {"external": a.xid, "at": at, "by": by}, [("external.activity", rec)]
    return _write(a.by, f"recording activity on external item {a.xid}", decide)


def _stale(x, now, days):
    last = _t(x.get("last_activity")) or _t(x.get("created"))
    return bool(not x.get("closed") and last and now - last > dt.timedelta(days=days))


def entries(snap, p=None, now=None, repo=None):
    """Board entries of the shown items, open first (latest activity first), closed after; dismissed never. With a
    repo, only the items that have a PR in it."""
    import prefs
    p = p or prefs.load()
    now = now or cl.now()
    days = float((p.get("external") or {}).get("stale_days", 3))
    tr = lambda k: i18n.t("board." + k)  # noqa: E731
    items = [x for x in (snap.get("externals") or {}).values() if not x.get("dismissed")]
    if repo and repo != "all":
        items = [x for x in items if any(q.rsplit("#", 1)[0].lower() == repo.lower() for q in x.get("prs") or [])]
    out = []
    for x in items:
        w = x.get("waiting_on")
        out.append({"id": x["id"], "agent": x["agent"], "title": x["title"], "thread_url": x.get("thread_url"),
                    "prs": list(x.get("prs") or []), "session": x.get("session"), "waiting_on": w,
                    "who_ko": tr("external_wait_" + w) if w in WAITING else None, "summary": x.get("summary"),
                    "last_activity": x.get("last_activity"), "stale": _stale(x, now, days),
                    "closed": bool(x.get("closed")), "_project": x.get("project"), "_updated": x.get("updated"),
                    "_at": _t(x.get("last_activity")) or _t(x.get("created")) or now})
    out.sort(key=lambda e: (e["closed"], -e["_at"].timestamp()))
    return out


def age_text(e, now=None):
    """`3d` / `5h` since the item's last activity ('-' when unknown)."""
    t = _t(e.get("last_activity"))
    h = int(((now or cl.now()) - t).total_seconds() // 3600) if t else -1
    return "-" if h < 0 else f"{h}h" if h < 48 else f"{h // 24}d"


def public(e):
    return {k: v for k, v in e.items() if not k.startswith("_")}


def line_text(e):
    """`[외부 · devin] <title> — <waiting> <age>[ 오래됨]`, the project view's text line."""
    tr = lambda k, **kw: i18n.t("board." + k, **kw)  # noqa: E731
    return (f"[{tr('external_marker', agent=e['agent'])}] {e['title']} — {e['who_ko'] or '-'} {age_text(e)}"
            + (f" {tr('external_stale')}" if e["stale"] else ""))


def cmd_list(a):
    snap = cl.load()
    out = [x for x in sorted((snap.get("externals") or {}).values(), key=lambda x: x["created"])
           if a.all or not (x.get("closed") or x.get("dismissed"))]
    return graph.emit(out) or 0


def cmd_show(a):
    snap = cl.load()
    x = (snap.get("externals") or {}).get(a.xid)
    if not x:
        return graph.fail(_unknown(snap, a.xid))
    return graph.emit(x) or 0


def _date_after(p, now):
    days = int((p.get("external") or {}).get("scan_days", 14))
    return (now.astimezone(cl.zone()).date() - dt.timedelta(days=days)).isoformat()


def cmd_slack_query(a):
    import prefs
    p = prefs.load()
    ext = p.get("external") or {}
    now = cl.now()
    after = _date_after(p, now)
    bots = [(n, str(b)) for n, c in (ext.get("agents") or {}).items() for b in (c or {}).get("slack_ids") or []]
    if not bots:
        return graph.emit({"tool": None, "queries": [], "threads": [], "after": after,
                           "note": "no agents configured: set prefs external.agents.<name>.slack_ids"}) or 0
    uid = cl.load_config().get("owner_slack_user_id")
    if not uid:
        return graph.fail("refused: config.json has no owner_slack_user_id: the search needs the owner's id")
    snap = cl.load()
    threads = []
    for x in sorted((snap.get("externals") or {}).values(), key=lambda x: x["created"]):
        if x.get("closed") or x.get("dismissed"):
            continue
        for k in x.get("threads") or []:
            ch, ts = k.removeprefix("slack:").split("/", 1)
            threads.append({"xid": x["id"], "channel": ch, "ts": f"{ts[:-6]}.{ts[-6:]}"})
    return graph.emit({
        "tool": "slack_search_public_and_private" if ext.get("slack_private") else "slack_search_public",
        "queries": [{"agent": n, "query": f"from:<@{uid}> <@{b}> after:{after}"} for n, b in bots],
        "threads": threads, "after": after,
        "how": "run each query with the Slack MCP (page through every result) and re-read each listed thread; for a "
               "thread where the owner asked the bot, `foundry external add --agent A --title T --thread <permalink> "
               "[--thread-ts <parent ts>] [--pr <PR urls seen in it>]` (work the agent was asked to do, not a "
               "one-off question), then `foundry external touch X --at <latest message ts> --waiting-on "
               "owner|reviewer|agent|none --summary \"<one line in your own words>\"`; finished work with no open PR: "
               "`foundry external set X --close`. Read only: never post, react or reply."}) or 0


# ---------- the GitHub scan (read only) ----------

def _held(snap):
    import intake
    out = set(intake.held_refs(snap))
    for x in (snap.get("externals") or {}).values():
        out |= {q.lower() for q in x.get("prs") or []}
    return out


def _author(login):
    return f"app/{login[:-5]}" if login.endswith("[bot]") else login


def _derive(states):
    """Who an item with these open PRs waits on: the agent when changes were requested, else the reviewer, else the
    owner (approved)."""
    rev = [str(s.get("review") or "").upper() for s in states if str(s.get("state") or "").upper() == "OPEN"]
    for want, who in (("CHANGES_REQUESTED", "agent"), ("REVIEW_REQUIRED", "reviewer"), ("APPROVED", "owner")):
        if want in rev:
            return who
    return None if rev else "none"


def _refresh(snap):
    """(records, refreshed xids, closed xids): each open item's PRs re-read; a changed PR is recorded with the activity
    it implies; an item whose PRs are all merged or closed, with no thread activity after them, is closed."""
    import factory
    recs, refreshed, closed = [], [], []
    for x in sorted((snap.get("externals") or {}).values(), key=lambda x: x["id"]):
        if x.get("closed") or x.get("dismissed") or not x.get("prs"):
            continue
        states, latest, ended, changed = [], None, None, False
        for ref in x["prs"]:
            repo, num = ref.rsplit("#", 1)
            v = factory.gh("pr", "view", num, "-R", repo, "--json", "state,reviewDecision,updatedAt,mergedAt")
            if not isinstance(v, dict):
                states.append({"state": "UNKNOWN"})
                continue
            new = {"state": v.get("state"), "review": v.get("reviewDecision") or None,
                   "updated": v.get("updatedAt")}
            states.append(new)
            at = _at(v.get("updatedAt"))
            latest = _later(latest, at)
            if str(v.get("state") or "").upper() != "OPEN":
                ended = _later(ended, _at(v.get("mergedAt")) or at)
            if (x.get("pr_state") or {}).get(ref) != new:
                changed = True
                recs.append(("external.pr", {"xid": x["id"], "ref": ref, **new, "by": SCAN_BY}))
        if changed:
            recs.append(("external.activity", {"xid": x["id"], "at": latest, "waiting_on": _derive(states),
                                               "summary": None, "source": SCAN_BY}))
            refreshed.append(x["id"])
        # A later thread touch reopens the item (external.activity), so a thread message after the merge never
        # keeps it open here.
        if states and all(str(s.get("state") or "").upper() in ("MERGED", "CLOSED") for s in states):
            recs.append(("external.set", {"xid": x["id"], "closed": True, "by": SCAN_BY}))
            closed.append(x["id"])
    return recs, refreshed, closed


def scan(p=None, now=None):
    """GitHub side of the external items: PRs the configured agents opened that no item, unit or intake item holds
    become items (the first run only records what is there); every open item's PRs are re-read for state, review and
    activity; an item whose PRs are all finished is closed. Writes only external.* records."""
    import factory
    import prefs
    import watch
    p = p or prefs.load()
    now = now or cl.now()
    until = watch.rate_paused()
    if until:
        return {"paused_until": cl.iso(until), "proposed": [], "refreshed": 0, "closed": []}
    logins = [(n, str(g)) for n, c in ((p.get("external") or {}).get("agents") or {}).items()
              for g in (c or {}).get("github_logins") or []]
    found, unread = [], []
    for agent, login in logins:
        rows = factory.gh("search", "prs", "--author", _author(login), "--involves", "@me", "--state", "open",
                          "--json", "repository,number,title,url,updatedAt", "--limit", "100")
        if not isinstance(rows, list):
            unread.append(agent)
            continue
        for row in rows:
            repo = (row.get("repository") or {}).get("nameWithOwner")
            if repo and row.get("number"):
                found.append((agent, f"{repo}#{row['number']}", row.get("title") or "", row.get("updatedAt")))
    out = {"proposed": [], "refreshed": 0, "closed": []}
    if not logins:
        out["note"] = "no agents configured: set prefs external.agents.<name>.github_logins"
    if unread:
        out["unread"] = sorted(set(unread))

    def decide(snap):
        sc = snap.get("externals_scan") or {}
        seen, held = {s.lower() for s in sc.get("seen") or []}, _held(snap)
        refs = [r for _, r, _, _ in found]
        if not logins or (not sc.get("seeded") and unread):
            return [], []
        if not sc.get("seeded"):
            return [], [("external.scan", {"seen": [r.lower() for r in refs], "proposed": []})]
        recs, proposed = [], []
        for agent, ref, title, updated in found:
            if ref.lower() in seen or ref.lower() in held or ref.lower() in {x.lower() for x in proposed}:
                continue
            proposed.append(ref)
            xid = _xid(agent, ref)
            recs.append(("external.add", {"xid": xid, "agent": agent, "title": _one_line(title) or ref, "project": None,
                                          "threads": [], "thread_url": None, "prs": [ref], "session": None,
                                          "at": _at(updated), "by": SCAN_BY}))
        return proposed, recs + [("external.scan", {"seen": [r.lower() for r in refs], "proposed": proposed})]

    before = cl.load()
    seeded = (before.get("externals_scan") or {}).get("seeded")
    proposed, _ = cl.transact(decide)
    if logins and not seeded and not unread:
        out["seeded"] = len({r.lower() for _, r, _, _ in found})
    out["proposed"] = proposed if isinstance(proposed, list) else []
    recs, refreshed, closed = _refresh(cl.load())
    if recs:
        cl.append_many(recs)
    out["refreshed"] = len([x for x in refreshed if x in (before.get("externals") or {})])
    out["closed"] = closed
    return out


def cmd_scan(a):
    by, err = _writer(a.by, "scanning external work")
    if err:
        return graph.fail(err)
    return graph.emit(scan()) or 0


# ---------- CLI ----------

def add_cli(sp):
    p = sp.add_parser("external", help="work that runs outside foundry (Devin, Claude in Slack...): read only, shown "
                                       "in its project's block on the board").add_subparsers(dest="sub", required=True)
    n = p.add_parser("add", help="record an external work item; a source an item already holds links into that item")
    n.add_argument("--agent", required=True); n.add_argument("--title", required=True)
    n.add_argument("--thread", action="append", default=[], metavar="URL", help="Slack permalink (repeatable)")
    n.add_argument("--thread-ts", action="append", default=[], metavar="TS", help="the parent ts of a reply's --thread")
    n.add_argument("--pr", action="append", default=[], metavar="REF")
    n.add_argument("--session", metavar="URL"); n.add_argument("--project", metavar="PID", help="owner or foreman")
    n.set_defaults(func=cmd_add)
    st = p.add_parser("set")
    st.add_argument("xid"); st.add_argument("--title"); st.add_argument("--session")
    st.add_argument("--pr", action="append", default=[], metavar="REF")
    g = st.add_mutually_exclusive_group()
    g.add_argument("--project", metavar="PID", help="file it into a project (owner or foreman)")
    g.add_argument("--no-project", action="store_true")
    g = st.add_mutually_exclusive_group()
    g.add_argument("--close", action="store_true"); g.add_argument("--reopen", action="store_true")
    g.add_argument("--dismiss", action="store_true", help="never shown again, still matches its sources")
    st.set_defaults(func=cmd_set)
    t = p.add_parser("touch", help="record the latest activity, who it waits on and a one-line summary")
    t.add_argument("xid"); t.add_argument("--at", required=True, help="ISO time or Slack ts")
    t.add_argument("--waiting-on", choices=WAITING); t.add_argument("--summary")
    t.set_defaults(func=cmd_touch)
    for x in (n, st, t):
        x.add_argument("--by", choices=graph.ROLES)
    sc = p.add_parser("scan", help="GitHub side, read only: new PRs of the configured agents, refresh, close")
    sc.add_argument("--by", choices=graph.ROLES); sc.set_defaults(func=cmd_scan)
    p.add_parser("slack-query", help="the Slack searches and open threads the dispatcher reads").set_defaults(
        func=cmd_slack_query)
    ls = p.add_parser("list"); ls.add_argument("--all", action="store_true"); ls.set_defaults(func=cmd_list)
    sh = p.add_parser("show"); sh.add_argument("xid"); sh.set_defaults(func=cmd_show)
