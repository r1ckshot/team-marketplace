---
name: begin
description: Use when the user says "begin". Reads STATE and ROADMAP, checks git, runs the next stage in one pass, then asks before wrap.
---

# begin - start the next stage

1. **State.** Read `STATE.md` and `ROADMAP.md` (repo root, else `docs/`). If one is missing, say which and offer `new-project` or its template; never guess a stage. Read `CLAUDE.md` and the matching `.claude/rules/`.
2. **Stage.** First unchecked ROADMAP row without a `(night: <id>)` marker (the night has it; the user may still pick it, see step 3): goal, "done when", model, effort. Warn in one line if the session's model or effort differs; wait only on a large gap. If you cannot tell the effort, say so.
3. **Tree.** `git status --short`, `git branch --show-current`. Report foreign changes, a branch that breaks the policy in `.claude/devflow.json`, and STATE blockers before working.
   **Night results:** `python <this skill's base directory>/../night/scripts/night.py status`. No output: skip. Otherwise first tell the user in plain words what the night did; for each `night` PR read the description and diff size, the full diff only if risk is not low; merge only after the user's yes, then pull and tick the ROADMAP row the task closed. Failed task: give the reason, offer to redo it now or `cancel` it. "DID NOT RUN": give the reason, ask: leave it for tonight, or do it now (then `cancel` it). "RUNNING now": do not touch its files this session; say so.
   **Markers:** for every `(night: <id>)` in ROADMAP run `night.py where <id> ...` and sync: `done` + MERGED → tick the row, drop the marker; `done` + OPEN → review it as above; `failed` → reason, then `cancel` it and either redo it now (drop the marker) or queue a fixed spec for tonight with the `night` skill (new marker); `open` with `waiting:` → reason, leave it or do it now; `running` → do not touch its files; `none` or CLOSED → drop the marker, the row is open work again. Marker edits go into this session's commit.
   **Same work queued:** if this session's stage is the work of an open night task of this repo (`night.py list`), `cancel` it before working, drop its marker and say so in one line, so the night does not repeat it.
4. **Work.** Before the first tool call, one line: what this session will do and what you need ("nothing needed"). Then no commentary between calls; report at block ends in 1-3 lines. Ask only for the user's decisions (design choice, destructive action, secret, unclear requirement). Anything outside the stage goes to STATE "Next" or "Blockers". Follow context-size notices.

## 5. Finish

Prove every "done when" item with a command and its output, report in 1-3 lines and ask once: "Stage done. Close the session now?" Run `wrap` only after a yes. If an item cannot be proven, say which and stop.
