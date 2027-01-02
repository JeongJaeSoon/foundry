# foundry

A local Claude Code plugin that runs software work through a fixed chain: owner → foreman → line-lead / shop-boss →
hand. The foreman is a background session that turns the owner's instructions into units of work. Each unit gets its
own git worktree and its own `claude --bg` lead session; hands are subagents inside the lead. Hooks enforce the chain
and answer permission requests in tiers, all state lives in append-only files under `~/.local/state/foundry/`, and a
side pane shows the board.

- Architecture: [`docs/architecture.md`](docs/architecture.md) · concepts with diagrams: [`docs/concepts.md`](docs/concepts.md) ·
  screens as text: [`docs/snapshots.md`](docs/snapshots.md)
- Changes: [`CHANGELOG.md`](CHANGELOG.md) · contributing: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- Optional autoMode rules: [`docs/recommended-automode.md`](docs/recommended-automode.md) · license: MIT ([`LICENSE`](LICENSE))

## Quickstart

Requirements: Claude Code, python3 (stdlib only), `git`, `gh` (logged in), and `lsof` for housekeeping. macOS or
Linux.

1. Install the plugin from its marketplace (this repository's root is a single-plugin marketplace named `foundry`:
   `.claude-plugin/marketplace.json` beside `plugin.json`):

   ```sh
   claude plugin marketplace add JeongJaeSoon/foundry
   claude plugin install foundry@foundry
   ```

   then, in a Claude Code session, type `/foundry setup`: it creates what `install.sh` below creates (state,
   foreman and worktree directories, `config.json`, the foreman directory's trust entry, preflight and the
   `~/.local/bin/foundry` shim) and is safe to re-run. Until it has run, each session starts with the one line
   `foundry is not set up: run /foundry setup`; no hook sets anything up by itself.

   Or install from a clone, from a plain terminal, not a shell escape inside a Claude session:

   ```sh
   git clone https://github.com/JeongJaeSoon/foundry && sh foundry/install.sh
   ```

   `install.sh` creates the state, foreman and worktree directories, writes `config.json` (mode 600), adds the
   marketplace it sits in (by the `name` in that marketplace's `marketplace.json`) and installs the plugin from it,
   trusts the foreman directory, runs `foundry preflight`, and installs `~/.local/bin/foundry`, a shim that runs the
   enabled plugin version from any terminal. It is idempotent. Rollback: `sh .../uninstall.sh` (state and worktrees
   stay).

2. Set up with `foundry init` (re-runnable; values already set are kept unless their flag is given):

   ```sh
   foundry init --repo app=~/src/app --tracker none          # --dry-run shows the plan first
   ```

   It discovers your GitHub login (`gh api user`) and the machine's timezone, takes `--worktree-root`,
   `--foreman-dir`, `--tracker jira|linear|github|none`, `--repo NAME=PATH` (repeatable) and optional Slack ids
   (`--owner-slack-user U... --owner-dm D...`), and prints the foreman start command and what is still missing.

3. Restart open Claude Code sessions (or `/reload-plugins`), then, from a plain terminal, start the foreman, attach,
   and send `foundry up` as its first prompt:

   ```sh
   foundry foreman start      # refuses while a foreman is already running or idle, and names it
   claude attach foreman      # then, in the foreman: foundry up
   ```

   `foundry foreman start --prompt "foundry up"` sends the first prompt at launch. Fallback: `foundry foreman line`
   prints the same start line to run by hand:

   ```sh
   cd ~/work/foundry && claude --bg -n foreman --agent foundry:foreman --model opus --effort medium --permission-mode auto --settings '{"env":{"FOUNDRY_ROLE":"foreman"}}'
   ```

   In Orca (or any terminal that sets `CLAUDE_CONFIG_DIR` for you), do not set `CLAUDE_CONFIG_DIR` to
   `$HOME/.claude`; unset it (`unset CLAUDE_CONFIG_DIR`), then start the foreman with `claude --agent foundry:foreman`.
   If you re-run `install.sh` from that shell, the plugin and the foreman directory's trust go to the default config
   dir. Leads inherit the foreman's config dir and `claude agents` lists only one dir's sessions; foundry records each
   lead's dir and lists, resumes and stops it there, and `foundry up` warns while the variable is set.

4. Open the board with `/foundry-board`.

A new version of foundry applies only after you update the installed plugin, `claude plugin update foundry@foundry`
(`foundry@local-foundry` when your marketplace has that name; `claude plugin list` shows it), and restart the sessions.
In a session you keep open, the board pane can go blank or say it could not be drawn, because the session still runs the
old pane on the new data: run `/reload-plugins`, close the pane with `/foundry-board close`, and open it with `/foundry-board`.

The foreman's agent file has no `tools:` list, so it gets every tool and MCP server you enabled. A running session
keeps the tool list it started with; to restart a running foreman after an upgrade: in the foreman, write its handoff (the
foundry-handoff skill), then `claude stop <id>` with the current foreman's short id (the board's "foreman restart
needed" hint prints the command; `claude stop foreman` is ambiguous once stale sessions share the name), then run
the start line above.

Nothing is installed as a system service. The foreman arms one stream, `foundry watch stream --kind all`: it runs
every watcher and prints each journal event as an `event ...` line (there is no separate `foundry events wait`).
Each time it expires or exits, the foreman runs `foundry up --check` and arms what it lists. CronCreate is used only
for prefs `schedules`. `foundry up` prints what to arm.

## Configuration

Preferences are `defaults/prefs.json` deep-merged with `~/.local/state/foundry/prefs.json`
(`foundry prefs show|validate|set`). An invalid file is refused and the last valid merge is used. The shipped
defaults carry no people, organization or service values; set yours:

- `timezone` (any IANA zone) drives the clock and every displayed time.
- `ui.language`: `en` (default), `ja` or `ko` for the board, pane, board.html and CLI text. Catalogs live in
  `defaults/i18n/<language>/`. `language` is the language of decision cards; `sync.languages` sets the language of
  outward comments per tracker.
- Reviewers and Slack: `review.people` (GitHub login, Slack id, alias), `review.channel`, `review.repos` (reviewer
  pools per repo glob), `slack.footer`.
- Slack at night: in quiet hours only a review ask or reminder, a post that calls a person or a group, a DM or group DM
  and what the hook cannot read for certain wait; any other post goes out at once. `slack.night_bots` (bot user ids) are
  the bots a post may mention, `slack.night_channels` the channels a file upload may go to, and
  `slack.night_hold_channels` the channels where every post waits: list your group DMs there, because Slack can give a
  group DM the same kind of id as a channel. All three are empty by default.
- Signatures: the hook ends every Jira and Confluence comment, and every text posted to GitHub with `gh` (a PR or issue
  body, a comment, a review, a review reply through `gh api`), with `sync.comment_footer`, in every session. `sync.github.footer` replaces it on
  GitHub (one line of markdown, so an image works), `sync.jira.footer` in markdown Jira and Confluence comments, and
  `sync.jira.footer_html` in HTML ones (inline HTML, where a custom emoji can be written). Empty by default; a comment
  that already ends with any of them gets no second one. On GitHub a body made of bot commands only, a repository in
  `sync.github.unsigned_repos` (`owner/repo` globs; `*` turns it off) and a command the hook cannot read for certain stay
  unsigned; a body file is never changed, `gh` reads a signed temporary copy.
- `review.settled_emoji` (`{"merged": "", "closed": ""}`, off while empty): emoji names the dispatcher reacts with on a
  sent review ask once every PR in that message is merged or closed (both when mixed), once per message, with its next
  outbox or sync batch. Names are your workspace's, e.g. `foundry prefs set review.settled_emoji.merged tada`.
- Merge and release policy: `merge.*` (owner-only repos and paths, Argo apps, deploy and bump bot authors),
  `release.*` (repos without a release step, batch-release repos and their procedure).
- Review requests: only those addressed to you by name are yours (team-only requests are a count). Skip PRs you
  never review with `review.ignore` rules (author, title, repo, label globs), e.g.
  `foundry prefs set review.ignore '[{"author": "app/*"}, {"title": "[Auto] *"}]'`.
- Review feedback (both on by default): `review.auto_address_own_prs` resumes a unit's lead when its own PR gets a
  changes request, a new review or a new thread comment (a bot's too), to fix or answer, push, reply and re-request
  review. A bot's COMMENTED review alone (a summary after a push) and a bot's reply right after your reply on a
  thread (an ack) do not wake it; a bot's changes request or new thread does. A bot is a GitHub `Bot` author, a
  `[bot]` login, or a login in `review.bot_logins` (default `["coderabbitai", "copilot-pull-request-reviewer",
  "github-actions"]`); a PR whose only reviews are bots' still counts as having no reviewer; `review.auto_rereview` reopens a review-request unit when a PR you reviewed gets a new head or a reply on
  your thread, to re-review it. `review.auto_rereview_approve` (default true) lets the lead approve after that
  re-review without asking when no blocker remains: it records the head it re-reviewed, and the approve passes only
  while that head is the PR's head, every thread you started is resolved and the PR is open and not a draft. An
  answer you gave before the re-review no longer covers an approve; with the pref false, the lead asks on a new
  review card. `review.languages` (`{"my-org/*": "ja"}`) sets the language of review drafts and replies per repo glob.
- Trackers: `trackers` (`[]`, `["jira"]`, `["linear"]`, `["github"]`), `sync.jira` (project key, which work gets a ticket, the
  Atlassian site).
- `external`: work that runs outside foundry (a Devin session, Claude in a Slack thread...) shown read only in its
  project's block on the board. `agents.<name>.slack_ids` (the bot's Slack user ids) and `agents.<name>.github_logins`
  (the PR author logins, `name[bot]` for an app) say what to look for; `stale_days` (3) marks quiet items, `scan_days`
  (14) bounds the Slack search, `slack_private` searches private channels too. Nothing is configured by default.
  `foundry external scan` (the `external-scan` schedule) reads GitHub; the dispatcher reads the Slack threads from
  `foundry external slack-query`. Foundry never posts to those threads.
- `required_mcp`: MCP servers a stage needs (preflight checks them).
- `schedules`: cron entries the foreman arms.
- `days_off` (`[]`): your days off, as dates or ranges: `foundry prefs set days_off '["2026-12-29..2027-01-03"]'`. They count as
  a weekend for schedules, review reminders, card batches and business-day counts; urgent cards still come at once.
- `wake` (`mode` monitor, `max_hours` 8, `compare` false): how the stream wakes the foreman. `monitor` is a 30-minute
  Monitor he re-arms, so he also wakes when nothing happened; `exit` is a background command that ends only when there
  is something to do, or after `max_hours`. `compare` tries `exit` beside the stream in use, with no second poller:
  `foundry watch compare` lists any line it missed.
- `cards` (`batch`, `times`, `days`): when decision cards are asked in chat; urgent ones are always asked at once.
- `checkup` (`enabled` false, `time` 09:30, `business_days` per kind): one list per workday morning of the waits and units
  that did not move, each with the act that fits; review reminders are then filed at that time too.
- `battery` (`enabled`, `stop_pct` 30, `resume_pct` 40, `keep_awake`): below `stop_pct` and not charging, foundry stops
  launching and parks its leads. `keep_awake` stops idle sleep while leads run; a closed lid still sleeps.
- `maintenance` (`enabled`, `repos`, `cron`, `tasks`): a weekly upkeep unit per listed repo. No repo is listed by default.
- `merge.low_risk` (`enabled` false, `dev_paths`, `render`): which owner-kept PRs merge without your order. Read
  [the class](docs/concepts.md#the-low-risk-class) before you turn it on; only you can.

Per-repo facts (path, default branch, tracker, merge mode, release step, Argo app) live in `repos.json`; see
`defaults/repos.example.json`. Machine settings (worktree root, foreman directory, model and effort per role) are in
`config.json`.

### Integrations

Every integration is off until configured. With GitHub alone you get units, leads, hands, PRs, reviews and the board:

- **Trackers**: none by default. Jira (comments and status only) and Linear go through MCP servers, GitHub Issues
  through `gh` (comments, labels from prefs `sync.github.labels`, close and reopen); the dispatcher agent posts.
- **Slack**: routine outbox items (review asks, reminders) are filed by leads and sent by the dispatcher through a
  Slack MCP server; a lead or the foreman given an owner order sends directly. Quiet hours and dedup are enforced by a
  hook on every send, which also appends prefs `slack.footer` to every message, thread reply, edited message and upload
  comment. Without a channel nothing is sent.
- **Notes**: Obsidian through its MCP server, optional.
- **Tools**: no agent carries a `tools:` allowlist; every foundry role inherits every tool and MCP server you have
  enabled, whatever its name (0.1.173). A running session keeps the tool list it started with until it is relaunched.
- **Deploys**: Argo app locks and the deploy-bot approval path apply only to repos and paths you configure.
- **Notifications**: `FOUNDRY_NOTIFY_CMD`, else `osascript` on macOS or `notify-send` on Linux.

## What it does

- **Watchers and stalls**: model-free streams wake waiting units, track PRs and sessions, sample PC load, flag sync
  lag, and detect stalled leads (API loop → relaunch, no progress → nudge then relaunch, repeated error → triage).
- **Dependency graph**: `foundry unit block --on unit:|pr:|deploy:|ticket:|time:|lock:|decision:`, cycle refusal,
  `foundry next`, a verify gate before done, role-scoped `foundry unit set`, andon `foundry halt` / `resume-line`,
  and locks.
- **Goals**: one unit per goal with finish lines, as many PRs and repos under one lead as it takes.
- **Decision cards**: `foundry decide open|answer|chat|list|withdraw` with options, a recommendation, a dedup key and
  an optional deadline default.
- **Git policy guard**: one raw `git -C <abs>` / `gh` command per call; denies chains, default-branch pushes, force
  without lease, night pushes, `--admin` and unpinned merges, owner-only merges, and merges while another unit holds
  an Argo app lock. Each deny returns the corrected command.
- **Permission tiers**: a PermissionRequest hook answers what policy allows, asks the foreman for
  tier 2, and leaves tier 3 to the owner.
- **Denial triage and near misses**, **intake** (auto-start, plan-mode proposals, listing), **night window** (no
  Slack sends; cards wait for the morning handover; pushes are never held for the time of day).
- **Factory**: inventory with stale PRs and reviewer load, preflight, handover, weekly kaizen, and
  `foundry trace <unit>`.
- **Board**: `/foundry-board` opens the pane; the same command folds and expands it; `/foundry-board close` closes
  it. A plugin cannot register a key, so bind one in `~/.claude/keybindings.json`:

  ```json
  { "bindings": [{ "context": "Chat", "bindings": { "ctrl+x f": "command:foundry-board" } }] }
  ```
- **Icons**: prefs `glyphs` `auto` (default), `nerd` or `emoji`; `foundry setup` offers the Nerd Font and checks it
  renders.

## Layout

- `agents/`: foreman, line-lead, shop-boss, hand-light / hand / hand-heavy, dispatcher, sweeper-judge, advisor
- `skills/`: model-selection, foundry-launch, foundry-resume, foundry-handoff, foundry-escalate, foundry-feedback,
  foundry-lead-loop, foundry-housekeeping, foundry-status, foundry-approve, foundry-orders, foundry-projects,
  foundry-release
- `hooks/`: `hooks.json` (command hooks), `board-pane.tsx` (board pane) and `spawn.ts` (agent.spawn hook)
- `scripts/`: `foundry.py` (the only state writer for agents) and its modules
- `defaults/`: `prefs.json`, `i18n/`, `repos.example.json`
- `tests/`: `python3 -m unittest discover -s tests`; `claude plugin test .` for the pane

Only the owner lifts Slack quiet hours (`foundry send allow-now --channel <id>`), lets one threaded review ask
broadcast to the channel (`foundry send allow-broadcast --channel <id> --thread <ts>`) and answers tier-3 permission
requests; none is in any autoMode allow rule.
