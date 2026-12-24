"""One unit per goal: what the unit is for, the finish lines that say it is reached, and the extra worktrees its lead works
in, so several PRs in several repos stay one unit with one lead.

A finish line is met with evidence (`foundry unit goal <id> --met N --evidence ...`); a lead's done is refused while one
is not. That is on top of the usual done gate, never instead of it. A unit without a goal works as before.
"""

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import graph  # noqa: E402

UNIT_FIELDS = {"goal": None, "worktrees": []}
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")
WRITERS = ("owner", "foreman", "lead", "shop-boss")


def _op_goal(s, r, ts):
    u = s["units"].get(r["id"])
    if u is None:
        return
    g = u.get("goal") or {"text": None, "finish": []}
    if r.get("text"):
        g["text"] = r["text"]
    if r.get("finish"):
        have = {f["text"]: f for f in g["finish"]}
        g["finish"] = [have.get(t) or {"text": t, "met": None} for t in r["finish"]]
    u["goal"], u["updated"] = g, ts


def _op_met(s, r, ts):
    u = s["units"].get(r["id"]) or {}
    fin = (u.get("goal") or {}).get("finish") or []
    if 1 <= int(r["n"]) <= len(fin):
        fin[int(r["n"]) - 1]["met"] = {"evidence": r.get("evidence"), "by": r.get("by"), "ts": ts}
        u["updated"] = ts


def _op_worktree(s, r, ts):
    u = s["units"].get(r["id"])
    if u is not None:
        u["worktrees"] = [w for w in u.get("worktrees") or [] if w["path"] != r["path"]] + [
            {k: r.get(k) for k in ("repo", "path", "branch")}]
        u["updated"] = ts


OPS = {"unit.goal": _op_goal, "unit.goal.met": _op_met, "unit.worktree.add": _op_worktree}


def progress(u):
    """What the board shows of a goal: its text, finish lines, PR counts and one line; None for a unit without one."""
    import i18n
    g = u.get("goal")
    if not g:
        return None
    prs = [p for p in u.get("prs") or [] if isinstance(p, dict)]
    fin = g.get("finish") or []
    done, merged = sum(1 for f in fin if f["met"]), sum(1 for p in prs if str(p.get("state")).upper() == "MERGED")
    return {"text": g.get("text"), "finish": [{"text": f["text"], "met": bool(f["met"])} for f in fin], "done": done,
            "total": len(fin), "prs": len(prs), "merged": merged, "repos": sorted({p["repo"] for p in prs if p.get("repo")}),
            "line": i18n.t("board.goal_line", done=done, total=len(fin), merged=merged, prs=len(prs))}


def done_refusal(u):
    left = [f"{i}. {f['text']}" for i, f in enumerate((u.get("goal") or {}).get("finish") or [], 1) if not f["met"]]
    if not left:
        return None
    return (f"finish line(s) not met: {'; '.join(left)}. Meet each and record it: `foundry unit goal {u['id']} --met <n> "
            "--evidence \"<what you ran and saw>\"`")


def writer(snap, by, uid):
    """(role, refusal): the owner, the foreman, or the unit's own lead."""
    by, err = graph.check_by(by, "changing a unit's goal")
    if err:
        return None, err
    if by not in WRITERS or (by in ("lead", "shop-boss") and not graph.own_unit(snap, by, uid)):
        return None, f"refused: a {by} changes only its own unit, not {uid}"
    return by, None


def cmd_goal(a):
    snap = cl.load()
    u = snap["units"].get(a.id)
    if not u:
        return graph.fail(cl.unknown_unit(a.id, snap))
    if not (a.text or a.finish or a.met):
        return graph.emit(u.get("goal")) or 0
    by, err = writer(snap, a.by, a.id)
    if err:
        return graph.fail(err)
    fin = [f.strip() for f in a.finish or []]
    if any(not f or "\n" in f for f in fin):
        return graph.fail("refused: each --finish is one non-empty line")
    old = (u.get("goal") or {}).get("finish") or []
    if by in ("lead", "shop-boss") and fin and any(f["text"] not in fin for f in old):
        return graph.fail("refused: a lead adds finish lines but never drops or rewords one: that is the owner's or the "
                          "foreman's (pass the old ones again with the new)")
    recs = [("unit.goal", {"id": a.id, "text": a.text, "finish": fin, "by": by})] if a.text or fin else []
    if a.met:
        n = len(fin) or len(old)
        if not (a.evidence or "").strip():
            return graph.fail("refused: --met needs --evidence: what you ran and saw")
        if not 1 <= a.met <= n:
            return graph.fail(f"refused: {a.id} has {n} finish line(s), not a number {a.met}")
        recs.append(("unit.goal.met", {"id": a.id, "n": a.met, "evidence": a.evidence.strip(), "by": by}))
    snap = cl.append_many(recs)
    return graph.emit({"unit": a.id, "goal": snap["units"][a.id]["goal"]}) or 0


def cmd_worktree(a):
    """Another checkout for the same unit: a second repo, or a second branch of one (`--name`)."""
    import launcher
    snap = cl.load()
    u = snap["units"].get(a.id)
    if not u:
        return graph.fail(cl.unknown_unit(a.id, snap))
    _, err = writer(snap, a.by, a.id)
    if err:
        return graph.fail(err)
    if u["status"] in graph.CLOSED:
        return graph.fail(f"refused: {a.id} is {u['status']}")
    if a.name and not NAME_RE.fullmatch(a.name):
        return graph.fail("refused: --name is lowercase letters, digits and dashes")
    repos = launcher.load_repos()
    repo = launcher.repo_name(a.repo, repos)
    if repo not in repos:
        return graph.fail(f"refused: repo {a.repo!r} is not in the registry (`foundry repo list`)")
    leaf = f"{a.id}-{a.name}" if a.name else a.id
    wt = {"repo": repo, "branch": f"foundry/{leaf}",
          "path": os.path.join(os.path.expanduser(cl.load_config()["worktree_root"]), repo, leaf)}
    for v in snap["units"].values():
        for w in cl.unit_worktrees(v):
            if w["path"] == wt["path"] or (w.get("repo"), w.get("branch")) == (repo, wt["branch"]):
                if v["id"] == a.id:
                    return graph.emit({"unit": a.id, "worktree": w, "already": True}) or 0
                return graph.fail(f"refused: {w['path']} ({w.get('branch')}) already belongs to unit {v['id']}")
    if os.path.exists(wt["path"]):
        return graph.fail(f"refused: {wt['path']} exists and is no unit's worktree; use another --name")
    err = launcher.make_worktree(wt)
    if err:
        return graph.fail(err, 1)
    cl.append("unit.worktree.add", id=a.id, **wt)
    return graph.emit({"unit": a.id, "worktree": wt}) or 0


def add_unit_cli(u):
    g = u.add_parser("goal", help="the unit's goal and finish lines; --met records one as reached, with evidence")
    g.add_argument("id"); g.add_argument("--text"); g.add_argument("--finish", action="append", metavar="LINE",
                                                                   help="repeat for each; replaces the list")
    g.add_argument("--met", type=int, metavar="N"); g.add_argument("--evidence")
    g.add_argument("--by", choices=graph.ROLES)
    g.set_defaults(func=cmd_goal)
    w = u.add_parser("worktree", help="another checkout for the same unit: a second repo, or --name for a second branch")
    w.add_argument("id"); w.add_argument("--repo", required=True); w.add_argument("--name")
    w.add_argument("--by", choices=graph.ROLES)
    w.set_defaults(func=cmd_worktree)


def board(snap, m):
    for sec in m.get("sections") or []:
        for r in sec["rows"]:
            r["goal"] = progress(snap["units"].get(r["id"]) or {})
