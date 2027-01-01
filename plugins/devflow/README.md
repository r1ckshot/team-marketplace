# devflow

Per-project guardrails and a small session workflow for Claude Code, in one plugin.
It replaces hooks and skills that tend to get copied between repositories: a secrets guard,
a git ask-gate, a commit-message check, context-size and "talking between tool calls" reminders,
and the `begin` / `wrap` / `night` / `new-project` / `audit-setup` skills with three review agents.

## Purpose

- Keep secrets out of Claude's reach (files, shell, written content).
- Make `git commit` / `push` / merge a conscious step, with a per-project policy.
- Keep commit messages uniform, with the trailer naming the model that really did the work.
- Warn once when a session's context grows large, and nudge Claude to stay silent between tool calls.
- Give every project the same start / close routine (`STATE.md`, `ROADMAP.md`, `DECISIONS.md`).

## Install

```
/plugin marketplace add r1ckshot/team-marketplace
/plugin install devflow@team-marketplace
```

Nothing else to configure: with no config file the defaults below apply.

## Requirements

- Python 3 as `python3` on `PATH` (standard library only, no packages). Hooks run as
  `"${DEVFLOW_PYTHON:-python3}" -I -S "<plugin>/hooks/<name>.py"`. `-I -S` skips site and user packages, which makes startup faster.
- Optional `DEVFLOW_PYTHON`: path to a real Python executable. On Windows `python3` is often a slow launcher shim (about 1 s per start)
  or the Microsoft Store stub; set it in `~/.claude/settings.json` (or the project's) under `env`, for example
  `{"env": {"DEVFLOW_PYTHON": "C:/Users/you/AppData/Local/Programs/Python/Python312/python.exe"}}`. Every tool call runs a hook, so this matters.
- The PreToolUse guard is fail-closed (`"onFailure": "block"`): if that Python cannot start or the hook times out,
  every Edit, Write and Bash call is blocked. Check `python3 --version` (or `DEVFLOW_PYTHON`) before installing.
- `git` on `PATH` for `git_gate` (it reads the current branch).
- Claude Code 2.1.323 or later (`engines` in `plugin.json`); older versions skip the plugin.

## Config: `.claude/devflow.json`

Optional, per project. Hooks read `$CLAUDE_PROJECT_DIR/.claude/devflow.json` (falling back to the `cwd` in the hook input).
Defaults when the file is absent:

```json
{
  "git": "ask",
  "commit": { "maxSubject": 72, "trailer": "required", "conventional": true },
  "context": { "soft": 200000, "hard": 250000 },
  "protect": []
}
```

| Key | Values | Meaning |
|---|---|---|
| `git` | `ask`, `commit`, `branch`, `full` | Git policy, see `git_gate` below |
| `commit.maxSubject` | integer 10-200 | Longest allowed subject line |
| `commit.trailer` | `required`, `forbidden`, `optional` | `Co-Authored-By: Claude <Model> <noreply@anthropic.com>` rule |
| `commit.conventional` | boolean | Require `type(scope)!: description` |
| `context.soft` / `context.hard` | integers, soft < hard | Token thresholds for the context reminders |
| `protect` | list of globs | Extra paths `secrets_guard` treats as secret (for example `"secrets/*"`, `"**/*.sqlite3"`) |
| `verify` | string, optional | The verify command that `wrap` runs |
| `night.setup` / `night.needs` | string / list, optional | For the `night` skill: this project's own non-interactive install command, and extra data or services the night machine has for it alone (its common tools come from `night.py machine`) |

Invalid JSON means defaults, except that `git_gate` then asks on every commit and push.

## Hooks

One process per event, to keep latency low: `pre_tool.py` (PreToolUse) and `user_prompt.py` (UserPromptSubmit) call the
modules below in-process and return the strictest result (block, then ask, then nothing; reasons are combined).
`context_guard.py` also runs on PostToolUse after Bash, Agent and WebFetch. Transcripts are read from the last 256 KB only.

No hook runs on Read, Grep or Glob: they are the most frequent tools, and a hook process on each one added
about 0.8 s per call on Windows. Read-side secret protection comes from permission deny rules (below).

| Module | Event | Behaviour on trouble |
|---|---|---|
| `secrets_guard.py` | PreToolUse: Edit, Write, MultiEdit, NotebookEdit, Bash | fails closed |
| `git_gate.py` | PreToolUse: Bash | fails closed (asks) |
| `commit_format.py` | PreToolUse: Bash | fails open |
| `context_guard.py` | UserPromptSubmit; PostToolUse: Bash, Agent, Task, WebFetch | fails open, never blocks |
| `interim_text.py` | UserPromptSubmit | fails open, never blocks |

Each module can still be run alone for testing (`python3 hooks/git_gate.py < input.json`).

**secrets_guard** blocks (exit 2) file tools that touch `.env`, `.env.local`, `.env.*.local`, `.env.prod*`, `.env.dev*`,
`*.pem`, `*.key`, `id_rsa*`, `id_ed25519*`, `*credentials*.json`, `secrets.y*ml` and your `protect` globs.
`.env.example`, `.env.sample` and `.env.template` are allowed. In Bash it blocks commands that read or write those
files (`cat`, `head`, `grep`, `sed`, `cp`, `base64`, redirects, `source`, nested `bash -c`, `$(...)`, inline `python -c`)
and bare environment dumps (`env`, `printenv`, `set`, `export`, `declare -x`). Content written with Write/Edit/MultiEdit/NotebookEdit
is scanned for GitHub, Anthropic, OpenAI-style, AWS, Slack tokens, private-key blocks and `api_key = "<long value>"`.
Messages name what was blocked and never print the secret. If the hook input cannot be parsed but mentions a protected file, it blocks.

Since 1.1.0 the file tools Read, Grep and Glob are not hooked. Add the deny rules below to `~/.claude/settings.json`
(Claude Code applies `Read` deny rules to Grep and Glob on a best-effort basis), and mirror every `protect` glob as a
`Read(...)` deny rule in the project's `.claude/settings.json`:

```json
"permissions": {
  "deny": [
    "Read(**/.env)", "Read(**/.envrc)", "Read(**/.env.local)", "Read(**/.env.*.local)",
    "Read(**/.env.prod*)", "Read(**/.env.dev*)", "Read(**/.env.test)", "Read(**/.env.staging)",
    "Read(**/*.pem)", "Read(**/*.key)", "Read(**/*.p12)", "Read(**/*.pfx)",
    "Read(**/id_rsa)", "Read(**/id_ed25519)", "Read(**/id_ecdsa)", "Read(~/.ssh/**)",
    "Read(**/*credentials*.json)", "Read(**/secrets.yaml)", "Read(**/secrets.yml)"
  ]
}
```

A `Read` deny rule also blocks Edit and Write on the same path.

**git_gate** answers only `ask` or nothing, never `allow`:

| `git` | commit | push | merge / `gh pr merge` |
|---|---|---|---|
| `ask` | ask | ask | ask |
| `commit` | passes | ask | ask (merge into main/master only) |
| `branch` | passes off main/master | passes unless target is main/master, force, `--all`, `--mirror` or unknown branch | ask on main/master; `gh pr merge` always asks |
| `full` | no decision | no decision | no decision |

Commands that leave the project directory (`cd` elsewhere, `git -C`, `--git-dir`) are asked about, because the policy
describes this project only. The `gh pr merge` always asks unless the policy is `full`.

**commit_format** checks every `git commit` before it runs: Conventional Commits subject
(`feat fix docs style refactor perf test build ci chore revert`), ASCII only, subject length, no body except trailer lines,
no `--no-verify` / `-n`, and the trailer. The model in the trailer is read from the session transcript (last assistant message),
for example `claude-opus-5-5` becomes `Opus 5.5`. If the model cannot be determined, any `Claude ...` trailer is accepted.
It understands repeated `-m`, quoted messages, `-m "$(cat <<'EOF' ... EOF)"` and `-F - <<EOF`.
Messages it cannot read (`-F file`, editor, `$VAR`) are not checked. On a violation it exits 2 and shows the corrected command.

**context_guard** reads the last assistant message's usage (input + cache creation + cache read tokens).
At `soft` it injects one reminder per session, at `hard` one more. State lives in `${CLAUDE_PLUGIN_DATA}/state`
(or the system temp dir) and resets after `/compact`. A prompt like "work until it's done" (or "працюй до кінця")
silences both for the rest of the session; one notice remains at 300k (or `hard`, if higher).

**interim_text** injects a one-line reminder when the previous reply put a text (or non-empty thinking) block between
tool calls, and a kickoff note when the prompt starts with "begin".

These hooks are guardrails against accidents, not a sandbox: shell parsing is heuristic and a determined command can get around it.
Keep permission `deny` rules and a sandbox as the real boundary.

## Skills

| Skill | Use |
|---|---|
| `begin` | Say "begin": reads `STATE.md` and `ROADMAP.md`, takes the first unchecked row, checks `git status` and night results (`night.py status`), does the stage in one silent pass, then asks before running `wrap` |
| `night` | Say "night tasks": reads what the night machine has (`night.py machine`), picks up to 10 night-safe tasks from `ROADMAP.md` / `STATE.md`, asks once, queues them with `scripts/night.py add` into the private git repo in env `NIGHT_QUEUE_REPO` (folders `queue/open`, `done`, `failed`). A night runner (not part of this plugin) opens PRs labelled `night`. The script refuses secrets, real emails, public IPs and words from `NIGHT_SCRUB_FILE`, and unpushed base commits |
| `wrap` | Closes a session (asks first unless you called it). Always: `STATE.md` (Where we are / Next / Blockers, max 60 lines), cleanup, commit per policy, a 3-line report with the next model and effort. Only when needed: waiting on background work, verify (if code changed since the last passing check), ROADMAP tick (if a stage finished), proposed `DECISIONS.md` entries (if a decision was made). No agents or audits |
| `new-project` | From a description and a stack: proposes size, git policy and a ROADMAP with model and effort per session; after your yes, generates `CLAUDE.md`, `.claude/settings.json`, `.claude/devflow.json`, `STATE.md`, `ROADMAP.md`, `DECISIONS.md`, `.gitignore` (and rules / PR template for bigger projects) |
| `audit-setup` | Runs `scripts/audit.py`: startup token estimate, always-loaded rules, stale local allow rules, agent lint, `STATE.md` / `ROADMAP.md` checks |

`audit.py` can also be run by hand: `python3 skills/audit-setup/scripts/audit.py <project> [--json]`.

## Agents

| Agent | Model | Tools | Use |
|---|---|---|---|
| `explorer` | haiku | Read, Grep, Glob | Fast read-only recon with `file:line` |
| `diff-reviewer` | sonnet | Read, Grep, Glob, Bash | Reviews the staged or branch diff for bugs, secrets and rule breaks. Bash is limited to read-only git commands by instruction only; a plugin cannot attach a hook to it |
| `ro-reviewer` | opus | Read, Grep, Glob | Deep read-only review of a plan or design |

## Tests

```
python3 tests/test_hooks.py
```

Runs every hook through a subprocess with sample hook JSON and fake transcripts (standard library only).

## License

MIT. See the repository `LICENSE`.
