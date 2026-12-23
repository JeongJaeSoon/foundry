"""The Slack outbox: what a lead wants sent, filed as data instead of prose in a report.

A lead files `foundry outbox add <unit> --channel C… --thread 1731…123 --kind review-ask --text "…"`; the item
wakes the foreman (event kind `outbox`), who hands `foundry outbox list` to the dispatcher. The dispatcher sends
through the slack-post rules and the send ledger hook, then closes the item with `outbox done|failed`.
Only the dispatcher sends; filing an item never sends anything.
"""

import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402

STATE = {"outbox": {}, "unsent_sends": {}}
KINDS = ("review-ask", "review-remind", "message", "report")
CHANNEL_RE = re.compile(r"^[CDG][A-Z0-9]{8,}$")
THREAD_RE = re.compile(r"^\d{10}\.\d{6}$")
KEEP = 300
# The owner's review-ask layout, line breaks included (never fold them into one line). One PR: the mention, a blank
# line, the ask, one parenthetical line of what changed, the PR link. Several PRs: the mention, a blank line, the ask,
# a blank line, one `<what it does> : <PR link>` line per PR (no bullets, no parentheses). Every PR link shows the full
# https URL and is wrapped as <url|url> so it links and cannot swallow the next line (owner 2026-12-01). The Slack hook appends the
# footer after a blank line, so the text never carries it.
PR_LINK = "<https://github.com/<owner>/<repo>/pull/<n>|https://github.com/<owner>/<repo>/pull/<n>>"
REVIEW_ASK_LAYOUT = ("<@reviewer>\n\n<ask in one line>\n(<what changed, one line>)\n" + PR_LINK + "; several PRs: "
                     "<@reviewer>\n\n<ask in one line>\n\n<what it does> : " + PR_LINK + "\n<what it does> : " + PR_LINK
                     + ", no bullets or parentheses; keep every line break")


def _op_add(s, r, ts):
    if r["oid"] in s["outbox"]:
        return
    s["outbox"][r["oid"]] = {k: r.get(k) for k in ("oid", "unit", "channel", "thread", "kind", "text", "prs", "to", "rid",
                                                                 "replies", "send_at")} | {
        "state": "pending", "ts": ts, "closed": None, "sent_ts": None, "error": None}
    s["events"].append({"eid": f"ev-{r['oid']}", "unit": r.get("unit"), "wid": None, "kind": "outbox", "ref": r["oid"],
                        "summary": f"Slack {r.get('kind')} to {r.get('channel')}"
                                   f"{' thread ' + r['thread'] if r.get('thread') else ''}: {(r.get('text') or '')[:200]}",
                        "ts": ts, "consumed": None})
    done = [k for k, v in s["outbox"].items() if v["state"] != "pending"]
    for k in done[:max(0, len(s["outbox"]) - KEEP)]:
        s["outbox"].pop(k, None)


def _op_close(state):
    def red(s, r, ts):
        o = s["outbox"].get(r.get("oid"))
        if o and o["state"] == "pending":
            got = r.get("sent_ts")
            # A scheduled send closes with Slack's scheduled-message id, not a message ts: it is no thread parent
            # and the message is not out yet (outbox posted records the real ts once it is).
            real = got if got and THREAD_RE.match(str(got)) else None
            o.update({"state": state, "closed": ts, "sent_ts": real, "error": r.get("error"),
                      "scheduled_id": None if real else got, "post_at": r.get("post_at")})
            if real and r.get("react"):
                o["react"] = True
    return red


def _op_posted(s, r, ts):
    o = s["outbox"].get(r.get("oid"))
    if o and o["state"] == "sent":
        o.update({"sent_ts": r.get("sent_ts"), "posted": ts})
        if r.get("react"):
            o["react"] = True


def _op_reacted(s, r, ts):
    for o in s["outbox"].values():
        if o.get("channel") == r.get("channel") and o.get("sent_ts") == r.get("sent_ts"):
            o["reacted"] = {"ts": ts, "emoji": r.get("emoji") or [], "gone": bool(r.get("gone"))}


def _op_unsent(s, r, ts):
    if not r.get("oid"):  # a send with no outbox item: kept under its scheduled-message id, for the undo
        kept = s.setdefault("unsent_sends", {})
        kept[r["scheduled_id"]] = {"ts": ts, "by": r.get("by"), "quote": r.get("quote"), "sends": r.get("sends") or []}
        for k in list(kept)[:max(0, len(kept) - KEEP)]:
            kept.pop(k)
        return
    o = s["outbox"].get(r["oid"])
    if o and o["state"] == "sent":
        o.update({"state": "unsent", "unsent": ts, "unsent_by": r.get("by"), "unsent_quote": r.get("quote"),
                  "unsent_sends": r.get("sends") or []})


def _op_unsent_undone(s, r, ts):
    if not r.get("oid"):
        s.setdefault("unsent_sends", {}).pop(r["scheduled_id"], None)
        return
    o = s["outbox"].get(r["oid"])
    if o and o["state"] == "unsent":
        o.update({"state": "sent", "unsent_undone": ts, "unsent_undone_by": r.get("by"),
                  "unsent_undone_quote": r.get("quote")})
        for k in ("unsent", "unsent_by", "unsent_quote", "unsent_sends"):
            o.pop(k, None)


OPS = {"outbox.add": _op_add, "outbox.done": _op_close("sent"), "outbox.failed": _op_close("failed"),
       "outbox.dropped": _op_close("dropped"), "outbox.posted": _op_posted, "outbox.unsent": _op_unsent,
       "outbox.unsent.undone": _op_unsent_undone, "outbox.reacted": _op_reacted}

# A send ledger key belongs to an outbox item when it was recorded in the item's channel within this many minutes
# of the item closing, and names the item's PR (the review-ask rule key) or its channel and thread (the message key).
UNSENT_MATCH_MIN = 10


def ledger_keys(snap, o):
    """The Slack send ledger keys an outbox item's send claimed (still blocking a resend)."""
    import slackguard as sg
    closed = cl.parse_ts(o.get("closed"))
    if not closed:
        return []
    prs, who = set(o.get("prs") or []), set(o.get("to") or [])
    head = f"{o.get('channel') or ''}|{o.get('thread') or ''}|"
    out = []
    for k, v in (snap.get("sends") or {}).items():
        t = cl.parse_ts(v.get("ts"))
        if v.get("state") != "sent" or v.get("channel") != o.get("channel") or not t \
                or abs((t - closed).total_seconds()) > UNSENT_MATCH_MIN * 60:
            continue
        if k.startswith(sg.REVIEW_ASK_RULE + "|"):
            _, pr, rcpt, _ = k.split("|", 3)
            if pr in prs and (not who or rcpt in who or not rcpt):
                out.append(k)
        elif k.startswith(head) and (not prs or any(pr in k.split("|")[2].split(",") for pr in prs)):
            out.append(k)
    return sorted(out)


SEND_FIELDS = ("channel", "thread", "kind", "tool", "post_at", "scheduled_id")


def norm_sid(ref):
    """A scheduled-message id as Slack returns it; some items were closed with a `scheduled:` prefix."""
    return str(ref or "").strip().removeprefix("scheduled:")


def _items(snap, ref, state):
    """The outbox items `ref` names in that state: one by its oid, or every one a scheduled message carried."""
    return [o for o in (snap.get("outbox") or {}).values() if o["state"] == state
            and (o["oid"] == ref or (o.get("scheduled_id") and norm_sid(o["scheduled_id"]) == norm_sid(ref)))]


def unsent(ref, by, quote):
    """The owner deleted a send in Slack (a scheduled message before it posted, or a posted one): its items stop
    counting as asked (review reminders, the review-ask history) and its ledger keys are released, so the same ask
    may go again. `ref` is an outbox id, or the scheduled-message id Slack returned: a message scheduled directly has
    no outbox item, and one scheduled message may carry several. The owner's act only: by the owner, or the foreman
    with the owner's exact words. Each record keeps the sends it released, for `unsent --undo`."""
    def step(snap):
        items = _items(snap, ref, "sent")
        sends = snap.get("sends") or {}
        claimed, recs = set(), []
        for o in items:
            keys = [k for k in ledger_keys(snap, o) if k not in claimed]
            claimed |= set(keys)
            recs.append(("outbox.unsent", {"oid": o["oid"], "by": by, "quote": quote,
                                           "sends": [{**sends[k], "key": k} for k in keys]}))
        direct = [k for k, v in sorted(sends.items()) if k not in claimed and v.get("state") == "sent"
                  and v.get("scheduled_id") and norm_sid(v["scheduled_id"]) == norm_sid(ref)]
        if direct:
            recs.append(("outbox.unsent", {"scheduled_id": norm_sid(ref), "by": by, "quote": quote,
                                           "sends": [{**sends[k], "key": k} for k in direct]}))
        if not recs:
            return (1, {"error": f"no sent outbox item or scheduled message {ref}: give the outbox id, or the "
                                 "scheduled-message id Slack returned"}), []
        keys = sorted(claimed) + direct
        recs += [("send.record", {**{f: sends[k].get(f) for f in SEND_FIELDS}, "key": k, "state": "released"})
                 for k in keys]
        out = {"unsent": ref, "released_keys": len(keys)}
        return (0, out | ({"items": [o["oid"] for o in items]} if [o["oid"] for o in items] != [ref] else {})), recs

    return cl.transact(step)[0]


def undo_unsent(ref, by, quote):
    """The message turned out to be in Slack after all: its items count as sent again and the ledger keys `unsent`
    released block a resend again, from the time of the first send. A key a newer send holds by now is left alone."""
    def step(snap):
        items = _items(snap, ref, "unsent")
        kept = (snap.get("unsent_sends") or {}).get(norm_sid(ref))
        if not items and not kept:
            return (1, {"error": f"nothing marked unsent under {ref}"}), []
        recs = [("outbox.unsent.undone", {"oid": o["oid"], "by": by, "quote": quote}) for o in items]
        if kept:
            recs.append(("outbox.unsent.undone", {"scheduled_id": norm_sid(ref), "by": by, "quote": quote}))
        now = snap.get("sends") or {}
        back = [x for o in items for x in o.get("unsent_sends") or []] + ((kept or {}).get("sends") or [])
        back = [x for x in back if (now.get(x["key"]) or {}).get("state") in (None, "released")]
        recs += [("send.record", {**{f: x.get(f) for f in SEND_FIELDS}, "key": x["key"], "state": "sent",
                                  "at": x.get("ts")}) for x in back]
        return (0, {"undone": ref, "items": [o["oid"] for o in items], "restored_keys": len(back)}), recs

    return cl.transact(step)[0]


def posted_at(o):
    """When a sent item reached Slack: its post_at for a scheduled send, else when it was closed; None while a
    scheduled send has no real message ts yet (pending) or the item never went."""
    if o.get("state") != "sent" or not (o.get("sent_ts") and THREAD_RE.match(str(o["sent_ts"]))):
        return None
    return cl.parse_ts(o.get("post_at")) or cl.parse_ts(o.get("closed"))


def scheduled_pending(o):
    """A sent item that closed with a scheduled id and no real ts recorded yet."""
    return o.get("state") == "sent" and not posted_at(o) and bool(o.get("scheduled_id") or o.get("sent_ts"))


def pr_outcomes(snap):
    """{ref in lower case: merged | closed | None (open)} from the units' PR records. A PR two units record is merged
    when either says so, and closed only when no record still has it open."""
    seen = {}
    for u in snap["units"].values():
        for pr in u.get("prs") or []:
            st = "MERGED" if pr.get("merged") else str(pr.get("state") or "OPEN").upper()
            seen.setdefault(f"{pr.get('repo')}#{pr.get('number')}".lower(), set()).add(st)
    return {ref: "merged" if "MERGED" in sts else "closed" if sts == {"CLOSED"} else None for ref, sts in seen.items()}


def reactions(snap, p=None):
    """Review-ask messages that are due their one reaction (prefs `review.settled_emoji`): every PR the message asks
    about is merged or closed. The unit is the Slack message, not the item: a batch closes several items with one ts.
    Left out: a message the owner deleted (unsent), one already reacted to or gone, and one sent before foundry
    marked its sends for this (`react`)."""
    import prefs
    names = {k: str(v or "").strip().strip(":") for k, v in (p or prefs.load())["review"]["settled_emoji"].items()}
    if not any(names.values()):
        return []
    msgs = {}
    for o in snap["outbox"].values():
        if o.get("sent_ts"):
            msgs.setdefault((o.get("channel"), o["sent_ts"]), []).append(o)
    known, out = pr_outcomes(snap), []
    for (channel, ts), items in msgs.items():
        asks = [o for o in items if o.get("kind") == "review-ask"]
        if not any(o.get("react") for o in asks) or any(o["state"] != "sent" or o.get("reacted") for o in items):
            continue
        prs = sorted({ref for o in asks for ref in o.get("prs") or []})
        got = {known.get(ref.lower()) for ref in prs}
        emoji = [names[k] for k in ("merged", "closed") if k in got and names.get(k)]
        if None not in got and emoji:
            out.append({"oid": asks[0]["oid"], "channel_id": channel, "message_ts": ts, "emoji": emoji, "prs": prs})
    return out


def reacted(oid, gone=False):
    """Record the reaction on the message `oid` went out in, once; `gone`: Slack no longer has the message."""
    def step(snap):
        o = snap["outbox"].get(oid) or {}
        x = next((x for x in reactions(snap) if o.get("sent_ts") and (x["channel_id"], x["message_ts"]) ==
                  (o.get("channel"), o["sent_ts"])), None)
        if not x:
            return None, []
        emoji = [] if gone else x["emoji"]
        return ({"reacted": oid, "emoji": emoji, "gone": gone},
                [("outbox.reacted", {"channel": x["channel_id"], "sent_ts": x["message_ts"], "emoji": emoji,
                                     "gone": gone})])

    return cl.transact(step)[0]


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def fail(msg):
    print(msg, file=sys.stderr)
    return 2


def record(unit, channel, thread, kind, text, prs=(), to=(), rid=None, send_at=None, replies=None):
    """The outbox.add record (its oid is a hash of unit, channel, thread and text, so a repeat is the same item)."""
    oid = "ob-" + hashlib.sha1("|".join([unit or rid or "", channel, thread or "", " ".join(text.split())]).encode()
                               ).hexdigest()[:10]
    rec = {"oid": oid, "unit": unit, "channel": channel, "thread": thread or None, "kind": kind, "text": text,
           "prs": list(prs) or cl.norm_pr(text), "to": list(to)}
    return rec | {k: v for k, v in (("rid", rid), ("send_at", send_at), ("replies", list(replies or []) or None)) if v}


def approval_refusal(snap, kind, rid):
    """Why a report item may not be filed: a report (or anything carrying a report id) goes out only after the owner
    approved that draft (`report.decided` approved)."""
    if kind != "report" and not rid:
        return None
    x = (snap.get("reports") or {}).get(rid) if rid else None
    if not x or x.get("state") != "approved":
        return (f"report {rid or '(none)'} has no owner approval: a report is filed only by the owner's answer on its "
                "draft card (`foundry report daily --draft`), never directly")
    return None


def due(o, now=None):
    t = cl.parse_ts(o.get("send_at"))
    return not t or t <= (now or cl.now())


def add(unit, channel, thread, kind, text, prs=(), to=(), rid=None, send_at=None, replies=None):
    """(status, item): 'queued' or 'exists' (same unit, channel, thread and text). Raises ValueError when malformed.
    unit is None only for a report item, which needs its approved draft (rid)."""
    if not CHANNEL_RE.match(channel or ""):
        raise ValueError(f"--channel must be a Slack channel ID (C…/G…/D…), not {channel!r}: look it up, never a name")
    if thread and not THREAD_RE.match(thread):
        raise ValueError(f"--thread must be a message ts like 1731900000.123456, not {thread!r}")
    if kind not in KINDS:
        raise ValueError(f"--kind must be one of {KINDS}")
    if not (text or "").strip():
        raise ValueError("--text is the message to send")
    if unit is None and not rid:
        raise ValueError("an outbox item belongs to a unit")
    rec = record(unit, channel, thread, kind, text, prs, to, rid, send_at, replies)
    if kind == "review-ask":
        import gitpolicy
        snap = cl.load()
        for ref in rec.get("prs") or []:
            why = gitpolicy.bump_review_refusal(snap, unit, ref)
            if why:
                raise ValueError(why.removeprefix("refused: "))
    oid = rec["oid"]

    def decide(snap):
        if unit is not None and unit not in snap["units"]:
            raise ValueError(cl.unknown_unit(unit, snap))
        why = approval_refusal(snap, kind, rid)
        if why:
            raise ValueError(why)
        if oid in snap["outbox"]:
            return ("exists", snap["outbox"][oid]), []
        return ("queued", rec), [("outbox.add", rec)]

    return cl.transact(decide)[0]


def broadcast_allowed(snap, o, now=None):
    """The owner allowed this thread reply to broadcast once (`foundry send allow-broadcast`)."""
    import slackguard
    return bool(o.get("thread")) and bool(slackguard.broadcast_override(
        {"channel_id": o.get("channel"), "thread_ts": o.get("thread")}, snap.get("send_overrides") or [], now or cl.now()))


def batches(snap, now=None, p=None):
    """Pending review asks grouped per reviewer (`to`), each with whether it is due and how to send it:
    due at `review.batch_min` asks or when the oldest waited `review.batch_wait_min`; inside the Slack quiet
    window a due batch is scheduled for the window's end, as one message."""
    import prefs
    p = p or prefs.load()
    now = now or cl.now()
    rv = p["review"]
    groups = {}
    for o in snap["outbox"].values():
        if o["state"] == "pending" and o["kind"] == "review-ask":
            groups.setdefault((o.get("channel"), tuple(sorted(o.get("to") or []))), []).append(o)
    out = []
    for (channel, to), items in sorted(groups.items(), key=lambda kv: min(o["ts"] for o in kv[1])):
        oldest = min(cl.parse_ts(o["ts"]) for o in items)
        age = int((now - oldest).total_seconds() // 60)
        due = len(items) >= rv["batch_min"] or age >= rv["batch_wait_min"]
        quiet = prefs.in_window(now, p["slack_quiet"], prefs.tz(p))
        when = (prefs.window_end(now, p["slack_quiet"], prefs.tz(p)).isoformat(timespec="minutes") if quiet else "now")
        threads = sorted({o["thread"] for o in items if o.get("thread")})
        bc = len(items) == 1 and broadcast_allowed(snap, items[0], now)
        out.append({"to": list(to), "channel": channel, "oids": [o["oid"] for o in items],
                    "prs": sorted({x for o in items for x in o.get("prs") or []}), "count": len(items),
                    "oldest_min": age, "due": due, "send": (("schedule " + when) if quiet else "now") if due else "hold",
                    "thread": threads[0] if len(threads) == 1 and len(items) == 1 else None,
                    "how": ("one message for every PR in the batch, laid out as " + REVIEW_ASK_LAYOUT + "; in an "
                            "existing request thread reply with reply_broadcast " + ("true (the owner allowed it once)"
                                                                                    if bc else "false")
                            + "; close every oid with the one ts")})
    return out


def cmd_outbox(a):
    if a.sub == "batches":
        return emit(batches(cl.load())) or 0
    if a.sub == "reactions":
        return emit(reactions(cl.load())) or 0
    if a.sub == "reacted":
        res = reacted(a.oid, a.gone)
        return (emit(res) or 0) if res else fail(f"no reaction is due on the message of {a.oid}")
    if a.sub == "add":
        try:
            if a.text_file:
                import decide
                a.text = decide.read_text(a.text_file, "--text-file")
            status, item = add(a.unit, a.channel, a.thread, a.kind, a.text, a.pr, a.to)
        except ValueError as e:
            return fail(f"refused: {e}")
        return emit({"status": status, "oid": item["oid"],
                     "note": "Filed for the dispatcher; do not send it yourself or repeat it in your report."}) or 0
    snap = cl.load()
    if a.sub == "list":
        items = [o | ({"due": due(o)} if o.get("send_at") else {})
                 | ({"broadcast": True} if o["state"] == "pending" and broadcast_allowed(snap, o) else {})
                 for o in snap["outbox"].values() if a.all or o["state"] == "pending"]
        return emit(sorted(items, key=lambda o: o["ts"])) or 0
    if a.sub == "unsent":
        import graph
        by, err = graph.check_by(a.by, "marking a Slack send as deleted")
        quote = (a.quote or "").strip()
        if err:
            return fail(err)
        if not quote or not (by == "owner" or cl.relay_quote(by, quote)):
            return fail("refused: only the owner marks a send as deleted (it lets the same ask go again) or takes that "
                        "back: --by owner, or the foreman with --quote \"<the owner's exact words>\"; --quote is required")
        rc, out = (undo_unsent if a.undo else unsent)(a.oid, by, quote)
        return (emit(out) or 0) if rc == 0 else fail(out["error"])
    o = snap["outbox"].get(a.oid)
    if a.sub == "posted":
        if not o or not scheduled_pending(o):
            return fail(f"no scheduled outbox item {a.oid} waiting for its posted ts")
        if not THREAD_RE.match(a.ts or ""):
            return fail("refused: --ts is the posted message's ts, like 1795061530.355009")
        cl.append("outbox.posted", oid=a.oid, sent_ts=a.ts, react=True)
        return emit({"posted": a.oid, "ts": a.ts}) or 0
    if not o or o["state"] != "pending":
        return fail(f"no pending outbox item {a.oid}")
    if a.sub == "done":
        post = None
        if a.post_at:
            t = cl.parse_ts(a.post_at)
            if t is None and str(a.post_at).replace(".", "", 1).isdigit():
                import datetime as dt
                t = dt.datetime.fromtimestamp(float(a.post_at), cl.zone())
            if t is None:
                return fail("refused: --post-at is the schedule's post_at (unix seconds or ISO time)")
            post = t.isoformat()
        cl.append("outbox.done", oid=a.oid, sent_ts=a.ts, react=True, **({"post_at": post} if post else {}))
    elif a.sub == "failed":
        cl.append("outbox.failed", oid=a.oid, error=a.error)
    else:
        cl.append("outbox.dropped", oid=a.oid, error=a.reason)
    return emit({a.sub: a.oid}) or 0


def add_cli(sp):
    s = sp.add_parser("outbox", help="Slack messages a lead wants sent; the dispatcher sends them").add_subparsers(
        dest="sub", required=True)
    ad = s.add_parser("add")
    ad.add_argument("unit")
    ad.add_argument("--channel", required=True, help="Slack channel ID (C…), never a name")
    ad.add_argument("--thread", help="the parent message ts, for a thread reply")
    ad.add_argument("--kind", choices=KINDS, default="message")
    tx = ad.add_mutually_exclusive_group(required=True)
    tx.add_argument("--text", help="one-line text; a multi-line message goes through --text-file")
    tx.add_argument("--text-file", help="the message from a file, line breaks kept (a review ask: REVIEW_ASK_LAYOUT)")
    ad.add_argument("--pr", action="append", default=[], help="owner/repo#n the message is about")
    ad.add_argument("--to", action="append", default=[], help="Slack user ID of a recipient")
    ls = s.add_parser("list")
    ls.add_argument("--all", action="store_true")
    s.add_parser("batches", help="pending review asks per reviewer: due or hold, now or scheduled")
    s.add_parser("reactions", help="sent review asks whose PRs are all merged or closed: the emoji each message gets")
    rd = s.add_parser("reacted", help="the message of this item got its reaction: record it, once")
    rd.add_argument("oid")
    rd.add_argument("--gone", action="store_true", help="Slack no longer has the message: never try it again")
    dn = s.add_parser("done")
    dn.add_argument("oid")
    dn.add_argument("--ts", help="the sent message's ts, or a scheduled send's scheduled-message id")
    dn.add_argument("--post-at", help="a scheduled send's post_at (unix seconds or ISO)")
    po = s.add_parser("posted", help="a scheduled send went out: record its real message ts")
    po.add_argument("oid")
    po.add_argument("--ts", required=True)
    fl = s.add_parser("failed")
    fl.add_argument("oid")
    fl.add_argument("--error", required=True)
    un = s.add_parser("unsent", help="the owner deleted this send in Slack: stop counting it and allow it again")
    un.add_argument("oid", help="the outbox id, or the scheduled-message id Slack returned (a message scheduled "
                                "directly has no outbox id)")
    un.add_argument("--undo", action="store_true", help="the message is in Slack after all: count it as sent again")
    un.add_argument("--by", choices=("owner", "foreman"))
    un.add_argument("--quote", help="the owner's words (required)")
    dr = s.add_parser("drop")
    dr.add_argument("oid")
    dr.add_argument("--reason", required=True)
    for p in s.choices.values():
        p.set_defaults(func=cmd_outbox)


def board(snap, m):
    m["outbox_pending"] = sum(1 for o in (snap.get("outbox") or {}).values() if o["state"] == "pending")
