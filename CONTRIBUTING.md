# Contributing

## Tests

From `foundry/`:

```sh
python3 -m unittest discover -s tests     # the Python suite (stdlib only)
claude plugin test .                      # the board pane
```

A change to the watchers also runs `python3 tests/parity/compare.py --old <checkout of the last release> --new . --at <ISO
time>`: with every new pref off, both versions must print, record and call the same ([what the stream
does](docs/watch-behaviour.md)). It needs macOS (`sandbox-exec`). Never run a stream on a copy of a real state yourself: it
deletes and stops what that state names.

Run them with a `PATH` that does not contain an installed `foundry` shim, so the tests exercise this checkout.

## Rules

- Code, comments and commit messages in English. Comment only what the code cannot say.
- The minimum code that works: reuse a helper before adding one, the standard library before a dependency.
- Never weaken a hook, a permission tier, the merge gate or an approval check to make something pass.
- UI text goes through the catalogs (`defaults/i18n/<language>/<namespace>.json`): add the key to `en`, `ja` and
  `ko` with the same named placeholders; never build a sentence from translated fragments.
- No organization, people or machine data in the tree: `tests/test_oss_denylist.py` checks it. Fixtures use
  `example-org`; org-like prefs for tests live in `tests/fixtures/prefs-overlay.json`.
- Agents carry no `tools:` allowlist (owner order, 0.1.173): every role inherits the tools and MCP servers the owner
  enabled. Guards are about what a call does (production, secrets, quiet hours, dedup), never about which role calls
  which tool. `tests/test_lifecycle_01173.py` checks it.
- A new prefs key goes into `defaults/prefs.json` (validation rejects unknown keys) with a neutral default.
- Each release bumps the version in `foundry/.claude-plugin/plugin.json` and the marketplace manifest, adds a line to
  `CHANGELOG.md`, and adds a test file for what changed.
