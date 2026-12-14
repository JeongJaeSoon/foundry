"""Refuse an outward write whose body carries PII-mask tokens.

An MCP gateway may mask personal data on reads (`<PERSON>`, `<ORGANIZATION>`, ...). A description or comment rebuilt
from such a read would write the tokens back over the real text, so the write is refused and composed again from the
source text the session holds."""

import json
import re
import shlex

ENTITIES = ("PERSON", "ORGANIZATION", "EMAIL_ADDRESS", "PHONE_NUMBER", "LOCATION", "IP_ADDRESS", "CREDIT_CARD",
            "IBAN_CODE", "US_SSN", "US_PASSPORT", "US_DRIVER_LICENSE", "US_BANK_NUMBER", "NRP", "DATE_TIME",
            "MEDICAL_LICENSE", "CRYPTO", "URL", "ADDRESS", "JP_MY_NUMBER", "JP_PHONE_NUMBER", "JP_ADDRESS")
# &lt;/&gt; and </>: the same token after HTML escaping or JSON encoding.
MASK_RE = re.compile(r"(?:<|&lt;|\\u003c)(" + "|".join(ENTITIES) + r")(?:_\d+)?(?:>|&gt;|\\u003e)")

# Tracker writes that store a body over or beside the real one. Slack is left out: a message is never rewritten
# over stored text, and digests quote masked tracker titles the sender cannot unmask.
WRITE_TOOL_RE = re.compile(
    r"^mcp__.+__(addOrEditJiraIssueComment|editJiraIssue|createJiraIssue|createConfluenceContent|"
    r"updateConfluenceContent|createConfluenceComment|updateConfluenceComment)$")
GH_WRITE = {("issue", "comment"), ("pr", "comment"), ("issue", "edit"), ("pr", "edit"), ("issue", "create"),
            ("pr", "create"), ("pr", "review")}


def tokens(text):
    """The distinct mask tokens in text, in first-seen order."""
    seen = []
    for m in MASK_RE.finditer(text or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def _gh_bodies(cmd):
    """The body texts a `gh issue|pr comment|edit|create|review` command would send (inline or from a file)."""
    try:
        argv = shlex.split(cmd)
    except ValueError:
        return []
    if len(argv) < 3 or argv[0] != "gh" or (argv[1], argv[2]) not in GH_WRITE:
        return []
    out = []
    for i, a in enumerate(argv):
        val = argv[i + 1] if i + 1 < len(argv) else None
        if a in ("--body", "-b", "--title", "-t") and val is not None:
            out.append(val)
        elif a.startswith("--body="):
            out.append(a.split("=", 1)[1])
        elif a in ("--body-file", "-F") and val and val != "-":
            try:
                with open(val, encoding="utf-8") as f:
                    out.append(f.read())
            except OSError:
                pass
    return out


def decision(tool, ti):
    """A refusal reason when this call would write mask tokens outward, else None."""
    if WRITE_TOOL_RE.match(tool or ""):
        found = tokens(json.dumps(ti, ensure_ascii=False))
    elif tool == "Bash":
        found = tokens("\n".join(_gh_bodies((ti or {}).get("command") or "")))
    else:
        return None
    if not found:
        return None
    names = ", ".join(f"<{t}>" for t in found)
    return (f"This write carries PII-mask tokens ({names}): text read through a masking MCP has the real values "
            "replaced, and writing it back would overwrite them. Compose the body from the source text you hold "
            "(your own draft, the repo, the owner's words), not from a masked read, then write again.")
