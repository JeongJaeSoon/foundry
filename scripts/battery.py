"""The battery stop: work goes on when the power cord is out, and stops below prefs `battery.stop_pct`.

On battery and under stop_pct nothing new is launched or resumed. A running lead is told (pre_tool_use) to finish the
step it is in and register a `battery` wait; the sessions stream then parks it like any other waiting lead. The stop
ends on AC power or at `battery.resume_pct`, and the parked leads are resumed. The owner hears of a stop once.

While leads run and there is no stop, `caffeinate -i` keeps the Mac from idling to sleep (no sudo; a closed lid still
sleeps). It is tied to the stream's pid, so it never outlives the stream.

FOUNDRY_BATTERY_FAKE (JSON {"pct", "ac"}, or {} for a machine with no battery) replaces the reading in tests.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import foundrylib as cl  # noqa: E402
import roles  # noqa: E402

STATE = {"battery": {"hold": False, "pct": None, "ac": None, "since": None}}
KIND = "battery"
WID = "battery"
WAKE_IID = "bat-"
REMIND_MIN = 5  # a running lead hears about the stop again after this long
SAID = "battery-said.json"
MERGE_RE = re.compile(r"^\s*gh\s+pr\s+merge\b")


def _op_battery(s, r, ts):
    old = s.get("battery") or {}
    hold = bool(r.get("hold"))
    s["battery"] = {"hold": hold, "pct": r.get("pct"), "ac": r.get("ac"),
                    "since": old.get("since") if hold and old.get("hold") else ts if hold else None}


OPS = {"battery": _op_battery}


def conf(p=None):
    if p is None:
        import prefs
        p = prefs.load()
    return p.get("battery") or {}


def read():
    """{"pct": int, "ac": bool}, or None when there is no battery or it cannot be read."""
    fake = os.environ.get("FOUNDRY_BATTERY_FAKE")
    if fake:
        return json.loads(fake) or None
    if sys.platform != "darwin":
        return None
    try:
        r = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    pct = re.search(r"\b(\d{1,3})%", r.stdout)
    src = re.search(r"drawing from '([^']+)'", r.stdout)
    if r.returncode or not pct or not src:
        return None
    return {"pct": int(pct.group(1)), "ac": src.group(1) != "Battery Power"}


def evaluate(held, reading, c):
    """Whether the stop holds now. An unreadable battery keeps what held before: one failed read lifts nothing."""
    if not c.get("enabled"):
        return False
    if not reading:
        return bool(held)
    if reading["ac"]:
        return False
    return reading["pct"] < (c["resume_pct"] if held else c["stop_pct"])


def holds(snap):
    """The recorded stop (what the board shows and `foundry next` follows)."""
    return bool((snap.get("battery") or {}).get("hold"))


def held_reason(snap, p=None):
    """Why no session may start now, or None. A recorded stop is measured again, so a launch by hand right after the
    cord goes in is not refused on an old reading."""
    if not holds(snap):
        return None
    c, now = conf(p), read()
    if not evaluate(True, now, c):
        return None
    pct = (now or snap["battery"]).get("pct")
    return f"battery stop: {pct}% on battery; launches go on again on AC power or at {c['resume_pct']}%"


def busy(snap, uid):
    """What makes stopping this unit's lead unsafe now, or None: an Argo lock (a prod merge whose sync is not verified
    yet), a check it is watching, or hands still running."""
    import graph
    u = snap["units"].get(uid) or {}
    locks = [n for n in graph.held_by(snap, uid) if n.startswith("argo:")]
    if locks:
        return f"it holds {', '.join(locks)}: verify that deploy and release the lock first"
    mon = u.get("monitor_wait") or {}
    until = cl.parse_ts(mon.get("until")) if mon.get("until") else None
    if until and until > cl.now():
        return f"it is watching {mon.get('what')} until {mon['until']}: let that check end first"
    sid = (snap["sessions"].get(u.get("session") or "") or {}).get("session_id")
    hands = [a.get("name") or a["agent_id"] for a in (snap.get("agents") or {}).values()
             if sid and a.get("session") == sid and a.get("status") == "running"]
    if hands:
        return f"its hands are still running ({', '.join(hands[:3])}): wait for them or TaskStop them first"
    return None


def wait_problem(uid=None):
    """Why a `battery` wait may not be registered, or None."""
    snap = cl.load()
    if not holds(snap):
        return "--kind battery is only for a battery stop, and none holds now"
    why = busy(snap, uid) if uid else None
    return f"not a safe point to stop {uid}: {why}" if why else None


def waits_on(u):
    return any(w.get("kind") == KIND for w in u.get("waits") or [])


def release_records(snap):
    """The stop ended: every unit that stopped for it loses that wait and gets the inbox line that resumes its lead."""
    recs = []
    for u in snap["units"].values():
        if waits_on(u) and u.get("status") not in ("done", "cancelled"):
            recs.append(("wait.clear", {"id": u["id"], "wid": WID}))
            recs.append(("inbox.add", {"id": u["id"], "iid": cl.new_id("bat", u["id"]), "from": "foundry",
                                       "text": "[foundry] the battery stop is over: set the unit's real status and "
                                               "go on from your last checkpoint."}))
    return recs


def cycle(p):
    """(records, stream lines) of one measurement; the owner is told once, when a stop begins."""
    c, snap = conf(p), cl.load()
    old, reading = snap.get("battery") or {}, read()
    was, hold = holds(snap), evaluate(holds(snap), reading, c)
    if hold == was and (not reading or not hold or reading["pct"] == old.get("pct")):
        return [], []
    now = reading or {"pct": old.get("pct"), "ac": old.get("ac")}
    recs = [("battery", {"hold": hold, "pct": now["pct"], "ac": now["ac"]})]
    if hold == was:
        return recs, []
    if not hold:
        return recs + release_records(snap), [f"battery stop over ({now['pct']}%): launches and parked leads go on"]
    if cl.load_config().get("notify"):
        import i18n
        cl.desktop_notify("foundry", i18n.t("board.battery_notice", pct=now["pct"], resume=c["resume_pct"]))
    return recs, [f"battery stop ({now['pct']}%): no launches, running leads park at a safe point; the owner was told"]


# ---------- keep awake ----------

_AWAKE = {"proc": None}


def wants_awake(snap, p):
    """Leads are working (or watching a check) and nothing told them to stop."""
    c = conf(p)
    if not c.get("keep_awake") or holds(snap):
        return False
    now = cl.now()
    for x in (snap.get("sessions") or {}).values():
        if not cl.session_live(x):
            continue
        u = snap["units"].get(x.get("unit") or "") or {}
        until = cl.parse_ts((u.get("monitor_wait") or {}).get("until") or "")
        if x.get("state") != "idle" or (until and until > now):
            return True
    return False


def keep_awake(snap, p):
    """Start or stop the one `caffeinate` of this stream process. Returns whether it runs."""
    proc = _AWAKE["proc"]
    alive = proc is not None and proc.poll() is None
    want = wants_awake(snap, p)
    if want and not alive:
        cmd = shlex.split(os.environ.get("FOUNDRY_CAFFEINATE") or shutil.which("caffeinate") or "")
        if not cmd:
            return False
        try:
            _AWAKE["proc"] = subprocess.Popen([*cmd, "-i", "-w", str(os.getpid())], stdin=subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return False
        return True
    if alive and not want:
        proc.terminate()
        proc.wait(timeout=5)
        _AWAKE["proc"] = None
    return want and alive


# ---------- hook and board ----------

def pre_tool_use(inp, snap, ctx):
    """While the stop holds: a lead starts no hand and no merge, and hears every REMIND_MIN how to stop."""
    uid = ctx.get("unit")
    if ctx.get("caller") not in (roles.LEAD, roles.BOSS) or not uid or not holds(snap):
        return None
    if waits_on(snap["units"].get(uid) or {}):
        return None
    how = (f"finish the step you are in (a merge, apply or deploy check runs to its end), record a checkpoint, then "
           f"`foundry wait add {uid} --kind battery` and end your turn: foundry parks this session and resumes it on "
           "power")
    pct = (snap.get("battery") or {}).get("pct")
    if ctx.get("tool") in ("Agent", "Task"):
        return f"battery stop ({pct}%): no new hands; {how}"
    if ctx.get("tool") == "Bash" and MERGE_RE.match(str((ctx.get("input") or {}).get("command") or "")):
        return f"battery stop ({pct}%): no new merge; {how}"
    now = cl.now()
    try:
        with open(cl.path(SAID)) as f:
            said = json.load(f)
    except (OSError, ValueError):
        said = {}
    last = cl.parse_ts(said.get(uid)) if said.get(uid) else None
    if last and (now - last).total_seconds() < REMIND_MIN * 60:
        return None
    cl.write_atomic(cl.path(SAID), json.dumps({**said, uid: cl.iso(now)}))
    return "warn", f"[foundry] battery stop ({pct}%): {how}."


def board(snap, m):
    import prefs
    import i18n
    c, b = conf(prefs.load()), snap.get("battery") or {}
    m["battery"] = {"hold": holds(snap), "pct": b.get("pct"), "since": b.get("since"), "resume_pct": c.get("resume_pct"),
                    "text": i18n.t("board.battery_stop", pct=b.get("pct"), resume=c.get("resume_pct"))
                    if holds(snap) else None}
