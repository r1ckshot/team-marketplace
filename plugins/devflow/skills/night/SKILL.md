---
name: night
description: Use when the user asks for night tasks ("нічні задачі", "night tasks"). Picks safe tasks from ROADMAP, asks once, queues them.
---

# night - queue tasks for the night runner

A runner on a server takes queued tasks at night, works each on its own branch and opens a PR labelled `night`;
`begin` shows the results next session. `N` below = `python <this skill's base directory>/scripts/night.py`,
run from the repo root. It needs env `NIGHT_QUEUE_REPO`; if a command says it is not set, stop and tell the user.

## 0. When to offer

- Side tasks: propose them unasked at the end of a work block (`wrap` does it), at most 3, only from this
  project; nothing fits section 2: say nothing. After the yes queue them, no limit check. They stay queued
  until done or cancelled.
- The next ROADMAP row (from 20:00): run `N fits` (`--priority 2` for a side slice) silently. Only if the first
  word is `fits`, offer in one line: "Going to sleep? The next task can run tonight." Otherwise say nothing
  about the night: no "it does not fit" talk.
- At wrap: pick from what the session already read (ROADMAP, STATE, leftovers), one plain line per task inside
  wrap's one question. After the yes queue them once the commit is pushed; if the work is not on the base branch,
  write them in STATE "Next" instead. A row marker goes into one more commit under the same git policy.

## 1. Read

STATE, ROADMAP, the verify command (`.claude/devflow.json`, else `CLAUDE.md`), `N machine` (what the night machine
has: commands, packages, limits; the same for every project), `night.setup` of `.claude/devflow.json` (this
project's own install command, if it needs one), `N list` (no duplicates), `git status` (files with uncommitted
changes are the user's; tasks must not touch them).

## 2. Pick at most 10 tasks

A task fits only if all hold:
- a clear "done when" and a verify command that proves it, non-interactive, Linux, CPU, using only commands from
  `N machine` or installed by `setup`; the whole task ends within the minutes `N machine` gives, else cut it.
  Use that time: one whole piece of work (code, its tests, its docs) is better than three crumbs;
- no design choice, no judging UI by eye, no money logic, security, auth, deploy, migrations, real databases;
  exception: visual drafts the user asked for to compare (say "draft, not merged" in the goal);
- no `.github/workflows` files (the runner's token may not push them), GPU, large local data, secrets or `.env`,
  the user's login or browser, Windows-only tools; external services or data only if listed in `night.needs`;
  web search and page reading are always there (`needs: web`);
- does not depend on unmerged work or on another task of the same night; at most ~15 files, all
  listed, and few enough that the morning review stays short.

Harder tasks are welcome when they still pass the list above:
- research report (`needs: web`): one new file, primary sources, "open every page you cite; not found = write
  unknown". Verify can only count headings and links, so the morning review opens a few of the links;
- a batch of long texts from an approved template, with a script that checks their shape;
- a feature slice with a written spec whose failing test is already on the base branch (the test is not in `files`);
- Python code with its tests, checks of sound and video files, reading PDFs, work on data files in the repo, page
  screenshots compared by code: when `N machine` lists the tools for it.

Sonnet by default. Opus only when the wording or the reasoning itself is the result; `model_why` says so.

Sources: ROADMAP rows cut into slices, tests for untested code, STATE "Next"/"Later" chores, docs, lint or type
fixes. Time rule (global CLAUDE.md): before 20:00 only side tasks; from 20:00 also the next ROADMAP rows.

## 3. Ask once

In the user's language: a numbered list, one plain line per task (what changes, how it is checked, risk), then one
line per rejected candidate with the reason ("needs GPU", "design choice"). The project
needs an install step and has no `night.setup` yet: in the same question propose `"night": {"setup": "npm ci"}`
(Python with its own packages: `uv venv -q .venv && uv pip install -q -p .venv -r requirements.txt`, verify with
`.venv/bin/python -m pytest`). Never describe the machine in a project.

## 4. Queue

After the yes, per task write a spec to a temp file outside the repo (`C:/tmp/night-<n>.md` on Windows,
`/tmp/night-<n>.md` elsewhere), then `N add <file>` (it deletes the file when queued):

```
files: src/a.py, tests/test_a.py      only these may change; new files allowed
context: src/b.py                     read-only, optional
verify: python -m pytest tests/test_a.py
kind: tests                           mechanical | tests | bug-test | new-file | multi-file
model: sonnet                         haiku for mechanical work; opus needs the next line
model_why: ...                        only with opus: why sonnet is not enough
priority: 2                           1 = next ROADMAP work the user wants in the morning, 2 = side task, 3 = can wait
risk: low                             low | medium | high
needs: db-copy                        optional: web, or items from night.needs
---
Goal in English, self-contained: exact paths, signatures, constraints, what not to touch.
Done when: ...
```

The script fills repo, base branch and commit, and refuses secrets, real emails and public IPs. "not on
origin/<base>": the runner starts from the pushed branch, so ask the user to push (or push if the git policy allows).
"no finished night task yet": ask the user whether the runner's GitHub token covers this repo (a token sees one
owner only); after a yes repeat with `--first`. Never add `--first` on your own.

A priority-1 task that does a ROADMAP row (or its last open slice): append ` (night: <id>)` to that row and
write in STATE "Next": "Morning: review the night PR of row N; then row N+1." The queue stays the truth; the
marker only points to it. Side tasks get no marker.

## 5. Report

One line: how many tasks are queued for the next night run; ids on a trailing line. Do not promise they finish
tonight or what links appear: the runner works by priority within the night budget, and `begin` shows the results. The user drops one: `N cancel <id>` (a task already running cannot be cancelled).
