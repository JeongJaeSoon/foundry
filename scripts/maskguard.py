"""Refuse a tracker write whose body carries PII-mask tokens.

An MCP gateway may mask personal data on reads (`<PERSON>`, `<ORGANIZATION>`, ...). A description or comment rebuilt
from such a read would write the tokens back over the real text, so the write is refused and composed again from the
source text the session holds."""

import json
import re

ENTITIES = ("PERSON", "ORGANIZATION", "EMAIL_ADDRESS", "PHONE_NUMBER", "LOCATION", "IP_ADDRESS", "CREDIT_CARD",
            "IBAN_CODE", "US_SSN", "US_PASSPORT", "US_DRIVER_LICENSE", "US_BANK_NUMBER", "NRP", "DATE_TIME",
            "MEDICAL_LICENSE", "CRYPTO", "URL", "ADDRESS", "JP_MY_NUMBER", "JP_PHONE_NUMBER", "JP_ADDRESS")
# &lt;/&gt; and </>: the same token after HTML escaping or JSON encoding.
MASK_RE = re.compile(r"(?:<|&lt;|\\u003c)(" + "|".join(ENTITIES) + r")(?:_\d+)?(?:>|&gt;|\\u003e)")

# Only the tools whose reads are masked. Slack is left out: a message is never rewritten over stored text, and
# digests quote masked tracker titles the sender cannot unmask. `gh` reads are not masked, so its writes are not checked.
WRITE_TOOL_RE = re.compile(
    r"^mcp__.+__(addOrEditJiraIssueComment|editJiraIssue|createJiraIssue|createConfluenceContent|"
    r"updateConfluenceContent|createConfluenceComment|updateConfluenceComment)$")


def tokens(text):
    """The distinct mask tokens in text, in first-seen order."""
    seen = []
    for m in MASK_RE.finditer(text or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def decision(tool, ti):
    """A refusal reason when this Jira/Confluence write carries mask tokens, else None."""
    if not WRITE_TOOL_RE.match(tool or ""):
        return None
    found = tokens(json.dumps(ti, ensure_ascii=False))
    if not found:
        return None
    names = ", ".join(f"<{t}>" for t in found)
    return (f"This write carries PII-mask tokens ({names}): text read through a masking MCP has the real values "
            "replaced, and writing it back would overwrite them. Compose the body from the source text you hold "
            "(your own draft, the repo, the owner's words), not from a masked read, then write again.")
