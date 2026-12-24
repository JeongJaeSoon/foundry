---
name: foundry-projects
description: How the foundry foreman groups units into the owner's projects, files external items (work other agents do outside foundry), and takes in work from outside (Jira, Linear, GitHub, Slack, an exported list). Use when a new unit needs a project, `foundry project suggest` or `foundry external scan` has something to file, the owner regroups work, or work arrives from another tool.
---

# Projects, external items, intake

Only the foreman writes these; leads, shop-bosses and hands cannot.

## Projects

A project is a piece of work as the owner names it (an SSO rollout, an alerting fix), never a branch. A unit has at most one.

- `foundry project new <id> --title "<the owner's words for the work>" --by foreman`
- At creation: `foundry unit new ... --project <id> --by foreman`, plus `--epic <KEY>` (the ticket's epic or parent) and `--thread <Slack thread link>` when you know them.
- Later: `foundry project add <id> <unit>... --by foreman` (a unit in another project moves), `foundry project remove`, `foundry project set <id> --title ...`, `foundry project list|show <id>`.
- `foundry project suggest` groups open units by shared epic, thread, topic key and parent and proposes the lines. It never assigns: confirm each one.

## External items

Work that runs outside foundry (another agent, a Slack-thread session the owner started) is shown in its project's block, or under 기타 while unfiled. Foundry only reads it: no message, comment, wait, event or outbox row ever comes from one.

- The `external-scan` schedule: run `foundry external scan`, then send the dispatcher with `foundry external slack-query` to read the owner's threads and record `external add` / `touch`.
- File each unfiled item: `foundry external set <xid> --project <id> --by foreman`; `--no-project` unfiles, `--dismiss` drops one that is not work to show, `--close` / `--reopen` by hand. `foundry external list [--all]` and `show <xid>` read them.
- Prefs `external.agents.<name>.slack_ids` and `github_logins` say what to look for; empty means nothing is scanned. A schedule list in the owner's own prefs replaces the default one, so `external-scan` runs there only once he has added it.

## Intake

Work from outside comes in through the CLI, never as a hand-made unit.

- Review requests and issues assigned to the owner arrive by themselves (`intake-scan` schedule), each blocked on his proceed/change/drop card.
- One item: `foundry intake add --source jira|linear|github|slack --ref <key/url> --title "..." --kind <kind>`. Its tier decides whether it starts or opens a card.
- An exported list: `foundry unit import <units.json> --dry-run --by foreman`; when its `imported` / `skipped` lists match the file, the same without `--dry-run`, then report the lists. The file is a JSON list of units (`id`, `title`, `status`, `kind`, `repo`, `ticket`, `pr`, `topic`, `notes`, `lead`, `project`). Units already held are skipped.
