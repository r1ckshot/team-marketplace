---
name: audit-setup
description: Audit this project's Claude Code setup for startup token cost, stale permissions, weak agents and missing state files.
---

# audit-setup - audit the project's Claude Code setup

Run the bundled script on the current project and summarize its output.

## Run

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/skills/audit-setup/scripts/audit.py" "$PWD"
```

If `python3` is not available, try `python`. Add `--json` for machine-readable output.
The script only reads files; it changes nothing. Exit code 1 means at least one error.

## What it checks

- Startup tokens (characters / 4; Cyrillic characters / 1.8): `CLAUDE.md` with its `@imports`, always-loaded `.claude/rules/` (rules with no `paths:`), skill and agent descriptions.
- Rules over 2 KB with no `paths:` frontmatter (they load on every session).
- Stale or one-off `allow` rules in `.claude/settings.local.json`: very long commands, absolute temp paths, container IDs.
- Agent lint for `.claude/agents/`: valid `model` (haiku, sonnet, opus, fable, inherit), description at most 1024 characters (error) and over 130 (warning), explicit `tools`.
- `STATE.md` at most 60 lines, `ROADMAP.md` present.

## Summarize

Report in at most 10 lines:

1. The startup token total and the 3 biggest contributors.
2. Errors first, then warnings, each with the file and the concrete fix.
3. The one change that saves the most tokens.

Do not edit anything unless the user asks. Offer to apply the fixes.
