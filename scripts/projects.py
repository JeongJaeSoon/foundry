"""Projects: groups of units above them. A unit belongs to at most one project (`u["project"]`); the board's
default view draws one block per project, the open units with none in a 기타 block. Only the owner, or the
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

def _block(m, ctx, rows, order, items, bid, title, members, closed=None, other=False, externals=()):
    import board
    import externals as ext
    units = []
    for u in members:
        r = rows.get(u["id"])
        if r:
            v = r.get("view") or {}
            units.append({"id": u["id"], "title": r["title"], "status": r["status"], "status_label": r["state"]["label"],
                          "group": r["group"], "line": v.get("status_line") or r["state"]["label"],
                          "next": v.get("next"), "who": v.get("who"), "who_ko": v.get("who_ko"),
                          "closed": bool(r["closed"])})
        else:
            st = board.unit_state(u, ctx)
            units.append({"id": u["id"], "title": u["title"], "status": u["status"], "status_label": st["label"],
                          "group": st["group"], "line": st["label"], "next": None, "who": None, "who_ko": None,
                          "closed": u["status"] in graph.CLOSED})
    units.sort(key=lambda x: (x["closed"], order.get(x["id"], len(order))))
    ids = {x["id"] for x in units}
    counts = {}
    for x in units:
        counts[x["group"]] = counts.get(x["group"], 0) + 1
    open_ext = sum(1 for x in externals if not x["closed"])
    complete = not other and (bool(closed) or not open_ext and (bool(units) or bool(externals))
                              and all(g in board.ARCHIVABLE for g in counts))
    prs = [p for u in members for p in u.get("prs") or [] if isinstance(p, dict)]
    cards = [c for c in (m.get("cards") or []) + (m.get("asks") or []) if c.get("unit") in ids]
    # A blocker that is one of these cards is already listed as a decision: one item, one line.
    carded = {f"decision:{x}" for c in cards for x in (c.get("id"), c.get("key")) if x}
    parts = [f"{label} {counts[k]}" for k, label in board.sections() if counts.get(k)]
    parts += [i18n.t("board.project_externals", n=open_ext)] if open_ext else []
    return {"id": bid, "title": title, "other": other, "complete": complete, "collapsed": complete,
            "summary": " · ".join(parts), "counts": counts, "units": units,
            "externals": [ext.public(x) for x in externals],
            "decisions": [{"key": c.get("key") or c.get("id"), "unit": c.get("unit"), "headline": c.get("headline")}
                          for c in cards],
            "owner_todos": [{"unit": x["unit"], "text": x["text"], "state": x["state"]} for x in items
                            if x["unit"] in ids],
            "open_prs": sum(1 for p in prs if str(p.get("state") or "").upper() == "OPEN"),
            "blocked": [f"{x['id']}: {b}" for x in units for b, ref in _blockers(rows.get(x["id"]))
                        if ref not in carded],
            "updated": max([u.get("updated") or "" for u in members]
                           + [str(y or "") for x in externals for y in (x["last_activity"], x["_updated"])],
                           default="") or None}


def _blockers(row):
    """(text, raw ref) of a unit's blockers; a stall has no ref. Matching on the raw ref keeps it independent of the
    text's language."""
    v = (row or {}).get("view") or {}
    texts = v.get("blocked") or []
    refs = v.get("blocked_refs") or []
    return [(t, refs[i] if i < len(refs) else None) for i, t in enumerate(texts)]


def blocks(snap, m):
    """m["projects"]: open projects (latest member update first), the 기타 block of open units with no project,
    then complete projects. Called at the end of board.model, after the views and the summary."""
    import board
    ctx = board.state_ctx(snap)
    rows = {r["id"]: r for sec in m["sections"] for r in sec["rows"]}
    order = {uid: i for i, uid in enumerate(rows)}
    filtered = m.get("repo_filter") not in (None, "all")
    items = board.owner_items(m)
    projects = snap.get("projects") or {}
    members, other = {pid: [] for pid in projects}, []
    for u in snap["units"].values():
        if u.get("kind") == "foreman" or (filtered and u["id"] not in rows):
            continue
        if u.get("project") in members:
            members[u["project"]].append(u)
        elif (rows[u["id"]]["group"] if u["id"] in rows else board.unit_state(u, ctx)["group"]) not in board.ARCHIVABLE:
            other.append(u)
    import externals as ext
    shown = ext.entries(snap, repo=m.get("repo_filter"))
    filed = {pid: [x for x in shown if x["_project"] == pid] for pid in projects}
    unfiled = [x for x in shown if x["_project"] not in projects and not x["closed"]]
    out = [_block(m, ctx, rows, order, items, pid, p["title"], members[pid], p.get("closed"), externals=filed[pid])
           for pid, p in projects.items()]
    for b, pid in zip(out, projects):
        b["updated"] = b["updated"] or projects[pid].get("updated")
    latest = lambda b: b["updated"] or ""  # noqa: E731
    head = sorted((b for b in out if not b["complete"]), key=latest, reverse=True)
    tail = sorted((b for b in out if b["complete"]), key=latest, reverse=True)
    if other or unfiled:
        head.append(_block(m, ctx, rows, order, items, OTHER, i18n.t("board.project_other"), other, other=True,
                           externals=unfiled))
    return head + tail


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
