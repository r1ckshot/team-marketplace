---
name: wrap
description: Close a work session. Short by default - state, cleanup, commit, report; verify, ROADMAP and decisions only when needed.
---

# wrap - close the session

Start only when the user asked for it (typed `/wrap`, said "wrap", or answered yes to "Close the session now?").
Otherwise, including after `begin` or a context-size notice, ask once: "Close the session now?" and wait.

Short by default. Steps marked "Only if" are skipped silently when their trigger does not hold.
No agents, no audits, no re-running checks that already passed this session after the last edit.
Every question for the user goes before the close, in one message; the closing reply asks nothing.
If a step cannot be done, stop and say which one; do not close around it. The commit comes last (then only step 6's queueing).

## 1. Background work - Only if an agent or command is still running

Wait for it, or write in STATE where it writes so the next session picks it up. Never relaunch one blindly.

## 2. Verify - Only if code or config changed since the last passing check this session

Command lookup: `verify` in `.claude/devflow.json`, else the one named in `CLAUDE.md`, else the stack default
(`npm test`, `pytest`, `cargo test`, `go test ./...`). Quote the result; a red check is fixed now.
No verify command: say so and list what you checked by hand.

## 3. STATE.md

Update `STATE.md` (repo root, else `docs/`), at most 60 lines: `## Where we are` (what works, measured or seen),
`## Next` (the next concrete action; a ROADMAP row with a `(night: <id>)` marker is named there as "Morning:
review the night PR of row N"), `## Blockers` (and who unblocks them). Closed items leave STATE.
Do not claim the user approved or saw something they did not say.

## 4. ROADMAP - Only if a stage was finished this session

Prove each "done when" item with an output or the user's words, then tick `[ ]` -> `[x]`. Things only the user
can check are listed as "User must check: ..." and not ticked. Add model and effort to the next row if missing.

## 5. Decisions - Only if a decision was made that a later session could silently undo

Propose `## D-NN: <title>` with Decision / Why / Alternatives rejected. Write to `DECISIONS.md` only after a yes.

## 6. Night tasks - Only if env `NIGHT_QUEUE_REPO` is set and the repo is on GitHub

Offer up to 3 tasks in the one question before the close, by "At wrap" in the `night` skill; nothing fits: silence.

## 7. Cleanup

Delete scratch this session created. Anything it did not create: one line to the user, not deleted.

## 8. Commit

Git policy from `.claude/devflow.json` (default `ask`). Stage by file name, never `-A` or `.`. One English line
`type(scope): description`, at most 72 characters, plus the project's trailer; the `commit_format` hook checks it.
`ask`: show files and message, ask once. `commit`: commit, ask before push. `branch`: commit and push the topic
branch, ask before anything on main/master or a merge. `full`: commit and push. Never `--no-verify`.

## 9. Report

Three lines: what was done, what was committed, what is next. Last line: model and effort for the next session
with a short reason, for example `Next: Sonnet, medium - mechanical test writing.`
