---
name: foundry-resume
description: Foundry foreman procedure for waking on journal events (lead reports, watcher events, respawn requests), resuming parked or lost lead sessions, and recovering after a restart or reboot. Use at foreman session start, when the foreman stream prints an `event ...` line or expires, or when the SessionStart hook lists units without a live session.
---

# Resume from state

`foundry` is the plugin's `bin/foundry`, on the Bash tool's PATH while the plugin is enabled; type it as the first word of the command.

## Why parked leads cost nothing

A lead waiting on a review, CI, a deploy window, another team or Jira records the wait (`foundry wait add`) and lets its background session idle (its /goal is met). The foreman's stream (`foundry watch stream --kind all`, under Monitor) polls the waits and records an event on each change; the sweeper stops sessions whose unit is done.

## Keep the waker armed

Arm the one stream `foundry up` prints, with the tool it names. By default that is a Monitor (`timeout_ms` as printed):

```
foundry watch stream --kind all
```

It prints every unconsumed journal event once per foreman session as `event <unit> <kind>: <summary>`, so each event wakes you once: a re-armed stream does not say it again, a new foreman session (a restart or `/clear`) hears the still-unconsumed ones again. Never arm a separate `foundry events wait` beside it. A printed `report` line is the report's first line, at most 160 characters: read the rest with `foundry unit show <unit>`.

What needs no act from you goes only to `watch.log`:
- events (they still show in `pending_events`, to consume): a card foundry closed as moot, `unit.ready` after it while the stream launches or resumes the unit, a report written after its unit was closed (done or cancelled), an outbox item already sent, scheduled, dropped or unsent, a review ask held in a batch that is not due (`outbox review-ask due` prints when it is);
- PR changes: one that a wait's event or a feedback wake already covers, CI green or pending, `review_gate`, `workflow_approval`; a merge or close, a CI failure and a changes request print;
- a `waits on nothing that will move it` line while the unit's lead is live, or reported or merged in the last 30 min;
- a session going running, idle or launching (`lost`, `done` and `stopped` print), a lead parked or resumed (a park or resume that failed prints), a stall cleared or relaunched, a PR released in a tag or dropped, a wait registered or re-pinned, a merge request withdrawn, a card closed as 자동 종료, a review reminder filed, a pressure level change, and `unit ready` while prefs `auto_launch` is on;
- a sync lag up to 120 min; above it one line per target, again only when more units fall behind, and only a probe line every 45 min while that target's `mcp-reconnect:<target>` to-do is open. Pressure prints once per danger episode.

With prefs `wake.mode` `exit` it is a background Bash command (`--until-line`, `run_in_background` true): silent until something needs you, then it prints every line of that pass and exits, and the exit wakes you. Read its whole output, re-arm, and only then act: what happens between its exit and the re-arm is kept and said by the next one. It also exits, with no output, after `wake.max_hours`: re-arm it silently.

With prefs `wake.compare` on, `foundry up --check` also lists `foundry watch shadow`, a trial copy. When it exits, arm it again and do nothing for its `[shadow n]` lines: the stream says the same ones. `foundry watch compare` shows the trial so far.

Each time the stream expires or exits, run `foundry up --check` and arm what it lists under `rearm` (a PC sleep kills the stream; one still running is not listed); its `pending_events` lists every unconsumed event whether or not the stream said it, so one you left unhandled is not lost. A `slept <n> min` line means the machine slept: re-arm first, then read `foundry events pending` and the board before acting on anything older.

## On wake

1. `foundry events pending`, grouped by unit.
2. Per event kind:
   - `report`: a lead's report (also in the unit notes). Relay what the owner needs; hand queued outbox items to the dispatcher (a lead with an owner order sends directly).
   - watcher events (`pr-review`, `pr-merge`, `ci`, `time`, ...): if the unit's session is live (`foundry unit status <id> --refresh`), SendMessage `lead-<unit>` the summary; otherwise `foundry unit resume <id>` — the lead's SessionStart brief lists the event.
   - `pr-feedback` (review feedback on a unit's own PR) and `pr-rereview` (a PR the owner reviewed changed; the unit is reopened): the unit's inbox holds the brief and the sessions stream resumes the lead. If that resume fails (the worktree is gone), `foundry unit launch <id>`.
   - `respawn`: the lead finished a phase and wants a clean context: `foundry unit stop <id>`, then `foundry unit launch <id>` (a new session from the handoff).
3. `foundry events consume <eid> ...` for what you handled.
4. Re-arm the waker. A stream that ended with no event is re-armed silently: no owner list, no board (the list comes only from `foundry decide digest` when it changed).

## What a line asks for

| Line | Act |
|---|---|
| `session ... -> lost\|done` | resume or relaunch |
| `stall <unit> ...` | the recorded `stall.recover` action: nudge = SendMessage the lead the inbox note; triage = read the repeated error. A relaunch the stream already did itself: never stop or launch that lead again for it |
| `... waits on nothing that will move it` | the stream will not resume that lead: resume it, or set the unit's real status |
| `pressure danger ...` | hold launches, `foundry sweep pressure`, consider housekeeping |
| `battery stop ...` | nothing to start or resume; foundry has told the owner. Launches and resumes come back by themselves |
| `cards due ...` | `foundry decide digest`, one message to the owner, one `PushNotification` |
| `checkup (<n>): ...` | `foundry checkup` once, then "The morning check" below |
| `sync ...` | send the dispatcher to drain (a probe line: one drain; a success closes the to-do) |
| `outbox review-ask due` | send the dispatcher with `foundry outbox list` |
| `slept <n> min` | re-arm first, then `foundry events pending` and the board before anything older |
| `crons recreate now` | CronList, delete the stale foundry crons, create what `foundry up` prints (recurring crons expire after 7 days) |
| `event _foreman release-gate` | the release unit's lead closes it (its inbox line resumes it), or you: `foundry unit status <id> done --note "<tag, dev evidence>"`, never with `--by owner` |
| `escalated` | relay to the owner |

`foundry up --check` also reports `late_asks` (scheduled review asks past their post time with no message ts: find the ts and run `foundry outbox posted <oid> --ts <ts>`) and `sync_lags` (per target, the units behind).

An inbox note that a later note or prefs replaces is retired with `foundry inbox supersede <iid> --reason "<what replaces it>"`, so a resume never re-reads it. `foundry streams status` lists each stream's pid, version and age.

## Crons after an update

After a plugin install or update, or a change of prefs `schedules`: run CronList, write what it shows as JSON `[{"id", "cron", "prompt"}, ...]` to a file under `$TMPDIR`, and run `foundry up --check --crons <file>`. Exit 1 lists `recreate` (CronDelete its `delete` id, then CronCreate the entry exactly as given) and `missing` (CronCreate); `extra` foundry crons are yours to delete. Crons are matched by the `[foundry-cron <name> <hash>]` tag that starts each prompt, so CronList's cut-short prompts are fine.

## PRs that wait

The github stream runs `foundry pr age` and files a `review-remind` outbox item after `review.remind_business_days`; a row that says `no-ask-thread` needs the unit's lead to file the review ask first. Its cards, once answered:

- `pr-aging:<ref>`: `close` -> the unit's lead closes the PR; `reassign` -> `foundry review assign <ref> --unit <unit>`; `wait` -> nothing; `drop` is applied by the stream.
- `pr-orphan:<ref>` (an open PR no live unit owns): `adopt` -> `foundry pr adopt <ref> --unit <live unit>` (make the unit first when none fits); `drop` is applied by the stream.

## The morning check

With prefs `checkup.enabled` on (off by default), the stream says `checkup (<n>)` at most once per workday, from `checkup.time`. `foundry checkup` prints every wait and unit that passed its check-by time with no progress and records them as listed, so each comes back only after its whole time passed again (`--dry-run` only looks). Do all of them in that one turn:

- `review`: what the item says. The reminders due that morning are filed by foundry; never send a second one for the same ask.
- `team`: read the threads under `read` with the Slack MCP, all of them in one go. Answered: tell the lead and clear the wait. Not answered: draft one reminder, show it to the owner on a card, and send it only on his word.
- `ci`, `deploy`, `merge`: look at the thing itself, then tell the lead or give the wait a new time.
- `jira`: read the ticket. `lead`: one nudge, by SendMessage or `foundry unit resume`.

Nothing here goes out at night, on a weekend or on a day of prefs `days_off`.

## After a restart or reboot

The SessionStart hook rebuilds the snapshot from the journal, marks subagents of earlier foreman sessions `lost`, regenerates the board and lists:
- units in progress with no live session -> `foundry unit resume <id>` (or `launch` if it never had a session); run `foundry unit status --refresh` first so states are current;
- held launches -> `foundry unit launch <id>` again;
- unconsumed events -> as above;
- open owner decisions and permission requests -> remind the owner once, in one message;
- waiting units -> nothing; the watcher covers them.

Whether `--bg` sessions survive a reboot is unmeasured: assume they do not, and resume.

Older foreman sessions left by a /clear or a new session stop by themselves: each foreman SessionStart and
`foundry up` stop the idle ones foundry started that are not this session (a busy one waits for the next check).
`foundry foreman prune --dry-run` lists them; the board says "stale foremen: N" until they are gone. Never stop a
foreman session by hand.

## Jira waits

The watcher polls Jira only if `FOUNDRY_JIRA_STATUS_CMD` is configured. Otherwise give a Jira wait an `--until` re-check time; when it comes due, read the ticket yourself and resume or re-wait.
