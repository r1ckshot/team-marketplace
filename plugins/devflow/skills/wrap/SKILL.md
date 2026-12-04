---
name: wrap
description: Close a work session. Verify, update STATE and ROADMAP, propose decisions, prepare the commit, name the next model and effort.
---

# wrap - close the session

A sequence, not advice. The commit comes last, because by then the documents must already be true.
If a step cannot be done, stop and say which one; do not close around it.

Start only when the user asked for it (typed `/wrap`, said "wrap", or answered yes to "Close the session now?").
Otherwise, including after `begin` or a context-size notice, ask once: "Close the session now?" and wait.

## 1. Nothing alive in the background

For every background agent or command: wait for it, or write down where it writes so the next session picks it up.
An agent killed by a limit is not relaunched blindly.

## 2. Verify

Run the project's verify command, in this order of lookup:

1. `verify` in `.claude/devflow.json`
2. the "verify" or "test" command named in `CLAUDE.md`
3. the usual one for the stack (`make verify`, `npm test`, `pytest`, `cargo test`, `go test ./...`)

Quote the result. A red check is fixed now, not "next time". If no verify command exists, say so and list what you checked by hand.
Prove each "done when" item of the ROADMAP row with a command and its output or a fact with its source.
Anything only the user can check is listed as "User must check: ..." and never ticked on trust.

## 3. Leave nothing behind

Delete scratch files, abandoned drafts and dead code this session created.
Ask first about anything the session did not create.

## 4. Update STATE.md

Rewrite `STATE.md` (repo root, else `docs/`) with these sections and at most 60 lines in total:

```markdown
# State
## Where we are
- what works now, 1-3 lines, only facts that were measured or seen
## Next
1. the next concrete action and its first step
## Blockers
- the blocker and who or what unblocks it
```

Closed items leave STATE; git history keeps them. Do not claim the user approved or saw something they did not say.

## 5. Tick the ROADMAP row

Change the finished row from `[ ]` to `[x]`. Do not reword other rows.
If the next row has no model or effort, add the recommendation.

## 6. Decisions

If a decision was made that a future session could silently undo (a choice between alternatives, a rejected option, a constraint), propose one `DECISIONS.md` entry per decision:

```markdown
## D-NN: <title>
- Decision: ...
- Why: ...
- Alternatives rejected: ...
```

Show the proposed entries and write them only after the user says yes.

## 7. Prepare the commit

Read the git policy from `.claude/devflow.json` (default `ask`).

- Stage files by name, never `git add -A` or `git add .`.
- Message: one English line `type(scope): description`, at most 72 characters, no body, then the trailer if the project requires one (`Co-Authored-By: Claude <Model> <noreply@anthropic.com>` with the model that did the work). The `commit_format` hook enforces this.
- Policy `ask`: show the file list and message, and ask once. Policy `commit`: commit, then ask before pushing. Policy `branch`: commit and push to the topic branch; ask before anything on main/master and before merging a PR. Policy `full`: commit and push.
- The hooks ask on their own where required. Never bypass one and never use `--no-verify`.

## 8. Closing reply

Three lines: what was done, what was committed, what is next.
The very last line: the recommended model and effort for the next session, with one short reason,
for example `Next: Sonnet, medium - mechanical test writing.`
