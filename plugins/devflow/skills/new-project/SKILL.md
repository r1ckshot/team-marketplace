---
name: new-project
description: Use for a new project given a description and stack. Proposes size, git policy and a roadmap; after a yes, scaffolds the files.
---

# new-project - propose, confirm, scaffold

The user gives only a description and a stack (optionally "remote" or "public").
You propose, they confirm, then you generate. Never generate before the confirmation.

## 1. Gather

If the description or stack is missing, ask for exactly that and nothing else.
Read the folder first: if it already has code, `CLAUDE.md` or `.claude/`, say so and switch to "add missing files only"; never overwrite.
Do not hand the user a questionnaire. Infer, then let them correct the proposal.

## 2. Classify the size

Judge by four signals: sessions needed (how many ROADMAP rows), time to a first working version,
new moving parts (DB, public API, auth, deploy), and number of people.

| Size | Typical shape | Artifact set |
|---|---|---|
| XS | one script or tool, 1 session | CLAUDE.md, settings, devflow.json, STATE, ROADMAP (1-2 rows), .gitignore |
| S | small app or library, 2-4 sessions | XS set plus DECISIONS.md |
| M | app with a DB or API, 5-12 sessions | S set plus `.claude/rules/` with `paths:` |
| L | several modules, deploy, 12+ sessions or a team | M set plus `.github/pull_request_template.md` |

Artifact size follows task size: XS and S get the minimal set; M and above get the full set.
If the signals point to two sizes, pick the larger and say which signal decided.

## 3. Choose the git policy

| Situation | Policy | devflow.json `git` |
|---|---|---|
| Solo, small, nothing deployed from main | commit straight to main, ask before push | `commit` |
| Medium: more than a few sessions, or something deploys | topic branches plus pull requests; ask on main and on merge | `branch` |
| Team | draft PRs, protected main, ask on everything | `ask` |

With no remote, use `commit` (solo) or `ask`; do not propose PRs without a remote.
For a team, also tell the user to enable branch protection on main in the hosting service (a hook cannot do that).

## 4. Draft the ROADMAP

Split the work into sessions that each fit one working block (under 200k tokens of context; `[talk]` rows up to 300k).
Every row has: goal, "done when" (a command or observable fact), model, effort.

- Model and effort by kind of work: recon, renames, bulk formatting -> Haiku, low. Tests, docs, mechanical rows -> Sonnet, medium. A feature with a clear spec, edge-case bug fixes -> Sonnet, high. Architecture, design, ambiguous problems, planning -> Opus, high. Opus xhigh only for short targeted passes (pre-release review, money logic, security, stuck debugging), never a whole row.
- Session 1 is the walking skeleton: the verify command runs green on an empty feature.

## 5. Propose

Show one compact message, with a one-line reason for each point:

1. Size (XS/S/M/L) and why.
2. Git policy and why.
3. The ROADMAP table (rows with model and effort).
4. The verify command and the settings allow-list it implies.
5. The file list that will be created.

End with: "Confirm, or tell me what to change." Then wait.

## 6. Generate (only after the user confirms)

Templates live in `${CLAUDE_PLUGIN_ROOT}/skills/new-project/templates/`.
Read each one, fill the `{{PLACEHOLDERS}}`, write the result into the project. Mapping:

| Template | Output | When |
|---|---|---|
| `CLAUDE.md.tpl` | `CLAUDE.md` | always; facts only, at most 60 lines for XS/S |
| `settings.json.tpl` | `.claude/settings.json` | always; append the verify-command allows to `permissions.allow` |
| `devflow.json.tpl` | `.claude/devflow.json` | always |
| `STATE.md.tpl` | `STATE.md` | always |
| `ROADMAP.md.tpl` | `ROADMAP.md` | always |
| `DECISIONS.md.tpl` | `DECISIONS.md` | S and above |
| `gitignore.tpl` | `.gitignore` | always; merge if one exists |
| `rule.md.tpl` | `.claude/rules/<topic>.md` | M and above; one rule per area, each with `paths:` |
| `pull_request_template.md.tpl` | `.github/pull_request_template.md` | team projects |

Rules for generating:

- `settings.json` must stay valid JSON. Add allows such as `Bash(pytest *)`, `Bash(npm test)`, `Bash(make verify*)` for the verify command only; do not weaken the deny baseline.
- A rule file over 2 KB must have `paths:`, so it loads only when matching files are touched.
- `CLAUDE.md` holds facts (commands, layout, conventions), not essays. No personal data.
- Project-type lines for `CLAUDE.md` Conventions, only when they fit:
  - Website: "UI changes: check with Playwright screenshots, not by reading code. Before asking to commit, leave the dev server running and give two links: PC (`localhost`) and phone on the same Wi-Fi (`http://<LAN IP>:<port>`)."
  - Bot that trades or moves money: "No order, transfer or other money-moving call unless the user names the exact action in their message."
- Write STATE.md "Where we are" as "Project scaffolded; nothing implemented yet." and "Next" as ROADMAP row 1.
- Delete unused placeholder lines (for example a second ROADMAP row you did not plan).

## 7. Finish

1. Run the verify command if it already works; otherwise say that session 1 makes it green.
2. If there is no git repo, offer `git init`. If the user said "remote", remind them to add the remote themselves. Do not commit or push without their explicit yes.
3. Suggest running the `audit-setup` skill once, then start with "begin".
4. Last line: recommended model and effort for session 1.
