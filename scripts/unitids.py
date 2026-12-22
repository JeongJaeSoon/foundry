"""New unit ids that no path deny rule matches.

An id becomes a directory (`.foundry-<id>/`), so under a settings deny rule such as `Edit(**/*token*)` an id with that
word makes every write to the unit's scratch dir refused. The rules are read, never written, from every settings file a
lead can run under; a word a rule matches is left out of a derived id, and an explicit id holding one is refused.
Only creation asks here: a unit that already exists keeps its id."""

import fnmatch
import glob
import hashlib
import json
import os
import re
import sys

import foundrylib as cl

RULE_RE = re.compile(r"(?:Read|Edit|Write|MultiEdit|NotebookEdit)\((.+)\)")
WILD_RE = re.compile(r"[*?\[]")


def tag(text):
    return hashlib.sha1(str(text).encode()).hexdigest()[:8]


def _managed_files():
    p = os.environ.get("FOUNDRY_MANAGED_SETTINGS") or (
        "/Library/Application Support/ClaudeCode/managed-settings.json" if sys.platform == "darwin"
        else "/etc/claude-code/managed-settings.json")
    return [p, *sorted(glob.glob(os.path.join(os.path.dirname(p), "managed-settings.d", "*.json")))]


def _denies(settings):
    perms = settings.get("permissions") if isinstance(settings, dict) else None
    deny = perms.get("deny") if isinstance(perms, dict) else None
    return [r for r in deny if isinstance(r, str)] if isinstance(deny, list) else []


def _name_glob(rule):
    """The glob a rule puts on a directory name at the top of a worktree, or None when it names no such directory: a
    fixed name, a deeper or absolute path, or a file inside a matching directory only."""
    m = RULE_RE.fullmatch(rule.strip())
    if not m or m.group(1).startswith(("//", "~")):
        return None
    parts = re.sub(r"^\./", "", m.group(1)).strip("/").split("/")
    while parts and parts[0] == "**":
        parts.pop(0)
    if not parts or not WILD_RE.search(parts[0]) or any(p not in ("*", "**") for p in parts[1:]):
        return None
    return parts[0]


def deny_rules():
    """[(glob, rule)] from the user, managed, lead and registered repos' settings. All repos count, not only the
    unit's: an intake unit gets its repo after its id. A missing or unreadable file adds nothing."""
    import launcher
    user = launcher.current_config_dir() or os.path.expanduser("~/.claude")
    dirs = [user] + [os.path.join(os.path.expanduser(r["path"]), ".claude") for r in launcher.load_repos().values()
                     if isinstance(r, dict) and r.get("path")]
    files = _managed_files() + [os.path.join(d, n) for d in dirs for n in ("settings.json", "settings.local.json")]
    found = _denies(cl.load_config().get("extra_settings"))
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                found += _denies(json.load(fh))
        except (OSError, ValueError):
            continue
    return [(g, r) for r in dict.fromkeys(found) for g in [_name_glob(r)] if g]


def _hit(uid, rules):
    """The first rule that matches the unit's directory names because of the id, else None."""
    def match(g, x):
        return any(fnmatch.fnmatchcase(n.lower(), g.lower()) for n in (f".foundry-{x}", x))
    return next((r for g, r in rules if match(g, uid) and not match(g, "x")), None)


def clean(uid, rules=None):
    """uid itself when no rule matches it, else uid without the words that make one match."""
    rules = deny_rules() if rules is None else rules
    if not _hit(uid, rules):
        return uid
    kept = []
    for w in re.split(r"[-_.]+", uid):
        if w and not _hit("-".join([*kept, w]), rules):
            kept.append(w)
    return "-".join(kept) or "unit"


def refusal(uid):
    """None for an id a new unit may take, else why not and which id to use."""
    rules = deny_rules()
    rule = _hit(uid, rules)
    if not rule:
        return None
    return (f"unit id {uid!r} matches the settings deny rule {rule}: every write to its scratch dir .foundry-{uid}/ "
            f"would be refused. Use another id, e.g. {clean(uid, rules)!r}")
