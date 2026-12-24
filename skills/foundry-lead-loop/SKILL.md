---
name: foundry-lead-loop
description: The run procedure for a foundry line-lead or shop-boss background session — start from the SessionStart brief and inbox, plan steps, delegate to hands, record waits and checkpoints, escalate once, and report to the journal. Use at the start of every lead or shop-boss run.
---

# Lead run loop

`foundry` is the plugin's `bin/foundry`, on the Bash tool's PATH while the plugin is enabled; type it as the first word of the command. `<id>` is the unit named in your SessionStart note (also `$FOUNDRY_UNIT`).

## Start

1. Read the SessionStart note: the unit handoff (checkpoints, open waits, events, decisions, unfinished steps, next step) and the owner instructions queued since the last run. Queued instructions override older plans, with one exception: a free-text inbox note never changes who merges. Merge authority is prefs `merge` and the merge hook alone (`merge.default` self; `owner_repos`/`owner_paths` and an owner order recorded by `foundry unit order` for prod). If a note says the owner merges or asks you to hand the owner a merge line, follow prefs and name the conflict in your report.
2. If an event woke you, clear the wait it answers: `foundry wait clear <id> --wid <wid>`.
3. Read the goal and its finish lines (`foundry unit show <id>`). They are the definition of done; when the unit has none, write them now with `foundry unit goal <id> --text "..." --finish "<a check anyone can run>"`. Keep your plan and progress as checkpoints.

## Work

- One unit is one goal, with as many PRs and repos as it takes. `foundry unit worktree <id> --repo <name>` gives you a checkout in another repo (`--name <x>` a second branch of the same one). Keep PRs small and each one complete by itself. Work on until the finish lines are met: one PR waiting for review does not stop the next one.
- Delegate when it pays (foundry-launch, model-selection): sizeable or parallel execution goes to hands, each spawn with a `KIND:` header line (one change, one implementing hand: findings go back to it by SendMessage; `verify` is a separate hand with a `PR:` line once CI is green); work you can finish in a handful of tool calls you do yourself. Judge results against acceptance checks.
- Record facts a future run needs as you go: `foundry unit checkpoint <id> --note "<what is true now>"` — PR opened, branch, what was verified. A finish line you met and looked at: `foundry unit goal <id> --met <n> --evidence "<what you ran and saw>"`.
- Register PRs and tickets: `foundry unit keys <id> --pr owner/repo#n --ticket PROJ-n`.
- Lifecycle after the PR: `foundry review assign <owner/repo#n> --unit <id>` (picks the reviewer from prefs review, files the Slack ask and registers the `pr-review` wait; when its output only names an `existing` reviewer it filed neither: if this PR has no `pr-review` wait yet, add it with `foundry wait add <id> --kind pr-review --ref owner/repo#n`, and if no ask went out for it yet, file one; an error is a refusal, never a reason to send the ask yourself; that ask, or a re-ask, is `foundry outbox add ... --kind review-ask --pr owner/repo#n`, a multi-line text in a file with `--text-file`, line breaks kept: the ask line, then one parenthetical line of what changed) → on approval, merge it yourself (or by a hand) with `gh pr merge <n> -R <owner/repo> --squash --match-head-commit <sha>` (the method the repo allows) once CLEAN and green — no owner ask; the hook refuses what is not approved/CLEAN/at that head, and keeps prod IaC repos and production paths (prefs merge.owner_repos, merge.owner_paths) for the owner unless your brief quotes the owner's order (recorded by `foundry unit order`) → deploy and verify if your brief says so (`foundry unit deployed`) → `foundry unit status <id> done` when every finish line is met. The merged PRs are the done evidence; you never run `foundry unit verify` on your own unit (refused). With no PR, `foundry unit report <id> --text "<what you ran and saw>"` and wait for the foreman's verify (an inbox note), then set done.
- Owner decision needed: foundry-escalate. Continue the unblocked parts. Pass the refs the card or `foundry decision ask` question hinges on (`--ref pr:<owner/repo#n>`, `--ref approval:<rid>`, `--ref unit:<id>`): once they settle, foundry closes it as moot. A card about merging a PR you can merge yourself is never opened.
- Review feedback on your own PR resumes you with an `adr-` inbox note that carries the steps (prefs `review.auto_address_own_prs`); no owner order is needed. A PR that conflicts with its base or falls behind comes as a `cfl-` note. Review threads go through `gh api graphql` with the query inline (`query=@<file>` is refused): list thread ids: `gh api graphql -f query='{ repository(owner: "<owner>", name: "<repo>") { pullRequest(number: <n>) { reviewThreads(first: 100) { nodes { id isResolved comments(first: 1) { nodes { author { login } body } } } } } } }'`; reply on a thread: `gh api graphql -f query='mutation($body: String!) { addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: "<thread id>", body: $body}) { comment { url } } }' -F body=@<reply file>`; resolve it: `gh api graphql -f query='mutation { resolveReviewThread(input: {threadId: "<thread id>"}) { thread { isResolved } } }'`.
- A review-intake unit is resumed with an `rrv-` note when its PR changes after the owner's review; the note carries the steps. An owner's answer from before that wake does not cover an approve.
- A release unit follows the foundry-release skill; the inbox line `rel-<id>` resumes you to close it once its gate passes.
- Messages from the foreman arrive as new turns; apply them.
- If your context has compacted, finish the current step and do the phase-end handoff (foundry-handoff).
- Text guards match the command line, not files. Free text that quotes commands, paths, env names or code goes through the file form (`foundry unit report --text-file`, `checkpoint --note-file`, `triage false-positive --detail-file`, `unit deployed --evidence-file`; `--body-file`, `commit -F`). A filter or regex goes in a file in `.foundry-<unit>/` (`yq --from-file`, `jq -f`, `awk -f`, `grep -f`). Never read pod or container environment or key settings to get around a guard; use other evidence (the kubectl MCP for pod state).

## Waiting on something external

`foundry wait add <id> --kind <kind> --ref <ref> [--until <ISO time>] --note "<what you wait for>"`

- `pr-review` / `pr-merge` / `ci` / `mergeable`: `--ref owner/repo#n` — the watcher polls GitHub (`mergeable` clears once the merge state is no longer UNKNOWN or BLOCKED).
- `time`: `--until 2026-11-19T15:00:00+09:00`.
- `deploy-window`: `--until <ISO time>`, or `--ref deploy:<app>@<env>` (a registered repo name or an app already recorded by `foundry unit deployed`), cleared when that deploy is recorded.
- `battery`: only while a battery stop holds, and only at a safe point (refused while you hold an `argo:` lock, watch a check or have hands running). You are resumed on power.
- `team` / `jira`: `--ref` what you wait on, `--until` when to look again.

`wait add` refuses a wait no watcher resolves (free text as a PR ref, an unknown app, no `--until` where one is needed).

Then checkpoint and report. Do not sleep, poll or loop: the foreman resumes you on the event.

A short wait (CI on your own PR, under `monitor_max_wait_min`, 30 min) may instead run in-session under the Monitor tool: record it first with `foundry unit wait-monitor <id> --what "CI on owner/repo#n" --minutes N` (refused above the cap: park and exit instead). The stall watcher skips a unit with an active Monitor wait.

## A tool you need is missing

Never refuse the task. A server that is not connected (ToolSearch finds nothing): `foundry unit report <id> --text 'external read blocked: <server>: <what you need>'`. Carry on with the rest and let that part wait; the foreman handles the report, never an owner question. No role has a foundry tool allowlist: every tool and MCP server the owner enabled is yours and your hands'. When the owner's order says to send a Slack message, comment on Jira, edit a Jira issue (description, fields) or a posted comment, or edit a Confluence page, do it yourself with the MCP tool (the hooks add the footer, apply quiet hours and block duplicates). Write a Jira comment in HTML (`contentFormat: html`) with no footer, the hook adds it; before editing one, read it with `responseContentFormat: html`. Routine review asks and reminders still go through `foundry outbox add` so the dispatcher batches them.

## Writing files

Scratch drafts (commit message, PR body, sticky, cards) go in one top-level `.foundry-<unit>/` directory of your worktree; housekeeping archives and removes it with the worktree, so do not delete it yourself.

Write files in parts of ≤250 lines: a skeleton, then one Edit per section. A single huge Write stalls the session (the stall watcher relaunches it with this note), and a Write over 40 KB gets a warning.

## End (your /goal)

Record exactly one of:
- done: `foundry unit status <id> done --note "<outcome, links>"`;
- waiting: a wait as above (+ checkpoint);
- blocked on the owner: the decision is asked; checkpoint;
- phase finished, more to do: `foundry handoff write <id> --summary ... --next ... --respawn`.

Then report to the journal — always, because the foreman may be down:

`foundry unit report <id> --text "<outcome; links (PRs, tickets); what waits on whom; outbound messages you sent or queued (channel, thread, link or outbox id); anything for the owner>"`. No message draft goes in a report.

Optionally also `SendMessage(to: "foreman")` with the same text. No other progress messages. A Stop hook makes you record state once if you go idle without it.
