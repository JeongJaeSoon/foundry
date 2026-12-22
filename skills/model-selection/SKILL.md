---
name: model-selection
description: Pick the kind (plan, design, impl, fix, verify, docs, lookup...) of a hand task, which fixes its agent, model and effort from one table, and update that table when a new Claude model ships. Use before spawning any foundry agent, when a hand fails on its kind, or when a new model is announced.
---

# Model selection

Rule of thumb: **decisions up, execution cheap.** The model that decides what to do sits high; the models that type, search and collect sit as low as the task allows.

One table, `defaults/models.json`, maps each task **kind** to an agent, model and effort, and lists the model and effort of each role. The PreToolUse hook reads it on every Agent spawn from a lead or shop-boss and writes the table's model and effort into the call.

## Current models (checked 2026-12-22)

Source: https://platform.claude.com/docs/en/about-claude/models/overview and .../models/choosing-a-model

- **Fable 5.2** (`fable`, `claude-fable-5-2`): "For demanding reasoning and long-horizon agentic work". $8 / $40 per MTok. Default effort `high`.
- **Opus 5.6** (`opus`, `claude-opus-5-6`): "For long-running agentic coding and knowledge work". $4 / $20. Default effort `medium`. The docs' default starting point: "If you're unsure which model to use, start with Claude Opus 5.6 for most workloads."
- **Sonnet 5.6** (`sonnet`, `claude-sonnet-5-6`): "The best combination of speed and intelligence". $2 / $10. Default effort `medium` (Sonnet 5.5 had `high`).
- **Haiku 5.5** (`haiku`, `claude-haiku-5-5`): "For high-volume, latency-sensitive tasks such as classification, extraction, and routing". From $0.10 / $0.50. Default effort `medium`; `low` for simple high-volume work.

All four: 1M context, 128K output.

## Kinds

| kind | agent | model | effort | use for |
|---|---|---|---|---|
| `plan` | `foundry:hand-heavy` | Opus | medium | a plan or spec for a hard change; finding the cause of a failure |
| `design` | `foundry:advisor` | Fable | high | a design choice, a verdict, rewriting a spec after repeated failure |
| `impl` | `foundry:hand` | Sonnet | medium | implementing one ticket |
| `fix` | `foundry:hand` | Sonnet | medium | review or CI findings on a ticket's own work |
| `verify` | `foundry:hand` | Sonnet | medium | independent check of a PR once CI is green |
| `docs` | `foundry:hand` | Sonnet | medium | documentation |
| `verify-sec` | `foundry:hand-heavy` | Opus | medium | security verification of a PR |
| `lookup` | `foundry:hand-light` | Haiku | low | lookups, collection, facts with sources |
| `ui-compare` | `foundry:hand` | Sonnet | medium | UI comparison |
| `visual` | `foundry:hand` | Sonnet | medium | visual checks |
| `check` | `foundry:hand` | Sonnet | medium | a bounded check |
| `release` | `foundry:hand` | Sonnet | medium | release steps |
| `fixed-edit` | `foundry:hand` | Sonnet | medium | a fully specified edit |

Roles: foreman Opus medium, line-lead Opus medium (a coordinator; implementation goes to hands, so there is no pricier lead for hard units, the advisor is consulted instead), shop-boss Sonnet medium, dispatcher Sonnet medium (Haiku's prose was not good enough for outward text), sweeper-judge Haiku low. Scripts (`watch.py`, `housekeep.py scan`) use no model. If a script can do the task, no agent is spawned at all.

## Header lines

Start the Agent prompt with header lines the hook reads, beside `UNIT:`:

```
UNIT: <unit id>
KIND: <kind>
PR: <owner/repo#n>          (verify and verify-sec only)
ESCALATION: <reason>        (only for the last step of the ladder)
```

Without `KIND:` the kind comes from the agent type: `hand-light` and `Explore` are `lookup`, `hand-heavy` is `plan`, `advisor` is `design`, anything else (built-ins included) is `impl`. An unknown kind is refused with the list. The table's effort is written into the call, except an inline `high` on a Sonnet kind (the escalation step below).

## One ticket, one implementing hand

- One ticket is implemented by one hand. Review or CI findings go back to that hand by SendMessage (it is still alive in the same session); do not spawn a second `impl` or a new `fix` hand.
- `verify` is a separate hand, spawned after CI is green, with a `PR:` line. `verify-sec` likewise.
- The hook refuses: a second `impl` hand on a unit when an earlier impl/fix hand started less than 24 h ago or the unit has an open PR; a new `fix` hand while the unit's hand in the same session can still be messaged; `verify`/`verify-sec` with no `PR:` line or on a PR whose recorded CI is `failure`. Anything it cannot read (table, state) passes and is logged to `enforce.log`.

## Escalation ladder

When a Sonnet hand fails, climb one step at a time:

1. Sonnet medium (the kind's default).
2. The same prompt again with the Agent call's `effort: high` ("Tuning effort often works better than switching models", choosing-a-model). The hook passes it as a retry of the same prompt and keeps `high`.
3. A `plan` hand (Opus) or the `design` advisor (Fable) finds the cause and rewrites the spec.
4. A new hand with an `ESCALATION: <reason>` header line, which lets the hook pass a spawn its one-ticket rules would otherwise refuse.

## Subagents

Lookups go to Haiku (`lookup`), everything else defaults to Sonnet, and Opus or Fable are for `plan`, `design` and `verify-sec` only. Do not pass `model` inline: the hook sets it.

To check what actually ran: the subagent transcript (`~/.claude/projects/<project>/<session>/subagents/agent-<id>.jsonl`) has `message.model` on every assistant turn.

## When a new model ships

1. Read the models overview and choosing-a-model pages (and the effort page) for the new model's description, price, default effort and recommended use. Quote them; do not paraphrase from memory.
2. Decide which row it replaces, using the docs' own recommendations, not the version number: a new Haiku replaces `lookup` and the sweeper judge; a new Sonnet replaces the Sonnet kinds, the shop-boss and the dispatcher; a new Opus replaces `plan`, `verify-sec`, the line-lead and the foreman; a new top model replaces the advisor.
3. Change `defaults/models.json`, the `model:`/`effort:` lines in the affected `agents/*.md` frontmatter, and the `foundrylib` config defaults (`lead_model`, `boss_model`, ...). A test keeps these equal. Aliases (`haiku`, `sonnet`, `opus`, `fable`) move with the Claude Code release, not on the model's launch day, and a running session keeps the model it started with until it is restarted; change `effort:` only if the new model's default differs. Lead sessions take their model from `~/.local/state/foundry/config.json`, not frontmatter: update those too.
4. Add the model's row to `defaults/prices.json` and point its alias there at it (`foundry cost` counts a model without a row as $0), and update the "Current models" list and the date above.
5. Run one representative task per changed kind and confirm `message.model` in the transcript.
6. Commit to the plugin's local git with a message naming the model and the rows moved.

Prompting note from the prompt-engineering overview: "Not every success criterion or failing eval is best solved by prompt engineering. For example, you can sometimes improve latency and cost more easily by choosing a different model." Define what success looks like for a role before moving it between rows.
