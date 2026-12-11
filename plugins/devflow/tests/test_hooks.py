"""Tests for the devflow hooks. Standard library only.

    python3 tests/test_hooks.py            # or: python3 -m unittest discover -s tests -v

Each case feeds sample hook JSON to a hook script through a subprocess and asserts the
exit code and the output. Fake secrets are assembled at runtime so that this file never
contains a string that looks like a real credential.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent
HOOKS = PLUGIN / "hooks"
sys.path.insert(0, str(HOOKS))
import commit_format  # noqa: E402

# fake credentials, built from pieces
FAKE_GH = "gh" + "p_" + "A1b2C3d4E5" * 3 + "A1b2C3"
FAKE_GHPAT = "github" + "_pat_" + "11ABCDEFG0" + "abcdefghijklmnopqrstuv"
FAKE_ANT = "sk" + "-ant-" + "api03-" + "abcdefghij0123456789ZZ"
FAKE_SK = "sk" + "-" + "A1b2C3d4E5f6G7h8I9j0K1"
FAKE_AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
FAKE_SLACK = "xo" + "xb-" + "1234567890-abcdefghij"
FAKE_PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIB\n-----END RSA PRIVATE KEY-----"
FAKE_GENERIC = "api" + "_key = " + '"' + "Zk3pQ9vLm2Xw8TnB5yHc7RfD" + '"'


def run_hook(name: str, payload, project: str, env_extra: dict | None = None, raw: str | None = None):
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = project
    env["CLAUDE_PLUGIN_DATA"] = os.path.join(project, ".plugin-data")
    env.pop("PYTHONIOENCODING", None)
    if env_extra:
        env.update(env_extra)
    stdin = raw if raw is not None else json.dumps(payload)
    p = subprocess.run(
        [sys.executable, "-I", "-S", str(HOOKS / name)],
        input=stdin.encode("utf-8"),
        capture_output=True,
        env=env,
        timeout=60,
    )
    return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="devflow-test-")
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(os.path.join(self.proj, ".claude"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def config(self, obj):
        text = obj if isinstance(obj, str) else json.dumps(obj)
        Path(self.proj, ".claude", "devflow.json").write_text(text, encoding="utf-8")

    def init_repo(self, branch: str):
        subprocess.run(["git", "init", "-q", self.proj], check=True, capture_output=True)
        subprocess.run(["git", "-C", self.proj, "symbolic-ref", "HEAD", f"refs/heads/{branch}"], check=True, capture_output=True)

    def transcript(self, entries, name="t.jsonl"):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            for e in entries:
                fh.write(json.dumps(e) + "\n")
        return path


def bash(cmd, **extra):
    d = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": "", "session_id": "s1"}
    d.update(extra)
    return d


def tool(name, **ti):
    return {"tool_name": name, "tool_input": ti}


# ---------------------------------------------------------------------------
# secrets_guard
# ---------------------------------------------------------------------------


class SecretsGuard(Base):
    def blocked(self, payload, **kw):
        code, out, err = run_hook("secrets_guard.py", payload, self.proj, **kw)
        self.assertEqual(code, 2, f"expected block, got {code}: {payload} {err}")
        return err

    def allowed(self, payload):
        code, out, err = run_hook("secrets_guard.py", payload, self.proj)
        self.assertEqual(code, 0, f"expected allow, got {code}: {payload} {err}")

    def test_read_env_blocked(self):
        self.blocked(tool("Read", file_path=os.path.join(self.proj, ".env")))

    def test_read_env_example_allowed(self):
        for n in (".env.example", ".env.sample", ".env.template"):
            self.allowed(tool("Read", file_path=os.path.join(self.proj, n)))

    def test_read_env_variants_blocked(self):
        for n in (".env.local", ".env.staging.local", ".env.production", ".env.development", "app/.env.prod.eu", "prod.env"):
            self.blocked(tool("Read", file_path=n))

    def test_key_and_cert_files_blocked(self):
        for n in ("server.pem", "certs/tls.key", "id_rsa", "~/.ssh/id_ed25519", "gcp-credentials.json", "secrets.yaml", "secrets.yml"):
            self.blocked(tool("Read", file_path=n))

    def test_public_key_and_normal_files_allowed(self):
        for n in ("id_rsa.pub", "src/app.py", "README.md", "config/settings.yaml", "docs/environment.md"):
            self.allowed(tool("Read", file_path=n))

    def test_write_edit_notebook_blocked(self):
        self.blocked(tool("Write", file_path=".env", content="A=1"))
        self.blocked(tool("Edit", file_path="x/.env.local", old_string="a", new_string="b"))
        self.blocked(tool("MultiEdit", file_path=".env.dev", edits=[]))
        self.blocked(tool("NotebookEdit", notebook_path="server.key", new_source="x"))

    def test_write_env_example_allowed(self):
        self.allowed(tool("Write", file_path=".env.example", content="API_KEY=\nDB_URL=\n"))

    def test_grep_glob_blocked(self):
        self.blocked(tool("Grep", pattern="KEY", glob=".env*"))
        self.blocked(tool("Grep", pattern="x", path=".env"))
        self.blocked(tool("Glob", pattern="**/*.pem"))
        self.blocked(tool("Glob", pattern="**/.env*"))

    def test_grep_glob_normal_allowed(self):
        self.allowed(tool("Grep", pattern="TODO", glob="*.py"))
        self.allowed(tool("Glob", pattern="**/*.*"))
        self.allowed(tool("Glob", pattern="src/**"))

    def test_protect_globs_from_config(self):
        self.config({"protect": ["secrets/*", "*.sqlite3", "**/vault/**"]})
        self.blocked(tool("Read", file_path=os.path.join(self.proj, "secrets", "a.txt")))
        self.blocked(tool("Read", file_path="data/journal.sqlite3"))
        self.blocked(tool("Edit", file_path=os.path.join(self.proj, "ops", "vault", "k.txt"), old_string="a", new_string="b"))
        self.allowed(tool("Read", file_path=os.path.join(self.proj, "docs", "a.txt")))
        self.blocked(bash("cat secrets/a.txt"))

    def test_protect_globs_allow_templates(self):
        self.config({"protect": ["config/**"]})
        self.blocked(tool("Edit", file_path=os.path.join(self.proj, "config", "config.yaml"), old_string="a", new_string="b"))
        self.allowed(tool("Edit", file_path=os.path.join(self.proj, "config", "config.example.yaml"), old_string="a", new_string="b"))
        self.allowed(tool("Read", file_path=os.path.join(self.proj, "config", "keys.sample.json")))

    def test_bash_cat_env_blocked(self):
        for c in ("cat .env", "head -n 3 .env.local", "grep KEY ./config/.env.production", "cp .env /tmp/x", "base64 server.key",
                  "less certs/a.pem", "sed -n 1p .env", "awk '{print}' .env", "type .env", "tail -f .env.dev",
                  "docker compose --env-file .env up", "source .env", ". .env", "cat < .env", "diff .env .env.example"):
            self.blocked(bash(c))

    def test_bash_cat_env_example_allowed(self):
        self.allowed(bash("cat .env.example"))
        self.allowed(bash("git add .env.example"))
        self.allowed(bash("cp .env.example .env.sample"))

    def test_bash_write_to_env_blocked(self):
        self.blocked(bash("echo FOO=1 > .env"))
        self.blocked(bash("echo FOO=1 >> .env.local"))
        self.blocked(bash("cat <<EOF > .env\nA=1\nEOF"))

    def test_bash_nested_and_obfuscated(self):
        self.blocked(bash('bash -c "cat .env"'))
        self.blocked(bash("echo $(cat .env)"))
        self.blocked(bash("cat .e*"))
        self.blocked(bash('cat ".e""nv"'))
        self.blocked(bash("f=.env; cat $f"))
        self.blocked(bash('python3 -c "print(open(\'.env\').read())"'))
        self.blocked(bash("cd app && cat .env"))
        self.blocked(bash("git show HEAD:.env"))
        self.blocked(bash("cat /proc/self/environ"))

    def test_bash_env_dumps_blocked(self):
        for c in ("env", "printenv", "printenv HOME", "set", "env | sort", "export", "export -p", "declare -x", "cd x && env"):
            self.blocked(bash(c))

    def test_bash_env_non_dumps_allowed(self):
        for c in ("env FOO=1 python x.py", "set -e", "export FOO=bar", "ls -la .env", "test -f .env && echo yes",
                  "git status", "git commit -m \"docs: explain .env handling\"", "echo 'see .pem files'", "npm run build",
                  "grep -r TODO src", "python3 -m pytest tests"):
            self.allowed(bash(c))

    def test_content_patterns_blocked_without_leaking(self):
        cases = {
            FAKE_GH: "GitHub",
            FAKE_GHPAT: "GitHub",
            FAKE_ANT: "Anthropic",
            FAKE_SK: "OpenAI",
            FAKE_AWS: "AWS",
            FAKE_SLACK: "Slack",
            FAKE_PEM: "private key",
            FAKE_GENERIC: "generic",
        }
        for secret, label in cases.items():
            err = self.blocked(tool("Write", file_path="notes.txt", content=f"hello\n{secret}\nbye"))
            self.assertNotIn(secret, err)
            self.assertNotIn(secret[:20], err)
            self.assertIn("secrets_guard", err, label)

    def test_content_edit_and_multiedit_blocked(self):
        self.blocked(tool("Edit", file_path="a.py", old_string="x", new_string=f"TOKEN = '{FAKE_GH}'"))
        self.blocked(tool("MultiEdit", file_path="a.py", edits=[{"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": FAKE_AWS}]))

    def test_content_placeholders_and_prose_allowed(self):
        self.allowed(tool("Write", file_path="a.md", content='api_key = "your-api-key-goes-here-1234567890"'))
        self.allowed(tool("Write", file_path="a.py", content="def risk_assessment_framework():\n    return 'task-queue'\n"))
        self.allowed(tool("Write", file_path="a.py", content="print('hello')\n"))

    def test_unparseable_input_fails_closed_only_when_relevant(self):
        code, _, err = run_hook("secrets_guard.py", None, self.proj, raw='{"tool_name": "Read", "file_path": ".env" <<broken')
        self.assertEqual(code, 2, err)
        code, _, _ = run_hook("secrets_guard.py", None, self.proj, raw="not json at all")
        self.assertEqual(code, 0)
        code, _, _ = run_hook("secrets_guard.py", None, self.proj, raw="")
        self.assertEqual(code, 0)


# ---------------------------------------------------------------------------
# git_gate
# ---------------------------------------------------------------------------


class GitGate(Base):
    def decision(self, cmd, expect_ask: bool, raw=None):
        code, out, err = run_hook("git_gate.py", bash(cmd, cwd=self.proj), self.proj, raw=raw)
        self.assertEqual(code, 0, err)
        self.assertNotIn('"allow"', out)
        if expect_ask:
            obj = json.loads(out)
            h = obj["hookSpecificOutput"]
            self.assertEqual(h["hookEventName"], "PreToolUse")
            self.assertEqual(h["permissionDecision"], "ask")
            self.assertTrue(h["permissionDecisionReason"])
        else:
            self.assertEqual(out.strip(), "", f"unexpected output for {cmd!r}: {out}")

    def test_default_policy_is_ask(self):
        self.decision('git commit -m "feat: x"', True)
        self.decision("git push origin main", True)
        self.decision("git status", False)
        self.decision("git log --oneline", False)

    def test_ask_policy_explicit(self):
        self.config({"git": "ask"})
        self.decision("git push", True)
        self.decision("git merge feature", True)
        self.decision("gh pr merge 5 --squash", True)

    def test_mentions_inside_strings_are_not_git_calls(self):
        self.decision('echo "git commit and git push later"', False)
        self.decision("grep -r 'git push' docs", False)

    def test_commit_policy(self):
        self.config({"git": "commit"})
        self.init_repo("feature/x")
        self.decision('git commit -m "feat: x"', False)
        self.decision("git push origin feature/x", True)
        self.decision("gh pr merge 5", True)
        self.decision("git merge other", False)

    def test_commit_policy_merge_into_main_asks(self):
        self.config({"git": "commit"})
        self.init_repo("main")
        self.decision("git merge other", True)

    def test_branch_policy_feature_branch(self):
        self.config({"git": "branch"})
        self.init_repo("feature/x")
        self.decision('git commit -m "feat: x"', False)
        self.decision("git push", False)
        self.decision("git push -u origin feature/x", False)
        self.decision("git push origin HEAD", False)
        self.decision("git merge main", False)

    def test_branch_policy_main_target_asks(self):
        self.config({"git": "branch"})
        self.init_repo("feature/x")
        self.decision("git push origin main", True)
        self.decision("git push origin HEAD:main", True)
        self.decision("git push origin feature/x:refs/heads/master", True)
        self.decision("git push --force origin feature/x", True)
        self.decision("git push --all", True)
        self.decision("gh pr merge 5", True)

    def test_branch_policy_on_main(self):
        self.config({"git": "branch"})
        self.init_repo("main")
        self.decision("git push", True)
        self.decision('git commit -m "feat: x"', True)
        self.decision("git merge feature", True)

    def test_branch_policy_unknown_branch_asks(self):
        self.config({"git": "branch"})  # project dir is not a git repo
        self.decision("git push", True)

    def test_full_policy_no_decision(self):
        self.config({"git": "full"})
        for c in ('git commit -m "feat: x"', "git push origin main", "gh pr merge 5", "git merge x"):
            self.decision(c, False)

    def test_invalid_config_asks(self):
        self.config("{ not json")
        self.decision('git commit -m "feat: x"', True)
        self.config({"git": "yolo"})
        self.decision("git push", True)

    def test_leaving_project_dir_asks(self):
        self.config({"git": "commit"})
        self.init_repo("feature/x")
        self.decision("cd / && git commit -m 'feat: x'", True)
        self.decision("git -C /somewhere/else commit -m 'feat: x'", True)
        self.decision("git --git-dir=/x/.git commit -m 'feat: x'", True)
        self.decision("cd sub && git commit -m 'feat: x'", False)

    def test_wrapped_and_chained_commands(self):
        self.decision("cd /tmp && git add a && git push", True)
        self.decision('bash -c "git push origin main"', True)
        self.decision("npm test && git commit -m 'feat: x'", True)

    def test_fail_closed_on_garbage_that_mentions_git(self):
        self.decision("", True, raw='{"tool_input": {"command": "git push"} <broken')
        self.decision("", False, raw="not json")
        self.decision("", False, raw='{"tool_name": "Read"}')


# ---------------------------------------------------------------------------
# commit_format
# ---------------------------------------------------------------------------


def asst(model, usage=None, **extra):
    e = {"type": "assistant", "message": {"model": model, "usage": usage or {"input_tokens": 1}}}
    e.update(extra)
    return e


class CommitFormat(Base):
    def run_commit(self, cmd, transcript=None):
        payload = bash(cmd, cwd=self.proj)
        if transcript:
            payload["transcript_path"] = transcript
        return run_hook("commit_format.py", payload, self.proj)

    def ok(self, cmd, transcript=None):
        code, out, err = self.run_commit(cmd, transcript)
        self.assertEqual(code, 0, f"{cmd!r}: {err}")

    def bad(self, cmd, transcript=None, contains=None):
        code, out, err = self.run_commit(cmd, transcript)
        self.assertEqual(code, 2, f"{cmd!r} should be blocked")
        if contains:
            self.assertIn(contains, err)
        return err

    def opus(self):
        return self.transcript([asst("claude-opus-5-5")])

    def test_good_commit_with_real_model(self):
        t = self.opus()
        self.ok('git commit -m "feat(auth): add login" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', t)

    def test_wrong_model_trailer_blocked_and_corrected(self):
        t = self.opus()
        err = self.bad('git commit -m "feat: x" -m "Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"', t)
        self.assertIn("Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>", err)

    def test_missing_trailer_blocked(self):
        self.bad('git commit -m "feat: x"', self.opus(), contains="Opus 5.5")

    def test_date_suffix_and_latest_model_wins(self):
        t = self.transcript([asst("claude-opus-5-5"), asst("claude-sonnet-5-20260101")])
        self.ok('git commit -m "fix: y" -m "Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"', t)
        self.bad('git commit -m "fix: y" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', t)

    def test_sidechain_and_synthetic_models_ignored(self):
        t = self.transcript([asst("claude-opus-5-5"), asst("claude-haiku-5-5", isSidechain=True)])
        self.ok('git commit -m "fix: y" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', t)
        t2 = self.transcript([asst("claude-fable-5-2"), asst("<synthetic>")], name="t2.jsonl")
        self.ok('git commit -m "fix: y" -m "Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>"', t2)

    def test_unknown_model_accepts_any_claude_trailer(self):
        self.ok('git commit -m "feat: x" -m "Co-Authored-By: Claude Whatever 9 <noreply@anthropic.com>"')
        self.ok('git commit -m "feat: x" -m "Co-Authored-By: Claude Whatever 9 <noreply@anthropic.com>"', os.path.join(self.tmp, "missing.jsonl"))
        self.bad('git commit -m "feat: x"')
        self.bad('git commit -m "feat: x" -m "Co-Authored-By: Someone <a@b.c>"')

    def test_model_name_mapping(self):
        f = commit_format.model_name
        self.assertEqual(f("claude-opus-5-5"), "Opus 5.5")
        self.assertEqual(f("claude-sonnet-5"), "Sonnet 5")
        self.assertEqual(f("claude-fable-5-2"), "Fable 5.2")
        self.assertEqual(f("claude-haiku-5-5"), "Haiku 5.5")
        self.assertEqual(f("claude-opus-5-5-20260301"), "Opus 5.5")
        self.assertEqual(f("claude-sonnet-5[1m]"), "Sonnet 5")
        self.assertEqual(f("claude-3-5-sonnet-20241022"), "Sonnet 3.5")

    def test_subject_checks(self):
        tr = '-m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"'
        t = self.opus()
        self.bad(f'git commit -m "update stuff" {tr}', t, contains="type(scope)")
        self.bad(f'git commit -m "feat: café menu" {tr}', t, contains="ASCII")
        self.bad(f'git commit -m "feat: {"x" * 80}" {tr}', t, contains="limit 72")
        self.bad(f'git commit -m "feat:no space" {tr}', t)
        self.ok(f'git commit -m "refactor(core)!: drop old api" {tr}', t)
        for typ in ("feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert"):
            self.ok(f'git commit -m "{typ}: ok" {tr}', t)

    def test_body_forbidden(self):
        t = self.opus()
        self.bad('git commit -m "feat: x" -m "This explains why." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', t, contains="body")
        self.bad('git commit -m "feat: x\n\nlong body here\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', t, contains="body")

    def test_heredoc_forms(self):
        t = self.opus()
        good = (
            'git commit -m "$(cat <<\'EOF\'\nfeat(api): add endpoint\n\n'
            'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\nEOF\n)"'
        )
        self.ok(good, t)
        bad = (
            'git commit -m "$(cat <<\'EOF\'\nadded an endpoint\n\n'
            'Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\nEOF\n)"'
        )
        self.bad(bad, t, contains="type(scope)")
        stdin_form = 'git commit -F - <<\'EOF\'\nfeat: x\n\nCo-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>\nEOF'
        self.bad(stdin_form, t, contains="Opus 5.5")
        self.ok("git add a && " + good, t)

    def test_no_verify_forbidden(self):
        t = self.opus()
        tr = '-m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"'
        self.bad(f'git commit --no-verify -m "feat: x" {tr}', t, contains="no-verify")
        self.bad(f'git commit -n -m "feat: x" {tr}', t, contains="no-verify")
        self.bad(f'git commit -m "feat: x" {tr} --no-verify', t)
        self.ok(f'git commit -am "feat: x" {tr}', t)

    def test_unparseable_messages_pass(self):
        self.ok("git commit -F msg.txt")
        self.ok("git commit")
        self.ok("git commit --amend --no-edit")
        self.ok('git commit -m "$MSG"')
        self.ok("git commit -C HEAD~1")

    def test_non_commit_commands_ignored(self):
        self.ok("git status")
        self.ok('echo "git commit -m bad"')
        self.ok("git push origin main")
        self.ok("ls")

    def test_chained_commits_each_checked(self):
        t = self.opus()
        tr = '-m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"'
        self.ok(f'git commit -m "feat: a" {tr} && git commit -m "fix: b" {tr}', t)
        self.bad(f'git commit -m "feat: a" {tr} && git commit -m "oops" {tr}', t)

    def test_config_forbidden_trailer(self):
        self.config({"commit": {"trailer": "forbidden"}})
        self.ok('git commit -m "feat: x"')
        self.bad('git commit -m "feat: x" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"', contains="forbidden")

    def test_config_optional_trailer_and_non_conventional(self):
        self.config({"commit": {"trailer": "optional", "conventional": False, "maxSubject": 30}})
        self.ok('git commit -m "update stuff"')
        self.bad('git commit -m "update stuff and then some more things happen"', contains="limit 30")

    def test_invalid_config_uses_defaults(self):
        self.config("{ broken")
        self.bad('git commit -m "update stuff"')

    def test_fail_open_on_garbage(self):
        code, _, _ = run_hook("commit_format.py", None, self.proj, raw="{{ git commit nonsense")
        self.assertEqual(code, 0)


# ---------------------------------------------------------------------------
# context_guard
# ---------------------------------------------------------------------------


class ContextGuard(Base):
    def usage_transcript(self, total, name="c.jsonl"):
        return self.transcript(
            [
                {"type": "user", "message": {"content": "hi"}},
                asst("claude-opus-5-5", {"input_tokens": 10, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": total - 1010}),
            ],
            name=name,
        )

    def fire(self, transcript, session="sess-1", event="UserPromptSubmit", prompt=None):
        payload = {"hook_event_name": event, "session_id": session, "transcript_path": transcript, "cwd": self.proj}
        if prompt is not None:
            payload["prompt"] = prompt
        code, out, err = run_hook("context_guard.py", payload, self.proj)
        self.assertEqual(code, 0, err)
        return json.loads(out) if out.strip() else None

    def test_below_soft_silent(self):
        self.assertIsNone(self.fire(self.usage_transcript(100_000)))

    def test_soft_fires_once(self):
        t = self.usage_transcript(210_000)
        r = self.fire(t)
        h = r["hookSpecificOutput"]
        self.assertEqual(h["hookEventName"], "UserPromptSubmit")
        self.assertIn("Context 210k", h["additionalContext"])
        self.assertIn("finishing up to 250k", h["additionalContext"])
        self.assertIn("wrap", h["additionalContext"])
        self.assertIsNone(self.fire(t))

    def test_hard_fires_once_and_after_soft(self):
        self.assertIsNotNone(self.fire(self.usage_transcript(210_000)))
        t = self.usage_transcript(260_000)
        r = self.fire(t)
        self.assertIn("260k", r["hookSpecificOutput"]["additionalContext"])
        self.assertIn("stop and wrap now", r["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.fire(t))

    def test_hard_directly_skips_soft_message(self):
        r = self.fire(self.usage_transcript(270_000), session="direct")
        self.assertIn("stop and wrap now", r["hookSpecificOutput"]["additionalContext"])
        self.assertIsNone(self.fire(self.usage_transcript(230_000), session="direct"))

    def test_post_tool_use_event_name(self):
        r = self.fire(self.usage_transcript(220_000), session="p", event="PostToolUse")
        self.assertEqual(r["hookSpecificOutput"]["hookEventName"], "PostToolUse")

    def test_sessions_are_independent(self):
        t = self.usage_transcript(220_000)
        self.assertIsNotNone(self.fire(t, session="a"))
        self.assertIsNotNone(self.fire(t, session="b"))
        self.assertIsNone(self.fire(t, session="a"))

    def test_reset_after_compact(self):
        self.assertIsNotNone(self.fire(self.usage_transcript(220_000)))
        self.assertIsNone(self.fire(self.usage_transcript(50_000)))
        self.assertIsNotNone(self.fire(self.usage_transcript(220_000)))

    def test_work_until_done_silences_until_300k(self):
        phrases = ("Work until it's done", "keep going till finished", "працюємо до кінця", "Працюй, поки не закінчиш")
        for i, phrase in enumerate(phrases):
            s = f"keep-{i}"
            self.assertIsNone(self.fire(self.usage_transcript(50_000), session=s, prompt=phrase), phrase)
            self.assertIsNone(self.fire(self.usage_transcript(260_000), session=s, event="PostToolUse"), phrase)
            t = self.usage_transcript(310_000)
            r = self.fire(t, session=s)
            self.assertIn("stop and wrap now", r["hookSpecificOutput"]["additionalContext"], phrase)
            self.assertIsNone(self.fire(t, session=s), phrase)

    def test_work_until_done_survives_reset(self):
        self.fire(self.usage_transcript(50_000), prompt="work until done")
        self.assertIsNotNone(self.fire(self.usage_transcript(310_000)))
        self.assertIsNone(self.fire(self.usage_transcript(50_000)))
        self.assertIsNone(self.fire(self.usage_transcript(260_000)))

    def test_ordinary_prompt_keeps_normal_thresholds(self):
        for i, phrase in enumerate(("зроби звіт до кінця тижня", "is the work done?", "прочитай файл до кінця")):
            r = self.fire(self.usage_transcript(220_000), session=f"n-{i}", prompt=phrase)
            self.assertIsNotNone(r, phrase)

    def test_config_thresholds(self):
        self.config({"context": {"soft": 100000, "hard": 150000}})
        r = self.fire(self.usage_transcript(120_000))
        self.assertIn("≥ 100k", r["hookSpecificOutput"]["additionalContext"])
        self.assertIn("150k", r["hookSpecificOutput"]["additionalContext"])

    def test_sidechain_and_zero_usage_skipped(self):
        t = self.transcript(
            [
                asst("claude-opus-5-5", {"input_tokens": 1, "cache_read_input_tokens": 380_000}),
                asst("claude-haiku-5-5", {"input_tokens": 5}, isSidechain=True),
                asst("<synthetic>", {"input_tokens": 0}),
            ]
        )
        self.assertIsNotNone(self.fire(t))

    def test_never_blocks_and_fails_open(self):
        for raw in ("", "garbage", json.dumps({"transcript_path": "/no/such/file"}), json.dumps({"transcript_path": 5})):
            code, out, _ = run_hook("context_guard.py", None, self.proj, raw=raw)
            self.assertEqual(code, 0)
            self.assertEqual(out.strip(), "")


# ---------------------------------------------------------------------------
# interim_text
# ---------------------------------------------------------------------------


def u_prompt(text):
    return {"type": "user", "message": {"content": text}}


def a_block(block, **extra):
    e = {"type": "assistant", "message": {"content": [block]}}
    e.update(extra)
    return e


def a_text(text):
    return a_block({"type": "text", "text": text})


def a_tool(n="1"):
    return a_block({"type": "tool_use", "id": n, "name": "Read", "input": {}})


def u_result(n="1"):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": n, "content": "ok"}]}}


class InterimText(Base):
    def fire(self, entries, prompt="next task"):
        payload = {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "session_id": "s", "cwd": self.proj}
        if entries is not None:
            payload["transcript_path"] = self.transcript(entries)
        code, out, err = run_hook("interim_text.py", payload, self.proj)
        self.assertEqual(code, 0, err)
        if not out.strip():
            return None
        h = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(h["hookEventName"], "UserPromptSubmit")
        return h["additionalContext"]

    def test_text_between_tool_calls_triggers_reminder(self):
        ctx = self.fire([
            u_prompt("do it"), a_text("Let me look at the config first."), a_tool("1"), u_result("1"),
            a_text("Now reading the second file"), a_tool("2"), u_result("2"), a_text("Done: all fixed."),
        ])
        self.assertIn("Last reply talked between tool calls", ctx)
        self.assertIn("Let me look at the config first.", ctx)
        self.assertIn("silent between tool calls; report only when a block is done", ctx)

    def test_quote_is_cut_to_60_chars(self):
        ctx = self.fire([u_prompt("x"), a_text("A" * 100), a_tool(), u_result(), a_text("summary")])
        self.assertIn('("' + "A" * 60 + '")', ctx)
        self.assertNotIn("A" * 61, ctx)

    def test_summary_after_last_tool_call_is_allowed(self):
        self.assertIsNone(self.fire([u_prompt("x"), a_tool("1"), u_result("1"), a_tool("2"), u_result("2"), a_text("All done, here is the summary.")]))

    def test_nonempty_thinking_counts_empty_does_not(self):
        ctx = self.fire([u_prompt("x"), a_block({"type": "thinking", "thinking": "narrating what I do next"}), a_tool(), u_result(), a_text("done")])
        self.assertIn("narrating what I do next", ctx)
        self.assertIsNone(self.fire([u_prompt("x"), a_block({"type": "thinking", "thinking": ""}), a_tool(), u_result(), a_text("done")]))

    def test_only_the_last_turn_counts(self):
        entries = [u_prompt("old"), a_text("old chatter"), a_tool("1"), u_result("1"), a_text("old done"), u_prompt("new"), a_tool("2"), u_result("2"), a_text("new done")]
        self.assertIsNone(self.fire(entries))

    def test_new_prompt_already_in_transcript(self):
        entries = [u_prompt("old"), a_text("chatter"), a_tool("1"), u_result("1"), a_text("done"), u_prompt("the new prompt")]
        ctx = self.fire(entries)
        self.assertIn("chatter", ctx)

    def test_sidechain_ignored(self):
        self.assertIsNone(self.fire([u_prompt("x"), a_block({"type": "text", "text": "agent talk"}, isSidechain=True), a_tool(), u_result(), a_text("done")]))

    def test_begin_prompt_gets_kickoff_note(self):
        ctx = self.fire(None, prompt="Begin")
        self.assertEqual(ctx, "Begin: say in one line what this session will do and what you need from the user, then work silently.")
        ctx = self.fire(None, prompt="  begin please")
        self.assertIn("Begin:", ctx)
        self.assertIsNone(self.fire(None, prompt="beginning of the file looks off"))

    def test_previous_turn_started_by_begin_may_have_one_intro_line(self):
        entries = [u_prompt("begin"), a_text("Session 3: tests. I need nothing."), a_tool(), u_result(), a_text("done")]
        self.assertIsNone(self.fire(entries))
        entries2 = [u_prompt("begin"), a_text("Session 3: tests."), a_tool("1"), u_result("1"), a_text("chatter"), a_tool("2"), u_result("2"), a_text("done")]
        self.assertIn("chatter", self.fire(entries2))

    def test_both_notes_together(self):
        ctx = self.fire([u_prompt("x"), a_text("chat"), a_tool(), u_result(), a_text("done")], prompt="begin")
        self.assertIn("Last reply talked", ctx)
        self.assertIn("Begin:", ctx)

    def test_fails_open(self):
        for raw in ("", "garbage", json.dumps({"transcript_path": "/no/such", "prompt": "hi"}), json.dumps({"transcript_path": 7})):
            code, out, _ = run_hook("interim_text.py", None, self.proj, raw=raw)
            self.assertEqual(code, 0)
            self.assertEqual(out.strip(), "")

# ---------------------------------------------------------------------------
# dispatchers: pre_tool.py and user_prompt.py
# ---------------------------------------------------------------------------

TRAILER = '-m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"'


class PreToolDispatcher(Base):
    def call(self, payload, raw=None):
        return run_hook("pre_tool.py", payload, self.proj, raw=raw)

    def test_normal_read_passes_silently(self):
        code, out, err = self.call(tool("Read", file_path="src/app.py"))
        self.assertEqual((code, out.strip()), (0, ""))

    def test_secret_file_blocks(self):
        code, out, err = self.call(tool("Read", file_path=".env"))
        self.assertEqual(code, 2)
        self.assertIn("secrets_guard", err)

    def test_content_secret_blocks(self):
        code, _, err = self.call(tool("Write", file_path="n.txt", content=f"x\n{FAKE_GH}\n"))
        self.assertEqual(code, 2)
        self.assertNotIn(FAKE_GH, err)

    def test_bash_ls_passes_silently(self):
        code, out, _ = self.call(bash("ls -la"))
        self.assertEqual((code, out.strip()), (0, ""))

    def test_git_push_asks(self):
        code, out, _ = self.call(bash("git push origin main", cwd=self.proj))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "ask")

    def test_commit_with_bad_message_blocks_even_though_git_gate_asks(self):
        code, out, err = self.call(bash('git commit -m "update stuff"', cwd=self.proj))
        self.assertEqual(code, 2)
        self.assertIn("commit_format", err)
        self.assertEqual(out.strip(), "")

    def test_good_commit_asks_only(self):
        t = self.transcript([asst("claude-opus-5-5")])
        payload = bash(f'git commit -m "feat: x" {TRAILER}', cwd=self.proj, transcript_path=t)
        code, out, err = self.call(payload)
        self.assertEqual(code, 0, err)
        self.assertIn("git commit needs confirmation", json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"])

    def test_good_commit_full_policy_is_silent(self):
        self.config({"git": "full"})
        t = self.transcript([asst("claude-opus-5-5")])
        code, out, err = self.call(bash(f'git commit -m "feat: x" {TRAILER}', cwd=self.proj, transcript_path=t))
        self.assertEqual((code, out.strip()), (0, ""))

    def test_secret_and_git_in_one_command_blocks_with_secret_reason(self):
        code, out, err = self.call(bash("cat .env && git push", cwd=self.proj))
        self.assertEqual(code, 2)
        self.assertIn("secrets_guard", err)

    def test_wrong_model_trailer_blocks_with_correction(self):
        t = self.transcript([asst("claude-opus-5-5")])
        cmd = 'git commit -m "feat: x" -m "Co-Authored-By: Claude Sonnet 5 <noreply@anthropic.com>"'
        code, _, err = self.call(bash(cmd, cwd=self.proj, transcript_path=t))
        self.assertEqual(code, 2)
        self.assertIn("Claude Opus 5.5", err)

    def test_unparseable_input_fail_closed(self):
        self.assertEqual(self.call(None, raw='{"tool_input": {"file_path": ".env"} <<')[0], 2)
        code, out, _ = self.call(None, raw='{"tool_input": {"command": "git push"} <<')
        self.assertEqual(code, 0)
        self.assertIn('"ask"', out)
        self.assertEqual(self.call(None, raw="garbage")[0], 0)

    def test_gh_pr_merge_asks(self):
        code, out, _ = self.call(bash("gh pr merge 3", cwd=self.proj))
        self.assertEqual(code, 0)
        self.assertIn("gh pr merge", out)


class UserPromptDispatcher(Base):
    def fire(self, entries, prompt="next", session="d1"):
        payload = {"hook_event_name": "UserPromptSubmit", "prompt": prompt, "session_id": session, "cwd": self.proj}
        if entries is not None:
            payload["transcript_path"] = self.transcript(entries)
        code, out, err = run_hook("user_prompt.py", payload, self.proj)
        self.assertEqual(code, 0, err)
        return json.loads(out)["hookSpecificOutput"] if out.strip() else None

    def test_silent_when_nothing_to_say(self):
        self.assertIsNone(self.fire([u_prompt("x"), asst("claude-opus-5-5", {"input_tokens": 1000}), a_tool(), u_result(), a_text("done")]))

    def test_context_and_interim_texts_are_combined(self):
        entries = [u_prompt("x"), a_text("chatter"), a_tool(), u_result(), asst("claude-opus-5-5", {"input_tokens": 10, "cache_read_input_tokens": 370_000})]
        h = self.fire(entries)
        self.assertEqual(h["hookEventName"], "UserPromptSubmit")
        self.assertIn("Context 370k", h["additionalContext"])
        self.assertIn("Last reply talked between tool calls", h["additionalContext"])

    def test_begin_note(self):
        h = self.fire(None, prompt="begin")
        self.assertIn("Begin:", h["additionalContext"])

    def test_fail_open(self):
        for raw in ("", "junk", "[]", json.dumps({"transcript_path": "/nope", "prompt": "x"})):
            code, out, _ = run_hook("user_prompt.py", None, self.proj, raw=raw)
            self.assertEqual((code, out.strip()), (0, ""))


class BigTranscript(Base):
    def test_tail_only_read_of_large_transcript(self):
        path = os.path.join(self.tmp, "big.jsonl")
        filler = json.dumps(asst("claude-opus-5-5", {"input_tokens": 5})) + "\n"
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(filler * 55_000)  # ~5 MB, usage far below the threshold
            fh.write(json.dumps(asst("claude-sonnet-5", {"input_tokens": 1, "cache_read_input_tokens": 390_000})) + "\n")
        payload = {"hook_event_name": "UserPromptSubmit", "prompt": "hi", "session_id": "big", "transcript_path": path, "cwd": self.proj}
        code, out, err = run_hook("user_prompt.py", payload, self.proj)
        self.assertEqual(code, 0, err)
        self.assertIn("Context 390k", out)
        self.assertGreater(os.path.getsize(path), 4_000_000)


# ---------------------------------------------------------------------------
# plugin structure
# ---------------------------------------------------------------------------


class Structure(unittest.TestCase):
    def test_hooks_json_points_to_existing_scripts(self):
        data = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        import re

        cmds = [h["command"] for groups in data["hooks"].values() for g in groups for h in g["hooks"]]
        self.assertEqual(len(cmds), 3)
        for c in cmds:
            m = re.search(r"\$\{CLAUDE_PLUGIN_ROOT\}/(hooks/[\w.]+\.py)", c)
            self.assertTrue(m, c)
            self.assertTrue((PLUGIN / m.group(1)).is_file(), c)
            self.assertIn("${DEVFLOW_PYTHON:-python3}", c)
            self.assertIn(" -I -S ", c)
        for groups in data["hooks"].values():
            for g in groups:
                for h in g["hooks"]:
                    self.assertIn("timeout", h)

    def test_hot_read_tools_spawn_no_hook(self):
        # Read/Grep/Glob are the most frequent tools; a hook process on each costs ~0.8 s.
        # Read-side secret protection is done by permission deny rules (see README).
        data = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        for event in ("PreToolUse", "PostToolUse"):
            for g in data["hooks"][event]:
                tools = set(g.get("matcher", "*").split("|"))
                self.assertTrue(tools.isdisjoint({"Read", "Grep", "Glob", "*", ""}), (event, g.get("matcher")))

    def test_descriptions_within_130_chars(self):
        import re

        files = list((PLUGIN / "skills").glob("*/SKILL.md")) + list((PLUGIN / "agents").glob("*.md"))
        self.assertGreaterEqual(len(files), 7)
        for f in files:
            m = re.search(r"^description:\s*(.+)$", f.read_text(encoding="utf-8"), re.M)
            self.assertTrue(m, f)
            self.assertLessEqual(len(m.group(1).strip()), 130, f.name)

    def test_guards_fail_closed_and_engines_set(self):
        # A PreToolUse guard that cannot start or times out must block, not let the call through.
        # Prompt/PostToolUse hooks stay fail-open: blocking every prompt on a broken hook is worse.
        data = json.loads((HOOKS / "hooks.json").read_text(encoding="utf-8"))
        for event, groups in data["hooks"].items():
            for g in groups:
                for h in g["hooks"]:
                    if event == "PreToolUse":
                        self.assertEqual(h.get("onFailure"), "block", event)
                    else:
                        self.assertNotIn("onFailure", h, event)
        manifest = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest.get("engines"), {"claude-code": ">=2.1.323"})

    def test_wrap_is_short_and_adaptive(self):
        # Users found the fixed 8-step wrap too long: core steps always, the rest only on a trigger.
        wrap = (PLUGIN / "skills" / "wrap" / "SKILL.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(wrap.splitlines()), 60)
        self.assertGreaterEqual(wrap.count("Only if"), 4)
        self.assertIn("No agents, no audits", wrap)

    def test_wrap_asks_before_closing(self):
        # begin and the model itself must not close a session silently: wrap commits
        # (and pushes under the `branch`/`full` policies), so the user confirms first.
        begin = (PLUGIN / "skills" / "begin" / "SKILL.md").read_text(encoding="utf-8")
        wrap = (PLUGIN / "skills" / "wrap" / "SKILL.md").read_text(encoding="utf-8")
        finish = begin.split("## 5. Finish", 1)[1]
        self.assertIn("Close the session now?", finish)
        self.assertIn("Close the session now?", wrap.split("## 1.", 1)[0])

    def test_manifest_has_no_email(self):
        text = (PLUGIN / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        self.assertNotIn("email", text)
        self.assertEqual(json.loads(text)["name"], "devflow")

    def test_audit_script_runs(self):
        p = subprocess.run([sys.executable, str(PLUGIN / "skills" / "audit-setup" / "scripts" / "audit.py"), str(PLUGIN / "tests")], capture_output=True, text=True, timeout=60)
        self.assertIn("Estimated startup tokens", p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
