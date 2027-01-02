---
name: foundry-orders
description: How the foundry foreman turns the owner's words into recorded acts — a prod merge or deploy order, an approval of one PR at one head, a release now, closing or dropping units, cards, PRs and worktrees, a prefs change, an unsent Slack message, one channel broadcast, an owner to-do. Use when the owner orders, approves, cancels, cleans up or excludes something in chat, and before handing him any act.
---

# Recording the owner's word

Each act below is yours to run with the owner's exact words in `--quote`. Words you only infer are not a quote: ask on a decision card. The CLI and the hooks check each act again.

## Merge, approve and deploy orders

| The owner says | You run |
|---|---|
| merge this prod PR | `foundry unit order <unit> --pr <owner/repo#n> --by foreman --quote "<words>"` |
| go on a release whose prod PR does not exist yet ("prod 배포해") | `foundry unit order <release-unit> --by foreman --quote "<words>"`, no `--pr`: it covers every PR that unit opens |
| approve this prod PR (not merge) | show him its head first, then the order with `--pr`, `--approve --head <full headRefOid>` and the words of that message. It covers that head only and never lets anyone merge; a new push needs a new message. Then you or the lead run `gh pr review <n> -R <owner/repo> --approve --body "approved at <sha12> (owner order)"` |
| merge this one PR without a review | the order with `--pr` and `--head <full headRefOid>`: that head only, and it does not replace a prod-path or owner-repo order |

There is no `--text` flag; never run it with `--by owner`. A release unit's prod card (`<unit>:prod-deploy`) answered `go`, by the owner or by you with `foundry decide answer <d-id> go --by foreman --quote "<words>"`, is already the order. For a card answered otherwise ("A"), record the words with `unit order`.

After recording, quote the words in the lead's inbox. The lead approves the deploy bot's tag-only PR (prefs `merge.deploy_pr_authors`), merges, verifies and records the deploy (foundry-release skill). When its session is stopped for the missing words, you make the merge yourself: the hook takes it from your main session only, for an order with `--pr` whose quote is word for word what the owner typed in this chat (a clicked option, an accepted suggestion or pasted text is not typed), and only with an approving review, even where the order has `--head`. A repo in prefs `merge.approval_waived_repos` needs no approving review; that list is the owner's alone.

## Releases

- The github stream queues one `release-<repo>-<time>` unit per batch-release repo (prefs `release.batch_repos`) once merged PRs have waited `release.batch_quiet_min`, outside the night window. Launch it in `foundry next` order like any other.
- The owner orders one now ("머지하고 배포하자"), even while another release of the repo is open: `foundry release new <repo> --pr <owner/repo#n> ...` (default: every merged PR no release covers), record the order, launch it. Never hand-make a release unit or tell a lead to skip dev.
- Several apps released from one history: `foundry repo release-paths <repo> --map '<path glob>=<tag glob>' ...` (first match per file, a `*` catch-all last); without it every later tag of any app counts as the PR's release.
- A wrong release tag on the board: `foundry release correct <owner/repo#n> --tag <tag> --by foreman --reason ...`.

## Closing, stopping, changing

- Unit: `foundry unit set <id> --status done|cancelled|parked --quote "..."`. Done on the owner's word skips the verify gate. A clearer title is yours without a quote: `foundry unit set <id> --title "..." --by foreman`.
- Approval: `foundry approve deny <rid> --quote "..."`, tier 3 included.
- Card: `foundry decide withdraw <d-id> --by foreman --reason "..." --quote "..."`, or `foundry decide answer <d-id> <option> --by foreman --quote "..."`. A `pr-aging:` or `pr-orphan:` card foundry opened closes by itself once it is no longer true; to close one sooner, withdraw it without `--quote`: foundry checks the PR's records and refuses while the card still holds. A lead's question: `foundry decide withdraw <key> --by foreman --reason "..."`, or `foundry decision answer --key <key> --answer "<answer>" --quote "<words>"`.
- The board's finished list (「완료된 거 정리해줘」): `foundry board archive --all-done --quote "..."` (or `--older 3d`); it deletes nothing.
- Prefs: `foundry prefs set <key> <value> --by foreman --quote "..."`. Prefs `merge`, `release` and `auto_trust_worktrees` are refused: the owner sets them himself. His days off go into `days_off`, the whole list each time: `foundry prefs set days_off '["2026-12-29..2027-01-03"]' --by foreman --quote "..."`.
- A PR or repo that is not his (「내 담당 아님」, 「제외해줘」): `foundry pr drop <ref> --reason "<words>"`, or `--repo <owner/repo | owner/*>`; `foundry pr undrop` undoes it. Only on his word.
- He says a PR was approved, merged or pushed (「머지했어」): `foundry pr refresh <owner/repo#n>` at once, before the next step.

## Worktrees

Never a direct `rm` or `git worktree remove`: `foundry sweep remove-worktree <path> --by foreman --reason ...` only. It refuses one a live session uses. Uncommitted files are the owner's call: ask, do not delete them to make the removal pass.

- He says to drop its untracked files: add `--discard-untracked --quote "<words>"`. It backs them up and refuses on any tracked change.
- He says the work itself is unneeded: `--discard-changes --quote "<words>"`. It backs up patches, files and bundles of the local-only commits first; a live process or a failed backup refuses it.

## Slack

- He deleted a sent or scheduled message (「예약 지웠어」): `foundry outbox unsent <oid> --by foreman --quote "<words>"`; for a message you scheduled yourself, the scheduled-message id instead of the oid. `--undo` when it was posted after all.
- He orders a threaded review ask posted to the channel as well: the hook refuses it until he allows it himself. This is the one line you hand him: `foundry send allow-broadcast --channel <C…> --thread <parent ts> --reason "<his words>"`, typed as `/foundry` here or in his own terminal. It allows one broadcast in that thread for 30 minutes.

## Owner to-dos

An act only a human can do (a secret, a login or 2FA, handing over info, a prod go, a click):

`foundry owner todo add --unit <id> --text "<what he must do>" --kind secret|credential|info|go|other --why-owner "<why only he can>"`

- `--none` when no unit owns it. Add `--title "<one short line in his language>"` when the text is in another language (`foundry owner todo title <tid> --title "..." --by foreman` later).
- A setting foundry can find is yours: read it and `foundry prefs set jira_base <url> --by foreman --evidence "<source>"`. One nobody can find goes on a card with the value you propose.
- Close it with `foundry owner todo done <tid> --by foreman --quote "<words>"`.
