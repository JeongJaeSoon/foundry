---
name: foundry-release
description: How a lead carries a release to dev and production in foundry — a `release-` unit, the release bump PR, a deploy bot's GitOps PR, several app tags in one batch, and the `argo:` lock after a prod merge. Use at the start of a release unit, before approving or merging a bump or deploy PR, and after any merge that took an Argo lock.
---

# Releases and production deploys

`foundry` is on the Bash tool's PATH. Every gate named here is checked again by the hooks; a refusal names the condition that failed.

## A release unit

A `release-<repo>-<time>` unit is one batch release; its handoff goal names the repo's release procedure.

1. Cut ONE release for the listed PRs.
2. Dev stage: the dev GitOps bump merged, Argo's last sync holds it, pods on the new tag with 0 restarts, the D1-D3 dev checks. Record it: `foundry unit deployed <unit> --app <app> --env dev --tag <tag> --evidence "<what you checked>"`. It records a fact and never deploys.
3. Open the prod card with the dev evidence: `foundry decide open --unit <unit> --key <unit>:prod-deploy`, option `go` among its options. The owner's `go` is the order for every prod PR this unit opens.
4. After the prod deploy is verified: `foundry unit deployed <unit> --env prod ...`, then `foundry unit status <unit> done`. Done is refused until the PRs are in a release tag and dev is recorded.

When one batch release cuts a tag per app at the same commit, record the other tags before approving their prod PRs: `foundry release tag <unit> --tag <app-tag> [--tag ...]` (checked on GitHub against your release tag's commit).

## The release bump PR

Its author is in prefs `merge.bump_pr_authors`, its branch matches `merge.bump_branch_glob`, and every changed line is a version line of `merge.bump_files` moving to the branch's version. The owner's standing rule covers it: no reviewer, no Slack ask (foundry refuses both). Approve it with the owner account, `gh pr review <n> -R <owner/repo> --approve --body "<version> release bump (owner standing rule)"`, and merge it with the head pinned once it is green and CLEAN. When the hook says the diff is not version-only, it takes the normal review path.

## A deploy bot's prod PR

Once the owner's order is recorded, a prod GitOps PR authored by the deploy bot (prefs `merge.deploy_pr_authors`) is yours to approve and merge:

1. Read the diff: it only swaps image-tag values, on a release unit to your release's tags.
2. Record the head you read: `foundry unit reviewed <unit> --pr <owner/repo#n> --sha <headRefOid>`.
3. `gh pr review <n> -R <owner/repo> --approve --body "<tag> prod deploy at <sha12> (owner order: <quote>)"`.
4. Merge it with the head pinned, then finish the Argo lock below.

A human-authored prod PR, a diff beyond the tags, or a prod PR no owner order names goes on a card and is never your approval, unless the foreman recorded the owner's order to approve that PR (`foundry unit order ... --approve --head`). Then approve it at that head once CI is green, `--body "approved at <sha12> (owner order)"`. An approve order is not a merge order.

## The Argo lock

A merge that deploys into an Argo app takes an `argo:<app>` lock for your unit; the merge hook names it. Until it is released every other prod merge into that app is refused, so never park while holding one.

1. Verify the full sync and the PreSync hook's image, then the prod checks.
2. `foundry unit deployed <unit> --env prod ...` releases the unit's Argo locks (or `foundry lock release <that name> --unit <unit>`; `foundry lock list` shows what you hold).

Prod Argo Sync, prune and rollback are the owner's. A merge refused for merge state UNKNOWN is a `--kind mergeable` wait, not a ci wait.
