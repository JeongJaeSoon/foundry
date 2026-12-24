"""Weekly maintenance: one goal unit per repo of prefs `maintenance.repos` and ISO week, in that order: dead code, flaky
tests, outdated docs, CI speed. Small PRs, and finding nothing is a fine result.

`foundry maintenance run` (the schedule calls it) only queues units; the usual launch rules start them. It does nothing
with `maintenance.enabled` off, with no repos, or during a battery stop (the stream says so again when the stop ends).
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

TASKS = ("dead-code", "flaky-tests", "docs", "ci-speed")
STATE = {"maintenance": {"skipped": None}}
UNIT_FIELDS = {"maintenance": None}


def _op_unit(s, r, ts):
    u = s["units"].get(r["id"])
    if u is not None:
        u["maintenance"] = {"repo": r.get("repo"), "week": r.get("week")}


def _op_skipped(s, r, ts):
    s["maintenance"] = {"skipped": r.get("week")}


OPS = {"maintenance.unit": _op_unit, "maintenance.skipped": _op_skipped}


def conf(p=None):
    if p is None:
        import prefs
        p = prefs.load()
    return p.get("maintenance") or {}


def schedule(p):
    """The weekly schedule as a prefs `schedules` entry, or None. It is added to the owner's own list, which would
    otherwise replace the shipped one and leave this out."""
    c = conf(p)
    if not c.get("enabled") or not c.get("repos") or any(s.get("name") == "maintenance" for s in p.get("schedules") or []):
        return None
    return {"name": "maintenance", "cron": c["cron"], "run": "foundry maintenance run"}


def week_of(now):
    y, w, _ = now.astimezone(cl.zone()).isocalendar()
    return f"{y}w{w:02d}"


def owed(snap, now=None):
    """This week's run was skipped for a battery stop."""
    return (snap.get("maintenance") or {}).get("skipped") == week_of(now or cl.now())


def plan(snap, p, now=None):
    """[{repo, unit | skip}] in prefs order."""
    import launcher
    import unitids
    from graph import CLOSED
    repos, week, out = launcher.load_repos(), week_of(now or cl.now()), []
    for name in conf(p).get("repos") or []:
        repo = launcher.repo_name(name, repos)
        uid = unitids.clean(f"maint-{repo.rsplit('/', 1)[-1].lower()}-{week}")
        before = [u["id"] for u in snap["units"].values()
                  if (u.get("maintenance") or {}).get("repo") == repo and u["status"] not in CLOSED and u["id"] != uid]
        if repo not in repos:
            out.append({"repo": name, "skip": "not in the registry (`foundry repo list`)"})
        elif cl.unit_id_error(uid):
            out.append({"repo": name, "skip": cl.unit_id_error(uid)})
        elif uid in snap["units"]:
            out.append({"repo": repo, "skip": f"{uid} already exists"})
        elif before:
            out.append({"repo": repo, "skip": f"{before[0]} is still open"})
        else:
            out.append({"repo": repo, "unit": uid, "week": week})
    return out


def records(row, p):
    import i18n
    tr = lambda k, **kw: i18n.t("board.maint_" + k, **kw)  # noqa: E731
    uid, tasks = row["unit"], conf(p).get("tasks") or []
    return [("unit.new", {"id": uid, "kind": "project", "title": tr("title", repo=row["repo"], week=row["week"]),
                          "repo": row["repo"], "lead": "foundry:line-lead", "ticket": [], "pr": [], "topic": []}),
            ("unit.tracker", {"id": uid, "tracker": "none"}),
            ("maintenance.unit", {"id": uid, "repo": row["repo"], "week": row["week"]}),
            ("unit.goal", {"id": uid, "text": tr("goal", repo=row["repo"]),
                           "finish": [tr(t.replace("-", "_")) for t in tasks], "by": "foundry"}),
            ("unit.checkpoint", {"id": uid, "note": (
                "Weekly maintenance. For each finish line: look, fix what is clearly wrong in a small PR of its own (tests "
                "green, no behaviour change), and record the finish line with what you checked. Nothing found is a result: "
                "record it as such, never invent work. Anything larger or with a choice in it goes into the report, not "
                "into a PR.")})]


def run(dry=False, p=None, now=None):
    import battery
    import prefs
    p, now = p or prefs.load(), now or cl.now()
    c = conf(p)
    if not c.get("enabled"):
        return {"made": [], "why": "prefs maintenance.enabled is off"}
    if not c.get("repos"):
        return {"made": [], "why": "prefs maintenance.repos is empty"}

    def decide(snap):
        if battery.holds(snap):
            week = week_of(now)
            return ({"made": [], "why": "battery stop: the stream says so when it ends, then run this again"},
                    [] if dry or owed(snap, now) else [("maintenance.skipped", {"week": week})])
        rows = plan(snap, p, now)
        made = [r for r in rows if r.get("unit")]
        recs = [x for r in made for x in records(r, p)]
        if owed(snap, now):
            recs.append(("maintenance.skipped", {"week": None}))
        return ({"made": [r["unit"] for r in made], "skipped": [r for r in rows if r.get("skip")]}, [] if dry else recs)

    return cl.transact(decide)[0]


def cmd(a):
    print(json.dumps(run(a.dry_run) | ({"dry_run": True} if a.dry_run else {}), ensure_ascii=False, indent=1))
    return 0


def add_cli(sp):
    s = sp.add_parser("maintenance", help="weekly maintenance units (prefs maintenance)").add_subparsers(dest="sub", required=True)
    r = s.add_parser("run", help="queue this week's unit for each repo of prefs maintenance.repos")
    r.add_argument("--dry-run", action="store_true")
    r.set_defaults(func=cmd)
