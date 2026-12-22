---
name: night
description: Use when the user asks for night tasks ("нічні задачі", "night tasks"). Picks safe tasks from ROADMAP, asks once, queues them.
---

# night - queue tasks for the night runner

A runner on a server takes queued tasks at night, works each on its own branch and opens a PR labelled `night`;
`begin` shows the results next session. `N` below = `python <this skill's base directory>/scripts/night.py`,
run from the repo root. It needs env `NIGHT_QUEUE_REPO`; if a command says it is not set, stop and tell the user.

## 0. When to offer

- Side tasks: propose them at the end of a work block; after the yes queue them, no limit check. They stay
  queued until done or cancelled.
- The next ROADMAP row (from 20:00): run `N fits` (`--priority 2` for a side slice) silently. Only if the first
  word is `fits`, offer in one line: "Going to sleep? The next task can run tonight." Otherwise say nothing
  about the night: no "it does not fit" talk.

## 1. Read

STATE, ROADMAP, the verify command (`.claude/devflow.json`, else `CLAUDE.md`), the `night` key of
`.claude/devflow.json` (what the night machine has for this project), `N list` (no duplicates), `git status`
(files with uncommitted changes are the user's; tasks must not touch them).

## 2. Pick at most 5 tasks

A task fits only if all hold:
- a clear "done when" and a verify command that proves it, non-interactive, Linux, CPU, minutes;
- no design choice, no judging UI by eye, no money logic, security, auth, deploy, migrations, real databases;
  exception: visual drafts the user asked for to compare (say "draft, not merged" in the goal);
- no GPU, large local data, secrets or `.env`, the user's login or browser, Windows-only tools; external services
  or data only if listed in `night.needs`;
- does not depend on unmerged work or on another task of the same night; at most ~5 files.

Sources: ROADMAP rows cut into slices, tests for untested code, STATE "Next"/"Later" chores, docs, lint or type
fixes. Time rule (global CLAUDE.md): before 20:00 only side tasks; from 20:00 also the next ROADMAP rows.

## 3. Ask once

In the user's language: a numbered list, one plain line per task (what changes, how it is checked, risk), then one
line per rejected candidate with the reason ("needs GPU", "design choice"). No `night` key yet: in the same
question propose `"night": {"setup": "<non-interactive install, e.g. uv sync / npm ci>", "needs": []}`.

## 4. Queue

After the yes, per task write a spec to a temp file outside the repo (`C:/tmp/night-<n>.md` on Windows,
`/tmp/night-<n>.md` elsewhere), then `N add <file>` (it deletes the file when queued):

```
files: src/a.py, tests/test_a.py      only these may change; new files allowed
context: src/b.py                     read-only, optional
verify: python -m pytest tests/test_a.py
kind: tests                           mechanical | tests | bug-test | new-file | multi-file
model: sonnet                         haiku for mechanical work
priority: 2                           1 = next ROADMAP work the user wants in the morning, 2 = side task, 3 = can wait
risk: low                             low | medium | high
needs: db-copy                        optional, only items from night.needs
---
Goal in English, self-contained: exact paths, signatures, constraints, what not to touch.
Done when: ...
```

The script fills repo, base branch and commit, and refuses secrets, real emails and public IPs. "not on
origin/<base>": the runner starts from the pushed branch, so ask the user to push (or push if the git policy allows).

A priority-1 task that does a ROADMAP row (or its last open slice): append ` (night: <id>)` to that row and
write in STATE "Next": "Morning: review the night PR of row N; then row N+1." The queue stays the truth; the
marker only points to it. Side tasks get no marker.

## 5. Report

One line: how many tasks are queued for the next night run; ids on a trailing line. Do not promise they finish
tonight or what links appear: the runner works by priority within the night budget, and `begin` shows the results. The user drops one: `N cancel <id>` (a task already running cannot be cancelled).
