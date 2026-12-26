"""When a decision card or question reaches the owner: at once when it is urgent, else at the next of prefs `cards.times`
on `cards.days`, never on a day off (prefs `days_off`). The board always shows every open one, with its ask time.

Urgent: the asker's `--urgent incident|today|blocks`; a deadline that falls before the next ask time or today; a
review the owner gives on someone else's PR (they wait on him); a PR the card names that lost its approval while the
card was waiting. Everything here is derived from the snapshot, so changing the prefs moves the cards already open.
"""

import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

REASONS = ("incident", "today", "blocks")
SAID = "watch-cards.json"


def _op_pr_state(s, r, ts):
    """Runs before gitpolicy's reducer (MODULES order), so `review` is still what the last read saw."""
    for u in [s["units"].get(r.get("unit"))]:
        for p in (u or {}).get("prs") or []:
            if p.get("repo") != r.get("repo") or p.get("number") != r.get("number") or "review" not in r:
                continue
            new = str(r.get("review") or "").upper()
            if new == "APPROVED":
                p.pop("approval_lost", None)
            elif str(p.get("review") or "").upper() == "APPROVED" and str(r.get("state") or "OPEN").upper() == "OPEN":
                p["approval_lost"] = p.get("approval_lost") or ts


def _op_urgent(s, r, ts):
    c = s["cards"].get(r["id"]) or s["decisions"].get(r["id"])
    if c is not None:
        c["urgent"] = r.get("urgent")


OPS = {"pr.state": _op_pr_state, "decide.urgent": _op_urgent}


def conf(p=None):
    if p is None:
        import prefs
        p = prefs.load()
    return p.get("cards") or {}


def next_slot(t, c, zone, off=()):
    """The first ask time at or after t, on a day of `cards.days` that is not one of the days off (prefs.days_off)."""
    import prefs
    t = t.astimezone(zone)
    for day in range(366):
        d = t + dt.timedelta(days=day)
        if d.isoweekday() not in c["days"] or prefs.is_off(d.date(), off):
            continue
        for hhmm in sorted(c["times"]):
            at = d.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)
            if at >= t:
                return at
    return t  # no usable time in the prefs: ask at once


def lost_approval(snap, card, since):
    """A PR the card names that lost its approval at or after `since`, else None."""
    import decide
    refs = {r[3:].lower() for r in decide.card_refs(card) if r.startswith("pr:")}
    for u in snap["units"].values():
        for p in u.get("prs") or []:
            ref = f"{p.get('repo')}#{p.get('number')}"
            lost = cl.parse_ts(p.get("approval_lost")) if p.get("approval_lost") else None
            if ref.lower() in refs and lost and (since is None or lost >= since):
                return ref
    return None


def timing(snap, card, p=None, now=None):
    """{"due", "at", "urgent"}: whether an open card (or ask) has reached its ask time, when that is, and why it does
    not wait for one (a reason code, else None)."""
    import prefs
    p = p or prefs.load()
    c, now, zone = conf(p), now or cl.now(), cl.zone()
    opened = cl.parse_ts(card.get("opened") or card.get("asked") or "") or now
    slot = next_slot(opened, c, zone, prefs.days_off(p))
    deadline = cl.parse_ts(card.get("deadline")) if card.get("deadline") else None
    why = card.get("urgent")
    if not why and deadline and (deadline <= slot or deadline.astimezone(zone).date() <= now.astimezone(zone).date()):
        why = "today"
    if not why and ":review-submit" in str(card.get("key") or ""):
        why = "blocks"
    if not why and lost_approval(snap, card, opened):
        why = "approval_lost"
    at = opened if why or not c.get("batch") else slot
    return {"due": now >= at, "at": cl.iso(at), "urgent": why}


def label(t):
    """How the board marks a card: why it is urgent, or when it will be asked; nothing once it was asked."""
    import i18n
    if t["urgent"]:
        return i18n.t("board.card_urgent", why=i18n.t("board.card_urgent_" + t["urgent"]))
    if t["due"]:
        return None
    return i18n.t("board.card_ask_at", at=cl.parse_ts(t["at"]).astimezone(cl.zone()).strftime("%m-%d %H:%M"))


def open_ones(snap):
    """[(id, card)] of every open card and question that is not moot."""
    import decide
    rows = [(c["id"], c) for c in (snap.get("cards") or {}).values() if c.get("answer") is None]
    rows += [(d["key"], d) for d in (snap.get("decisions") or {}).values() if d.get("answer") is None]
    return [(i, c) for i, c in rows if not decide.moot_reason(snap, c)]


def urgent_record(snap, cid, why):
    """The record that makes an open card urgent after the fact, or None when it already is."""
    c = (snap.get("cards") or {}).get(cid) or (snap.get("decisions") or {}).get(cid) or {}
    return ("decide.urgent", {"id": cid, "urgent": why}) if why and not c.get("urgent") else None


def due_line(snap, said, p=None, now=None):
    """(one stream line for the cards that reached their ask time since `said`, or None; the ids due now)."""
    due = {cid: t for cid, c in open_ones(snap) for t in [timing(snap, c, p, now)] if t["due"]}
    new = sorted(set(due) - set(said))
    if not new:
        return None, sorted(due)
    names = ", ".join(f"{x} (urgent: {due[x]['urgent']})" if due[x]["urgent"] else x for x in new)
    return (f"cards due ({len(new)}): {names}: run `foundry decide digest`, relay them to the owner in one message and "
            "send one PushNotification"), sorted(due)
