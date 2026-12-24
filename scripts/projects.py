"""Projects: groups of units above them. A unit belongs to at most one project (`u["project"]`); the board's
default view draws one block per project, its items under fixed headings, the rest in a 기타 block. Only the owner, or the
foreman (`--by foreman`), files units into projects; `foundry project suggest` proposes groups and never files."""

import os
import re
import shlex
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import graph  # noqa: E402
import i18n  # noqa: E402

WRITERS = ("owner", "foreman")
OTHER = "_other"
STATE = {"projects": {}}
UNIT_FIELDS = {"project": None, "origin": {"epic": None, "thread": None}}


# ---------- reducers (records carry `pid`, never `id`/`unit`: a pid may equal a unit id) ----------

def _op_new(s, r, ts):
    s.setdefault("projects", {})[r["pid"]] = {"id": r["pid"], "title": r["title"], "created": ts, "updated": ts,
                                             "by": r.get("by"), "closed": None}


def _op_set(s, r, ts):
    p = s.setdefault("projects", {}).get(r["pid"])
    if not p:
        return
    if r.get("title"):
        p["title"] = r["title"]
    if r.get("closed") is not None:
        p["closed"] = ts if r["closed"] else None
    p["updated"] = ts


def _op_add(s, r, ts):
    for uid in r.get("units") or []:
        u = s["units"].get(uid)
        if u:
            u["project"] = r["pid"]


def _op_remove(s, r, ts):
    for uid in r.get("units") or []:
        u = s["units"].get(uid)
        if u and u.get("project") == r["pid"]:
            u["project"] = None


def _op_origin(s, r, ts):
    u = s["units"].get(r["id"])
    if u:
        old = u.get("origin") or {}
        u["origin"] = {k: r[k] if r.get(k) is not None else old.get(k) for k in ("epic", "thread")}


OPS = {"project.new": _op_new, "project.set": _op_set, "project.add": _op_add, "project.remove": _op_remove,
       "unit.origin": _op_origin}


# ---------- checks shared with `unit new` / `unit import` ----------

def writer(by, action):
    """(role, None) when the caller may change projects, else (None, refusal)."""
    by, err = graph.check_by(by, action)
    if err:
        return None, err
    if by not in WRITERS:
        return None, f"refused: projects are the owner's or the foreman's to change, not a {by}'s"
    return by, None


def unknown_project(snap, pid):
    """None when pid is a project, else the refusal text with the known ids."""
    known = snap.get("projects") or {}
    if pid in known:
        return None
    return f"refused: unknown project {pid}" + (f"; projects: {', '.join(sorted(known))}" if known else
                                                "; create it with `foundry project new <pid> --title ...`")


def _one_line(title):
    t = (title or "").strip()
    return t if t and "\n" not in t and "\r" not in t else None


# ---------- the board block ----------

# The project view's headings, in the order drawn; an item sits under exactly one. `done` is a count, never rows.
HEADINGS = ("decide", "owner", "doing", "fixing", "review", "deploy", "wait", "done")
MARKS = {"decide": "◆", "owner": "●", "doing": "▶", "fixing": "↻", "review": "◇", "deploy": "↑", "wait": "·", "done": "✓"}
MOVING = HEADINGS[:6]  # a block with none of these has nothing for the owner and nothing moving: drawn folded
RELEASE_STATES = ("release-wait", "deployed-dev", "prod-waiting")  # merged, production does not have it yet
# What a title starts with that the row already says or a reader does not need: a ticket key, `feat(scope): `.
TITLE_PREFIX = re.compile(r"^\s*(?:[A-Z][A-Z0-9]+-\d+\s*[:：]?\s+|(?:feat|fix|chore|docs|refactor|perf|ci|test|build)"
                          r"(?:\([^)]*\))?!?:\s*)")


def _tr(k, **kw):
    return i18n.t("board." + k, **kw)


def _hours(ts, now):
    t = cl.parse_ts(ts)
    return round(max(0.0, (now - t).total_seconds() / 3600), 1) if t else None


def age_text(h):
    return "-" if h is None else f"{int(h * 60)}m" if h < 1 else f"{int(h)}h" if h < 48 else f"{int(h // 24)}d"


def plain_title(title, repo=None):
    """A unit's title without its ticket key, commit type or `<its repo>: ` prefix."""
    t = TITLE_PREFIX.sub("", str(title or ""))
    short = str(repo or "").rsplit("/", 1)[-1]
    return t[len(short) + 1:].strip() if short and t.lower().startswith(short.lower() + ":") else t


def _row(kind, rid, unit, title, state, who, who_ko, ts, now, refs=()):
    return {"kind": kind, "id": rid, "unit": unit, "title": title, "state": state, "who": who, "who_ko": who_ko,
            "age_h": _hours(ts, now), "refs": list(refs)}


def _refs(snap, uid, prs):
    """[{text, url}] a row links: its PRs, else the PR it waits on, else its ticket."""
    import views
    out = [{"text": p["short"], "url": p.get("url")} for p in prs]
    u = (snap.get("units") or {}).get(uid) or {}
    if not out:
        waits = [str(w.get("ref")) for w in u.get("waits") or [] if w["kind"] in ("pr-review", "pr-merge", "ci")]
        out = [{"text": views.short_ref(x), "url": f"https://github.com/{x.replace('#', '/pull/')}"}
               for x in dict.fromkeys(waits) if re.fullmatch(r"[\w.-]+/[\w.-]+#\d+", x)]
    if not out and uid:
        out = [{"text": k, "url": views.unit_url(snap, uid)} for k in ((u.get("keys") or {}).get("ticket") or [])[:1]]
    return out


def _fixing(u, prs):
    """Review feedback is being handled: a PR has changes requested, or a feedback note (`adr-`) came after the last
    review wait (the lead registers that wait again once it has answered)."""
    if any(p["state"] == "changes" for p in prs):
        return True
    asked = max([w.get("since") or "" for w in u.get("waits") or [] if w["kind"] == "pr-review"], default="")
    return any(str(i.get("iid") or "").startswith("adr-") and not i.get("superseded") and (i.get("ts") or "") > asked
               and (not i.get("delivered") or u["status"] == "in_progress") for i in u.get("inbox") or [])


def heading_of(u, group, prs):
    """The one heading of a unit by its own state; units waiting on the owner are placed by board.owner_items."""
    states = {p["state"] for p in prs}
    kinds = {w["kind"] for w in u.get("waits") or []}
    closed = u["status"] in graph.CLOSED
    if u["status"] == "cancelled":
        return "done"
    if not closed and _fixing(u, prs):
        return "fixing"
    if group == "in_progress":
        return "doing"
    if "review" in states or (not closed and "pr-review" in kinds and not states):
        return "review"
    import release
    if (states & set(RELEASE_STATES) or group == "release_wait"
            or not closed and ("deploy-window" in kinds or release.is_release_unit(u))):
        return "deploy"
    return "done" if group in ("released", "done") else "wait"


def _when(ts):
    t = cl.parse_ts(ts)
    return t.astimezone(cl.zone()).strftime("%m-%d %H:%M") if t else str(ts or "-")


def _review_state(prs, u):
    """(state, who, who_ko, since) of a unit whose PR waits on a reviewer; an ask not out yet says so."""
    import views
    mine = [p for p in prs if p["state"] == "review"]
    p = max(mine, key=lambda x: x.get("age_h") or 0, default=None)
    w = next((w for w in u.get("waits") or [] if w["kind"] == "pr-review"), {})
    since = (p or {}).get("since") or w.get("since")
    if p and p.get("ask") == "scheduled":
        return _tr("ps_ask_scheduled", at=_when(p.get("ask_at"))), "foundry", views.WHO_KO["foundry"], since
    auto = [x for q in mine for x in q.get("reviewer_auto") or []]
    # No ask and no reviewer picked: still asked when the lead waits on the review or GitHub requested someone.
    if p and (p.get("ask") == "pending" or p.get("ask") == "none" and not w and not auto):
        return _tr("ps_ask_" + p["ask"]), "foundry", views.WHO_KO["foundry"], since
    names = [x for q in mine for x in q["reviewer"].split(", ") if x.strip("-✓") == x and x]
    names = ", ".join(dict.fromkeys(names or auto))
    return _tr("ps_asked"), "reviewer", names or views.WHO_KO["reviewer"], since


def _deploy_state(prs, u, m):
    """(state, who, who_ko, since): how far the release got. Production waits on the owner only through an open card."""
    import views
    foundry = ("foundry", views.WHO_KO["foundry"])
    by = {s: [p for p in prs if p["state"] == s] for s in RELEASE_STATES}
    rel = next((x for x in m.get("releases") or [] if x["unit"] == u["id"]), None)
    if by["prod-waiting"]:
        return _tr("ps_prod_waiting"), "owner", views.WHO_KO["owner"], by["prod-waiting"][0].get("merged_at")
    if rel:
        return rel["stage_ko"], rel["waits_on"], views.WHO_KO[rel["waits_on"]], u.get("updated")
    if by["deployed-dev"]:
        return _tr("ps_on_dev"), *foundry, by["deployed-dev"][0].get("merged_at")
    if by["release-wait"]:
        p = by["release-wait"][0]
        carry = next((x for x in m.get("releases") or [] if p["ref"] in x["prs"]), None)
        return (_tr("ps_releasing", stage=carry["stage_ko"]) if carry else _tr("ps_merged")), *foundry, p.get("merged_at")
    w = next((w for w in u.get("waits") or [] if w["kind"] == "deploy-window"), None)
    if w:
        what = str(w.get("ref") or "").removeprefix("deploy:").replace("@", " ") or _when(w.get("until"))
        return _tr("ps_deploy_for", what=what), *foundry, w.get("since")
    return _tr("ps_merged"), *foundry, u.get("closed") or u.get("updated")


def _wait_state(prs, u, r, units, cards):
    """(state, who, who_ko, since): what a unit under 그 외 대기 waits for."""
    import views
    foundry = ("foundry", views.WHO_KO["foundry"])
    note = lambda x: views.gist(x, 70).lstrip("# ")  # noqa: E731
    if u.get("held"):  # the launcher's cap, PC pressure or a blocker: foundry lifts it, not the owner
        return _tr("ps_held", why=note(u["held"].get("reason"))), *foundry, u["held"].get("ts")
    waits = sorted(u.get("waits") or [], key=lambda w: (w["kind"] == "time", w.get("until") or ""))
    states = {p["state"] for p in prs}
    if states & {"approved", "merge-wait"}:
        return _tr("ps_merge"), *foundry, u.get("updated")
    if u.get("blocked_by"):
        b = str(u["blocked_by"][0])
        card = next((c for c in cards if b == f"decision:{c.get('id') or c.get('key')}"), None)
        what = (units.get(b.removeprefix("unit:")) or {}).get("title") or (views.gist(card["question"], 70) if card else b)
        return _tr("ps_blocked", what=what), *foundry, u.get("updated")
    if waits and (waits[0]["kind"] != "time" or "draft" not in states):
        w = waits[0]
        other = units.get(str(w.get("ref") or "").removeprefix("unit:"))
        what = _when(w.get("until")) if w["kind"] == "time" else (other or {}).get("title") or note(w.get("note")) \
            or str(w.get("ref") or "").rsplit("/", 1)[-1]
        who = ("others", views.WHO_KO["others"]) if w["kind"] in ("jira", "team") and not other else foundry
        return _tr("ps_wait_for", kind=views.WAIT_KO.get(w["kind"], w["kind"]), what=what), *who, w.get("since")
    if "draft" in states:
        return _tr("ps_draft"), *foundry, u.get("updated")
    if u["status"] in graph.CLOSED:  # finished, with a PR still open
        return _tr("ps_pr_open", pr=((r or {}).get("state") or {}).get("detail") or "PR"), *foundry, u.get("closed")
    if u["status"] == "queue":
        return _tr("ps_queue"), *foundry, u.get("created")
    last = (u.get("notes") or [{}])[-1].get("text")
    return " · ".join(x for x in (views.STATUS_KO.get(u["status"], u["status"]), note(last)) if x), *foundry, u.get("updated")


def _unit_item(snap, m, u, r, group, prs, now):
    """(heading, row) of a unit by its own state."""
    import views
    h = heading_of(u, group, prs)
    if h == "doing":
        note = views.gist((u.get("notes") or [{}])[-1].get("text"), 70).lstrip("# ")
        st = (note or _tr("ps_working"), "foundry", views.WHO_KO["foundry"], u.get("updated"))
    elif h == "fixing":
        st = (_tr("ps_fixing"), "foundry", views.WHO_KO["foundry"], u.get("updated"))
    elif h == "review":
        st = _review_state(prs, u)
    elif h == "deploy":
        st = _deploy_state(prs, u, m)
    elif h == "wait":
        st = _wait_state(prs, u, r, snap["units"], (m.get("cards") or []) + (m.get("asks") or []))
    else:
        return h, None
    keep = {"fixing": ("changes", "review"), "review": ("review",), "deploy": RELEASE_STATES}.get(h)
    shown = [p for p in prs if not keep or p["state"] in keep]
    title = plain_title((r or {}).get("title") or u.get("title"), u.get("repo")) or u["id"]
    row = _row("unit", u["id"], u["id"], title, *st, now, _refs(snap, u["id"], shown))
    if (r or {}).get("goal"):
        row["goal"] = r["goal"]["line"]
    return h, row


def items(snap, m):
    """[(heading, row or None, project id or None)]: everything open the board knows, each once. Decisions first, then
    what board.owner_items lists (so 나를 기다리는 것 holds all of summary.owner_wait) and the tier-3 approvals; every
    other unit goes by its own state. A finished unit gives a row only while production still waits for its PR."""
    import board
    import externals as ext
    import views
    now, units = cl.now(), snap["units"]
    rows = {r["id"]: r for sec in m["sections"] for r in sec["rows"]}
    filtered = m.get("repo_filter") not in (None, "all")
    ctx = board.state_ctx(snap)
    by_unit = {}
    for p in m.get("pr_tab") or []:
        if not filtered or p["repo"] == m["repo_filter"]:
            by_unit.setdefault(p["unit"], []).append(p)
    home = lambda uid: (units.get(uid) or {}).get("project")  # noqa: E731
    owner = ("owner", views.WHO_KO["owner"])
    links = lambda uid: _refs(snap, uid, [p for p in by_unit.get(uid, []) if uid][:1])  # noqa: E731
    out, own_card = [], set()
    for c in (m.get("cards") or []) + (m.get("asks") or []):
        uid = c.get("unit")
        own_card |= {(uid, f"decision:{x}") for x in (c.get("id"), c.get("key")) if x}
        if filtered and uid not in rows:
            continue
        q = views.gist(next((x for x in str(c.get("question") or "").splitlines() if x.strip()), c.get("headline")), 90)
        rec = c.get("recommended")
        out.append(("decide", _row("card" if c.get("id") else "ask", c.get("id") or c.get("key"), uid, q,
                                   " · ".join(x for x in (c.get("ask_text"), _tr("ps_recommended", pick=rec) if rec else None)
                                              if x) or _tr("ps_answer"), *owner,
                                   c.get("opened") or c.get("asked"), now, links(uid)), home(uid)))
    todo_ts = {t.get("tid"): t.get("ts") for t in m.get("owner_todos") or []}
    for x in board.owner_items(m):
        uid = x["unit"]
        todo = x["kind"] == "todo"
        title = views.gist(x["text"], 90) if todo else plain_title(x["title"], (units.get(uid) or {}).get("repo"))
        out.append(("owner", _row(x["kind"], x["ref"], uid, title or x["title"] or str(x["ref"]),
                                  _tr("ps_todo" if todo else "ps_check"), *owner,
                                  todo_ts.get(x["ref"]) if todo else (units.get(uid) or {}).get("updated"), now,
                                  links(uid)), home(uid)))
    for a in m.get("approvals") or []:
        if (a.get("tier") or 0) >= 3 and (not filtered or a.get("unit") in rows):
            out.append(("owner", _row("approval", a["rid"], a.get("unit"), views.gist(a.get("summary") or a.get("tool"), 90),
                                      _tr("ps_approve"), *owner, a.get("asked"), now, links(a.get("unit"))),
                        home(a.get("unit"))))
    for u in units.values():
        uid, r = u["id"], rows.get(u["id"])
        prs = by_unit.get(uid, [])
        if u.get("kind") == "foreman" or u["status"] == "waiting_owner" or not r and not prs:
            continue
        h, row = _unit_item(snap, m, u, r, r["group"] if r else board.unit_state(u, ctx)["group"], prs, now)
        if h == "wait" and any((uid, b) in own_card for b in u.get("blocked_by") or []):
            continue  # it waits on its own card, which is listed: one item
        if row or r:  # an archived unit is not a recent finish
            out.append((h, row, home(uid)))
    for x in ext.entries(snap, repo=m.get("repo_filter")):
        h = "done" if x["closed"] else {"owner": "owner", "reviewer": "review", "agent": "doing"}.get(x["waiting_on"], "wait")
        refs = [{"text": views.short_ref(p), "url": f"https://github.com/{p.replace('#', '/pull/')}"} for p in x["prs"]]
        if str(x.get("thread_url") or "").startswith("https://"):
            refs.append({"text": _tr("ps_thread"), "url": x["thread_url"]})
        state = _tr("external_marker", agent=x["agent"]) + (f" · {_tr('external_stale')}" if x["stale"] else "")
        row = _row("external", x["id"], None, x["title"], state, x["waiting_on"] or "none", x["who_ko"] or "-",
                   x["last_activity"], now, refs)
        out.append((h, None if h == "done" else row, x["_project"]))
    return out


def _info(x):
    """What an item's line adds to its badge: a state the heading does not already say, and the reviewer's name."""
    import views
    said = {_tr(k) for k in ("ps_answer", "ps_todo", "ps_check", "ps_approve", "ps_working", "ps_fixing", "ps_asked")}
    named = x["who"] == "reviewer" and x["who_ko"] != views.WHO_KO["reviewer"]
    return " · ".join(([x["goal"]] if x.get("goal") else []) + ([] if x["state"] in said else [x["state"]])
                      + ([x["who_ko"]] if named else []))


def _groups(found):
    """[{key, label, short, mark, n, rows}] of the headings that have something, in HEADINGS order; a group's oldest
    item first."""
    out = []
    for k in HEADINGS:
        mine = [row for h, row in found if h == k]
        if mine:
            out.append({"key": k, "label": _tr("pg_" + k), "short": _tr("pgs_" + k), "mark": MARKS[k], "n": len(mine),
                        "rows": sorted(({**x, "info": _info(x)} for x in mine if x), key=lambda x: -(x["age_h"] or 0))})
    return out


def _block(ctx, rows, bid, title, members, found, closed=None, other=False, externals=()):
    import board
    import externals as ext
    units = []
    for u in members:
        r = rows.get(u["id"])
        v = (r or {}).get("view") or {}
        st = r["state"] if r else board.unit_state(u, ctx)
        units.append({"id": u["id"], "title": (r or u)["title"], "status": u["status"], "status_label": st["label"],
                      "group": st["group"], "line": v.get("status_line") or st["label"], "next": v.get("next"),
                      "who": v.get("who"), "who_ko": v.get("who_ko"), "closed": u["status"] in graph.CLOSED})
    order = {uid: i for i, uid in enumerate(rows)}
    units.sort(key=lambda x: (x["closed"], order.get(x["id"], len(order))))
    counts = {}
    for x in units:
        counts[x["group"]] = counts.get(x["group"], 0) + 1
    groups = _groups(found)
    live = {g["key"] for g in groups} - {"done"}
    complete = not other and (bool(closed) or not live and (bool(units) or bool(externals)))
    moving = live & {"decide", "owner"} if closed else live & set(MOVING)  # closed by hand: only the owner's items open it
    return {"id": bid, "title": title, "other": other, "complete": complete, "collapsed": not moving,
            "groups": groups, "counts": counts, "units": units, "externals": [ext.public(x) for x in externals],
            "updated": max([u.get("updated") or "" for u in members]
                           + [str(y or "") for x in externals for y in (x["last_activity"], x["_updated"])],
                           default="") or None}


def blocks(snap, m):
    """m["projects"]: projects with something for the owner first, then the moving ones, the folded ones and the
    complete ones, latest update first within each; items of no project are the 기타 block, placed the same way. Also
    sets m["project_totals"] (every heading summed over the blocks) and m["unowned_prs"] (open PRs no unit tracks, a
    count: they are on the PR tab). Called at the end of board.model, after the views and the summary."""
    import board
    import externals as ext
    ctx = board.state_ctx(snap)
    rows = {r["id"]: r for sec in m["sections"] for r in sec["rows"]}
    filtered = m.get("repo_filter") not in (None, "all")
    projects = snap.get("projects") or {}
    found = {}
    for h, row, pid in items(snap, m):
        found.setdefault(pid if pid in projects else OTHER, []).append((h, row))
    members = {pid: [] for pid in (*projects, OTHER)}
    for u in snap["units"].values():
        if u.get("kind") == "foreman" or (filtered and u["id"] not in rows):
            continue
        if u.get("project") in projects:
            members[u["project"]].append(u)
        elif (rows[u["id"]]["group"] if u["id"] in rows else board.unit_state(u, ctx)["group"]) not in board.ARCHIVABLE:
            members[OTHER].append(u)
    shown = ext.entries(snap, repo=m.get("repo_filter"))
    out = [_block(ctx, rows, pid, p["title"], members[pid], found.get(pid, []), p.get("closed"),
                  externals=[x for x in shown if x["_project"] == pid]) for pid, p in projects.items()]
    for b in out:
        b["updated"] = b["updated"] or projects[b["id"]].get("updated")
    unfiled = [x for x in shown if x["_project"] not in projects and not x["closed"]]
    if members[OTHER] or unfiled or any(row for _, row in found.get(OTHER, [])):
        out.append(_block(ctx, rows, OTHER, _tr("project_other"), members[OTHER], found.get(OTHER, []), other=True,
                          externals=unfiled))

    def rank(b):
        keys = {g["key"] for g in b["groups"]}
        return 0 if keys & {"decide", "owner"} else 3 if b["complete"] else 2 if b["collapsed"] else 1
    out.sort(key=lambda b: b["updated"] or "", reverse=True)
    out.sort(key=lambda b: (rank(b), b["other"]))
    m["project_totals"] = [{**{k: v for k, v in g.items() if k != "rows"}, "n": sum(
        x["n"] for b in out for x in b["groups"] if x["key"] == g["key"])} for g in _groups([(h, None) for h in HEADINGS])]
    m["unowned_prs"] = sum(1 for p in m.get("pr_tab") or []
                           if not p["unit"] and (not filtered or p["repo"] == m["repo_filter"]))
    return out


# ---------- suggest (read-only) ----------

SIGNALS = ("epic", "thread", "topic", "parent")


def _signal_keys(u, sig):
    if sig in ("epic", "thread"):
        return [(u.get("origin") or {}).get(sig)]
    if sig == "topic":
        return (u.get("keys") or {}).get("topic") or []
    return [u.get("parent") or (u["id"] if u.get("children") else None)]


def suggest(snap):
    """Groups of >= 2 open units sharing an origin epic or thread, a topic key, or a parent, not all in one project
    already, each with the command that would file them. Nothing is recorded."""
    units = {k: u for k, u in snap["units"].items() if u.get("kind") != "foreman" and u["status"] not in graph.CLOSED}
    out, seen = [], set()
    for sig in SIGNALS:
        by = {}
        for u in units.values():
            for k in _signal_keys(u, sig):
                if k and u["id"] not in by.setdefault(k, []):
                    by[k].append(u["id"])
        for key, ids in sorted(by.items()):
            ids = sorted(ids)
            pids = {uid: units[uid].get("project") for uid in ids}
            owned = set(pids.values()) - {None}
            if len(ids) < 2 or (len(owned) == 1 and None not in pids.values()) or frozenset(ids) in seen:
                continue
            seen.add(frozenset(ids))
            if len(owned) == 1:
                pid = owned.pop()
                hint = f"foundry project add {pid} " + " ".join(x for x in ids if pids[x] != pid)
            else:
                title = (units.get(key) or {}).get("title") or key if sig == "parent" else key
                slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-")[:40] or "project"
                hint = (f"foundry project new {slug} --title {shlex.quote(title)} "
                        + " ".join(f"--unit {x}" for x in ids))
            out.append({"signal": sig, "key": key, "units": ids, "projects": pids, "hint": hint})
    return out


# ---------- commands ----------

def _unknown_units(snap, ids):
    bad = next((x for x in ids if x not in snap["units"]), None)
    return "refused: " + cl.unknown_unit(bad, snap) if bad else None


def add_record(snap, pid, ids, by):
    """The project.add record filing ids into pid (a unit in another project moves), or None when all are in it."""
    units = snap["units"]
    ids = [x for x in dict.fromkeys(ids) if units[x].get("project") != pid]
    if not ids:
        return None
    return ("project.add", {"pid": pid, "units": ids, "by": by,
                            "moved": {x: units[x]["project"] for x in ids if units[x].get("project")}})


def _write(by, action, decide):
    """Check the caller, then decide(snap, by) -> (output | refusal text, records) under the journal lock."""
    by, err = writer(by, action)
    if err:
        return graph.fail(err)
    out, _ = cl.transact(lambda snap: decide(snap, by))
    return graph.fail(out) if isinstance(out, str) else graph.emit(out) or 0


def cmd_new(a):
    def decide(snap, by):
        title = _one_line(a.title)
        err = (cl.unit_id_error(a.pid) or (f"refused: project {a.pid} exists" if a.pid in (snap.get("projects") or {})
                                           else None)
               or (None if title else "refused: --title needs one non-empty line") or _unknown_units(snap, a.unit))
        if err:
            return err.replace("invalid unit id", "refused: invalid project id"), []
        recs = [("project.new", {"pid": a.pid, "title": title, "by": by})]
        add = add_record(snap, a.pid, a.unit, by) if a.unit else None
        recs += [add] if add else []
        return {"project": a.pid, "title": title, "by": by, "units": add[1]["units"] if add else [],
                "moved": add[1]["moved"] if add else {}}, recs
    return _write(a.by, f"creating project {a.pid}", decide)


def cmd_add(a):
    def decide(snap, by):
        err = unknown_project(snap, a.pid) or _unknown_units(snap, a.units)
        if err:
            return err, []
        add = add_record(snap, a.pid, a.units, by)
        return {"project": a.pid, "added": add[1]["units"] if add else [], "moved": add[1]["moved"] if add else {},
                "by": by}, [add] if add else []
    return _write(a.by, f"adding units to project {a.pid}", decide)


def cmd_remove(a):
    def decide(snap, by):
        err = unknown_project(snap, a.pid) or _unknown_units(snap, a.units)
        if err:
            return err, []
        ids = list(dict.fromkeys(a.units))
        gone = [x for x in ids if snap["units"][x].get("project") == a.pid]
        out = {"project": a.pid, "removed": gone, "not_in_project": [x for x in ids if x not in gone], "by": by}
        return out, [("project.remove", {"pid": a.pid, "units": gone, "by": by})] if gone else []
    return _write(a.by, f"removing units from project {a.pid}", decide)


def cmd_set(a):
    closed = True if a.close else False if a.reopen else None

    def decide(snap, by):
        err = unknown_project(snap, a.pid)
        title = _one_line(a.title) if a.title is not None else None
        if not err and a.title is not None and not title:
            err = "refused: --title needs one non-empty line"
        if not err and title is None and closed is None:
            err = "refused: give --title, --close or --reopen"
        if err:
            return err, []
        p = snap["projects"][a.pid]
        rec = {"pid": a.pid, "by": by}
        if title and title != p["title"]:
            rec |= {"title": title, "old_title": p["title"]}
        if closed is not None and closed != bool(p.get("closed")):
            rec["closed"] = closed
        out = {"project": a.pid, "title": rec.get("title", p["title"]),
               "closed": closed if closed is not None else bool(p.get("closed")), "by": by}
        return out, [("project.set", rec)] if len(rec) > 2 else []
    return _write(a.by, f"changing project {a.pid}", decide)


def _blocks(snap):
    import board
    return {b["id"]: b for b in board.model(snap)["projects"]}


def cmd_list(a):
    snap = cl.load()
    projects = snap.get("projects") or {}
    out = [{"id": b["id"], "title": b["title"], "units": len(b["units"]),
            "open": sum(1 for x in b["units"] if not x["closed"]), "complete": b["complete"],
            "closed": projects[b["id"]].get("closed")} for b in _blocks(snap).values() if not b["other"]]
    return graph.emit(out) or 0


def cmd_show(a):
    snap = cl.load()
    err = unknown_project(snap, a.pid)
    if err:
        return graph.fail(err)
    return graph.emit({**snap["projects"][a.pid], "block": _blocks(snap)[a.pid]}) or 0


def cmd_suggest(a):
    return graph.emit(suggest(cl.load())) or 0


def cmd_origin(a):
    def decide(snap, by):
        err = _unknown_units(snap, [a.id]) or (None if a.epic or a.thread else "refused: give --epic or --thread")
        if err:
            return err, []
        rec = {"id": a.id, "epic": a.epic, "thread": a.thread, "by": by}
        return {"unit": a.id, "origin": {k: getattr(a, k) or ((snap["units"][a.id].get("origin") or {}).get(k))
                                         for k in ("epic", "thread")}, "by": by}, [("unit.origin", rec)]
    return _write(a.by, f"setting unit {a.id}'s origin", decide)


def add_cli(sp):
    p = sp.add_parser("project", help="group units into projects (owner or foreman); the board's default view")
    p = p.add_subparsers(dest="sub", required=True)
    n = p.add_parser("new")
    n.add_argument("pid"); n.add_argument("--title", required=True)
    n.add_argument("--unit", action="append", default=[], help="file this unit too (repeatable)")
    for name, fn in (("add", cmd_add), ("remove", cmd_remove)):
        x = p.add_parser(name, help="a unit in another project moves" if name == "add" else None)
        x.add_argument("pid"); x.add_argument("units", nargs="+")
        x.add_argument("--by", choices=graph.ROLES)
        x.set_defaults(func=fn)
    st = p.add_parser("set")
    st.add_argument("pid"); st.add_argument("--title")
    g = st.add_mutually_exclusive_group()
    g.add_argument("--close", action="store_true", help="mark it complete by hand")
    g.add_argument("--reopen", action="store_true")
    for x, fn in ((n, cmd_new), (st, cmd_set)):
        x.add_argument("--by", choices=graph.ROLES)
        x.set_defaults(func=fn)
    p.add_parser("list").set_defaults(func=cmd_list)
    sh = p.add_parser("show")
    sh.add_argument("pid"); sh.set_defaults(func=cmd_show)
    p.add_parser("suggest", help="read-only: groups of open units that share an epic, thread, topic or parent") \
        .set_defaults(func=cmd_suggest)


def add_unit_cli(u):
    o = u.add_parser("origin", help="where a unit came from (hints for `foundry project suggest`)")
    o.add_argument("id"); o.add_argument("--epic", metavar="KEY"); o.add_argument("--thread", metavar="REF")
    o.add_argument("--by", choices=graph.ROLES)
    o.set_defaults(func=cmd_origin)
