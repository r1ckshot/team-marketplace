# {{PROJECT_NAME}}

{{DESCRIPTION}}

## Stack
- {{STACK}}

## Commands
- Install: `{{INSTALL_CMD}}`
- Verify (run before every commit): `{{VERIFY_CMD}}`
- Run: `{{RUN_CMD}}`

## Layout
- `{{DIR}}/` - {{DIR_PURPOSE}}

## Conventions
- Commits: Conventional Commits (`type(scope): description`), English, subject at most 72 characters, no body.
- Git policy: {{GIT_POLICY_TEXT}}. Enforced by the devflow plugin through `.claude/devflow.json`.
- Secrets never enter the repo. `.env` stays local; `.env.example` lists names only.

## Working files
- `STATE.md` - where we are, what is next, blockers. Read it first.
- `ROADMAP.md` - sessions with goal, "done when", model and effort.
- `DECISIONS.md` - decisions a future session must not silently undo.
