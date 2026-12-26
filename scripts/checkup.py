"""The morning check (prefs `checkup`, off by default): once per workday, one list of the waits and units that did not move.

A wait's check-by time is its own `--until`, else `checkup.business_days.<kind>` after its last progress; a unit in
progress has `business_days.lead` after its last record. Weekends and prefs `days_off` do not count. What passed it is
listed with what it waits for, since when, and the act that fits. The stream says one line at `checkup.time`
(`foundry checkup` prints the list and records it), and an item comes back only after its whole time passed again.

It extends what exists and sends nothing: review reminders stay `aging.pr_cycle`'s, one per ask, which with the check on
files the due ones in one go, at the first pass from `checkup.time` on a workday (`reminders_wait`)."""

import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

SAID = "watch-checkup.json"  # {"said": day, "remind": day}: what this morning already did
KEEP_DAYS = 60
SLACK = 0.25  # of a business day: a check at 09:30 finds what was listed at 09:40 the day before
KINDS = {"pr-review": "review", "pr-merge": "merge", "mergeable": "merge", "ci": "ci", "deploy-window": "deploy",
         "team": "team", "jira": "jira"}  # time, approval and battery waits have their own end
ACTS = {
    "review": "no review yet: {review}",
    "merge": "read the PR's merge state (`foundry pr refresh {ref}`); have the unit's lead merge it or fix what holds it",
    "ci": "look at the checks (`foundry pr refresh {ref}`): stuck, waiting for an approval to run, or red; tell the lead",
    "deploy": "look at the deploy itself; record it (`foundry unit deployed`) or give the wait a new time",
    "team": "read the asked thread first; if nobody answered, draft one reminder and show it to the owner before it goes out",
    "jira": "read the ticket; clear the wait or give it a new time",
    "lead": "nudge the lead (SendMessage when it is live, else `foundry unit resume {unit}`): where it is, what blocks it",
}
REVIEW = {
    "remind": "a reminder is due and foundry files it in the ask thread",
    "reminded": "a reminder is filed: send the dispatcher",
    "ask-pending": "the ask itself is not out yet: send the dispatcher",
    "no-ask-thread": "no ask went out: have the lead file one (`foundry review assign {ref} --unit {unit}`)",
    "owner-decision": "the owner has a card for it: nothing to send",
    "done": "it was reminded once: look for another reviewer (`foundry review load`), no second reminder",
    "look": "read the PR (`foundry pr refresh {ref}`): foundry has no reminder due for it",
}


def _op_listed(s, r, ts):
    seen = s.setdefault("checkups", {})  # {item key: when it was last listed}; no key at all until the check is used
    for k in r.get("keys") or []:
        seen[k] = ts
    cut = cl.parse_ts(ts)
    for k, t in list(seen.items()):
        if cut and (cl.parse_ts(t) or cut) < cut - dt.timedelta(days=KEEP_DAYS):
            del seen[k]


OPS = {"checkup.listed": _op_listed}


def conf(p=None):
    if p is None:
        import prefs
        p = prefs.load()
    return p.get("checkup") or {}


def _latest(*stamps):
    got = [t for t in (cl.parse_ts(x) if isinstance(x, str) else x for x in stamps) if t]
    return max(got) if got else None


def review_progress(snap, ref):
    """The last thing that happened about a PR's review: an ask or reminder that reached Slack, a review."""
    import aging
    import outbox
    asks = [outbox.posted_at(o) for o in aging._asks(snap, ref)]
    prs = [pr for u in snap["units"].values() for pr in u.get("prs") or [] if f"{pr.get('repo')}#{pr.get('number')}" == ref]
    return _latest(*asks, *(pr.get("approved") for pr in prs))


def review_state(snap, ref, act):
    """The REVIEW key of a waiting review: what `foundry pr age` says of the PR, else what the outbox shows."""
    import aging
    import outbox
    if act in REVIEW:
        return act
    if any(outbox.posted_at(o) for o in aging._asks(snap, ref, ("review-remind",))):
        return "done"
    return "look" if aging._asks(snap, ref) else "no-ask-thread"


def threads(snap, uid):
    """The Slack threads this unit wrote in, newest first: what to read before a reminder to another team."""
    import outbox
    out = {}
    for o in (snap.get("outbox") or {}).values():
        at = outbox.posted_at(o)
        if o.get("unit") == uid and at and o.get("kind") == "message":
            key = (o.get("channel"), o.get("thread") or o.get("sent_ts"))
            out[key] = max(at, out.get(key, at))
    return [{"channel": c, "thread": t} for (c, t), _ in sorted(out.items(), key=lambda kv: kv[1], reverse=True)[:3]]


def candidates(snap):
    """Every open wait and every unit in progress: {key, unit, kind, ref, for, since, until}. since: the last progress."""
    out = []
    for u in snap["units"].values():
        if u.get("kind") == "foreman" or u.get("held") or u.get("blocked_by"):
            continue
        if u["status"] in ("waiting_others", "in_progress"):
            for w in u.get("waits") or []:
                kind = KINDS.get(w["kind"])
                if kind:
                    since = _latest(w.get("since"), review_progress(snap, w["ref"]) if kind == "review" else None)
                    out.append({"key": f"{u['id']}|{w['wid']}", "unit": u["id"], "kind": kind, "ref": w.get("ref"),
                                "for": w.get("note") or w.get("ref") or w["kind"], "since": since,
                                "until": cl.parse_ts(w["until"]) if w.get("until") else None})
        if u["status"] == "in_progress" and not u.get("waits"):
            todos = [t for t in (u.get("todos") or {}).values() if t.get("status") != "completed"]
            goal = [f for f in (u.get("goal") or {}).get("finish") or [] if not f.get("met")]
            left = ", ".join(f"{n} {what}" for n, what in ((len(todos), "open task(s)"), (len(goal), "finish line(s) left")) if n)
            out.append({"key": f"{u['id']}|lead", "unit": u["id"], "kind": "lead", "ref": None,
                        "for": left or "its lead", "since": _latest(u.get("updated"), u.get("created")), "until": None})
    return out


def items(snap, p, now):
    """The candidates past their check-by time and not listed within that time, oldest first, each with its act."""
    import aging
    import factory
    import prefs
    zone, off, days = factory._zone(p), prefs.days_off(p), conf(p)["business_days"]
    listed, acts, out = snap.get("checkups") or {}, None, []
    for c in candidates(snap):
        since, limit = c["since"], days[c["kind"]]
        if not since:
            continue
        age = factory.business_hours(since, now, zone, off) / 24
        if (now < c["until"]) if c["until"] else age < limit:
            continue
        last = cl.parse_ts(listed.get(c["key"]))
        if last and last > since and factory.business_hours(last, now, zone, off) / 24 < max(limit, 1) - SLACK:
            continue
        review = ""
        if c["kind"] == "review":
            acts = aging.actions(snap, now, p) if acts is None else acts
            review = REVIEW[review_state(snap, c["ref"], acts.get(c["ref"]))].format(ref=c["ref"], unit=c["unit"])
        row = {"key": c["key"], "unit": c["unit"], "kind": c["kind"], "waits_for": c["for"], "ref": c["ref"],
               "since": cl.iso(since), "business_days": round(age, 1),
               "act": ACTS[c["kind"]].format(ref=c["ref"], unit=c["unit"], review=review)}
        if c["kind"] == "team":
            row["read"] = threads(snap, c["unit"])
        out.append(row)
    return sorted(out, key=lambda r: r["since"])


def open_now(p, now):
    """Whether the check may speak: a workday, from checkup.time on, outside slack_quiet."""
    import prefs
    zone = prefs.tz(p)
    t = now.astimezone(zone)
    return (prefs.is_workday(now, p) and t.strftime("%H:%M") >= conf(p)["time"]
            and not prefs.in_window(now, p["slack_quiet"], zone))


def _day(p, now):
    import prefs
    return now.astimezone(prefs.tz(p)).date().isoformat()


def _done(what, p, now):
    import watchers
    return watchers._side(SAID, {}).get(what) == _day(p, now)


def _mark(what, p, now):
    import watchers
    watchers._side_write(SAID, watchers._side(SAID, {}) | {what: _day(p, now)})


def reminders_wait(p, now, claimed=False):
    """Whether a due review reminder is held for the next morning check; never while the check is off. The pass that
    may file them marks the day (a claimed stream only), so one due later today waits for tomorrow."""
    if not conf(p).get("enabled"):
        return False
    if not open_now(p, now) or _done("remind", p, now):
        return True
    if claimed:
        import watchers
        watchers.AFTER_COMMIT.append(lambda: _mark("remind", p, now))
    return False


def lines(now, p, claimed=False):
    """The stream's one line per workday, when the check is on and something is listed. Looked at once a morning:
    what passes its time later today is on tomorrow's list."""
    if not conf(p).get("enabled") or not open_now(p, now) or _done("said", p, now):
        return []
    if claimed:
        import watchers
        watchers.AFTER_PRINT.append(lambda: _mark("said", p, now))
    got = items(cl.load(), p, now)
    if not got:
        return []
    return [f"checkup ({len(got)}): {', '.join(dict.fromkeys(r['unit'] for r in got))}: run `foundry checkup` once and act "
            "on each item as it says"]


def cmd(a):
    import prefs
    p, now = prefs.load(), cl.now()

    def decide(snap):
        got = items(snap, p, now)
        keys = [r["key"] for r in got]
        return got, [("checkup.listed", {"keys": keys})] if keys and not a.dry_run else []

    got = cl.transact(decide)[0]
    print(json.dumps({"items": got, **({} if conf(p).get("enabled") else {"note": "prefs checkup.enabled is off"})},
                     ensure_ascii=False, indent=1))
    return 0


def add_cli(sp):
    s = sp.add_parser("checkup", help="waits and units that did not move past their check-by time, with the act for each")
    s.add_argument("--dry-run", action="store_true", help="do not record them as listed")
    s.set_defaults(func=cmd)
