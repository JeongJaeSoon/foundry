"""A recorded state that makes the foreman stream say most of what it can say (docs/watch-behaviour.md), for compare.py.

`python3 state.py <scripts dir>` writes it into $FOUNDRY_STATE_DIR with that version's own journal writer, and the GitHub
answers into $FAKE_GH_DATA. 2026-11-18 is a Wednesday."""

import json
import os
import sys

HEAD = "a" * 40
R = "example-org/app"
CRONS = [{"name": "scan", "cron": "15 9-19 * * 1-5", "run": "foundry intake scan"},
         {"name": "handover", "cron": "0 8 * * *", "run": "foundry report handover"},
         {"name": "kaizen", "cron": "0 9 * * 1", "run": "foundry report kaizen"}]


def pr(state="OPEN", decision="REVIEW_REQUIRED", ci="SUCCESS", merge="BLOCKED", reviews=(), draft=False, req=("alice",)):
    return {"state": state, "reviewDecision": decision, "headRefOid": HEAD, "headRefName": "b", "title": "T",
            "createdAt": "2026-11-10T00:00:00Z", "isDraft": draft, "mergeStateStatus": merge, "author": {"login": "owner"},
            "reviewRequests": [{"login": x} for x in req],
            "latestReviews": [{"author": {"login": w}, "state": s, "submittedAt": "2026-11-18T00:00:00Z"} for w, s in reviews],
            "statusCheckRollup": [{"__typename": "CheckRun", "name": "test", "status": "COMPLETED" if ci else "IN_PROGRESS",
                                   "conclusion": ci or "", "startedAt": "2026-11-18T00:00:00Z",
                                   "completedAt": "2026-11-18T00:01:00Z"}]}


GH = {f"{R}#1": pr(decision="APPROVED", merge="CLEAN", reviews=[("alice", "APPROVED")]),  # a review wait clears
      f"{R}#2": pr(ci="FAILURE"),  # CI failed, no wait on it
      f"{R}#3": pr(merge="DIRTY"),  # conflicts with its base
      f"{R}#4": pr(),  # asked two days ago, no review: a reminder
      f"{R}#5": pr(),  # asked long ago: an owner card
      f"{R}#6": pr(),  # open, its unit is done: adopt or drop
      f"{R}#7": pr(state="MERGED", decision="APPROVED"),  # merged; no tag holds it
      f"{R}#8": pr(req=()),  # ready with no reviewer
      f"{R}#9": pr(decision="CHANGES_REQUESTED", reviews=[("alice", "CHANGES_REQUESTED")]),
      f"{R}#10": pr(),  # its ask is scheduled in Slack and late
      "api rate_limit": {"resources": {k: {"remaining": 900, "reset": 1795060800} for k in ("core", "graphql")}},
      f"api repos/{R}/tags?per_page=100": [{"name": "v1.0.0"}], f"api repos/{R}/tags?per_page=1": [{"name": "v1.0.0"}]}


def build(cl):
    t = ["2026-11-10T09:00:00+09:00"]

    def at(ts):
        t[0] = os.environ["FOUNDRY_NOW"] = ts

    def rec(op, **f):
        cl.append(op, **f)

    def unit(uid, *prs, status="in_progress", repo="app", **kw):
        rec("unit.new", id=uid, title=uid.title(), kind="project", repo=repo, lead="foundry:line-lead", pr=list(prs), **kw)
        rec("unit.status", id=uid, status=status)

    def lead(uid, state, note=None):
        rec("session.launch", name="lead-" + uid, unit=uid, role="line-lead", bg_id="bg-" + uid, cwd="/wt/" + uid)
        rec("session.bind", name="lead-" + uid, session_id="sid-" + uid)
        rec("session.state", name="lead-" + uid, state=state, note=note)

    def wait(uid, kind, ref=None, until=None):
        rec("wait.add", id=uid, wid=f"{kind}:{ref or until}", kind=kind, ref=ref, until=until, note="waits", fingerprint=None)

    def state(uid, n, **kw):
        rec("pr.state", unit=uid, repo=R, number=n, state=kw.pop("state", "OPEN"), title="T", **kw)

    def ask(oid, uid, n, sent=None, **kw):
        rec("outbox.add", oid=oid, unit=uid, channel="C00000001", thread=None, kind="review-ask", text="review please",
            prs=[f"{R}#{n}"], to=["U1"])
        if sent or kw:
            rec("outbox.done", oid=oid, sent_ts=sent or "Q123", **kw)

    at("2026-11-10T09:00:00+09:00")
    rec("cron.created", key="handover", id="c1", cron="30 7 * * *")  # over six days old
    rec("foreman.def", hash="000000000000", session="S1")  # another foreman.md than the installed one
    unit("old-ask", f"{R}#5", status="waiting_others")
    state("old-ask", 5, created=t[0])
    wait("old-ask", "pr-review", f"{R}#5")
    ask("ob-5", "old-ask", 5, "1794700000.000100")
    unit("finished", f"{R}#6", status="done")
    state("finished", 6, created=t[0])

    at("2026-11-16T10:00:00+09:00")
    rec("foreman.current", session="S1", source="startup")
    for uid, n in (("approved", 1), ("red", 2), ("conflict", 3), ("asked", 4), ("merged", 7), ("reviewless", 8),
                   ("feedback", 9), ("late", 10)):
        unit(uid, f"{R}#{n}")
        state(uid, n, created=t[0])
    for uid, n in (("approved", 1), ("asked", 4), ("late", 10)):
        wait(uid, "pr-review", f"{R}#{n}")
    ask("ob-4", "asked", 4, "1795061530.355009")
    ask("ob-10", "late", 10, post_at="2026-11-16T18:00:00+09:00")
    lead("approved", "stopped", "parked: waits pr-review")  # resumed once the review lands
    lead("asked", "idle")  # parked: it only waits
    lead("red", "running")  # not in the listing below: lost

    unit("timer", status="waiting_others")
    wait("timer", "time", until="2026-11-18T09:00:00+09:00")
    unit("nobody", status="waiting_others")  # waits on nothing a watcher resolves
    unit("question", status="waiting_owner")  # no open question
    unit("ready-1", status="queue")
    unit("ready-2", status="queue")
    unit("bare", status="queue", repo=None)
    rec("decide.open", id="d-1", key="plain", unit="red", question="배포할까요?", options=[{"key": "a", "label": "예"},
                                                                                  {"key": "b", "label": "아니오"}])
    rec("sync.needed", unit="red", target="obs", event="manual", text="news", key="k-red")
    ask("ob-w1", "red", 2)
    ask("ob-w2", "reviewless", 8)
    at("2026-11-18T09:30:00+09:00")
    rec("event", eid="ev-report", unit="red", wid=None, kind="report", ref=None, summary="PR opened:\n  waits on CI")
    rec("foreman.state", alive=True)


def main():
    sys.path.insert(0, sys.argv[1])
    import foundrylib as cl
    d = os.environ["FOUNDRY_STATE_DIR"]
    os.makedirs(d, exist_ok=True)
    for name, data in (("prefs.json", {"timezone": "Asia/Tokyo", "language": "ko", "ui": {"language": "ko"}, "schedules": CRONS,
                                       "review": {"channel": "C00000001", "people": [
                                           {"login": "alice", "slack": "U1", "alias": "alice"}]}}),
                       ("prefs.materialized", {"ts": "2026-11-01T00:00:00+00:00", "keys": []}),
                       ("config.json", {"owner_github_login": "owner"}),
                       ("repos.json", {"app": {"path": "/nonexistent/app", "slug": R, "default_branch": "main"}}),
                       ("watch-github.json", {f"{R}#{n}": "OPEN|REVIEW_REQUIRED|old|v3" for n in range(1, 11)})):
        with open(os.path.join(d, name), "w") as f:
            json.dump(data, f)
    with open(os.environ["FAKE_GH_DATA"], "w") as f:
        json.dump(GH, f)
    with open(os.environ["FAKE_CLAUDE_DATA"], "w") as f:
        json.dump({"agents": [{"name": "lead-asked", "kind": "bg", "sessionId": "sid-asked", "status": "idle"}]}, f)
    build(cl)


if __name__ == "__main__":
    main()
