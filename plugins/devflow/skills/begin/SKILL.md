---
name: begin
description: Use when the user says "begin". Reads STATE and ROADMAP, checks git, runs the next stage in one pass, then asks before wrap.
---

# begin - start the next stage

Run this when the user says "begin" (or "start the next session"). One continuous pass, no chatter.

## 1. Read the state

1. Find `STATE.md`: repo root first, else `docs/STATE.md`.
2. Find `ROADMAP.md`: repo root first, else `docs/ROADMAP.md`.
3. If either is missing, stop and say which. Offer the `new-project` skill (for a fresh project) or offer to create the missing file from its template. Do not guess a stage.
4. Read `CLAUDE.md` and the `.claude/rules/` files that match the stage's paths.

## 2. Pick the stage

Take the first unchecked ROADMAP row (`- [ ]` or a table row with `[ ]`). Pull out:

- the goal
- "done when" (the checks that prove the stage is finished)
- the recommended model
- the recommended effort

Compare with what this session runs on. If the model or effort differs, warn in one line
("Roadmap asks for Opus / high; this session is Sonnet / medium. Continue or switch?") and wait for the answer only if the gap is large (for example a cheaper model for an architecture stage).
If you cannot tell the current effort, say so instead of guessing.

## 3. Check the tree

Run `git status --short` and `git branch --show-current`.
Uncommitted changes that do not belong to this stage, or a branch that does not match the git policy in `.claude/devflow.json`, are reported before any work starts.
STATE "Blockers" that touch this stage are reported too.

## 4. Do the stage

Work through the stage in one continuous pass:

- Before the first tool call, write one line: what this session will do and what you need from the user (or "nothing needed"). Then no commentary between tool calls. Do not narrate, do not ask for approval of obvious next steps.
- Stop and ask only when a decision is the user's: a choice between designs, a destructive or irreversible action, a missing secret or credential, an unclear requirement.
- Report only at block ends: after a coherent unit of work (a module done, a test suite green), give 1-3 lines: what is done, what is next.
- Keep to the stage's scope. Anything else that surfaces goes to STATE "Next" or "Blockers", not into the diff.
- If the context-size notice appears, follow it.

## 5. Finish

When every "done when" item holds (prove each with a command and its output), report it in 1-3 lines and ask once: "Stage done. Close the session now?"
Run the `wrap` skill only after the user says yes; otherwise keep working with them.
If an item cannot be proven, say which one and stop; do not close around it.
