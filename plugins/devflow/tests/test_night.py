#!/usr/bin/env python3
"""Tests for plugins/devflow/skills/night/scripts/night.py (local bare repos, no network)."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "skills" / "night" / "scripts" / "night.py"
sys.path.insert(0, str(SCRIPT.parent))

import night  # noqa: E402

GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}

SPEC = """files: src/a.py, tests/test_a.py
verify: python -m unittest tests.test_a
kind: tests
risk: low
---
Add tests for parse_date in src/a.py.
Done when: the new tests pass and fail on a broken parse_date.
"""


def run(*args, cwd, env=None):
    p = subprocess.run(list(args), cwd=cwd, capture_output=True, text=True, env=env)
    if p.returncode != 0:
        raise AssertionError(f"{args}: {p.stderr}")
    return p.stdout


class SpecTests(unittest.TestCase):
    def test_parse_and_render_round_trip(self):
        fields, body = night.parse_spec(SPEC)
        night.validate(fields, body)
        self.assertEqual(fields["kind"], "tests")
        self.assertEqual(night.parse_spec(night.render(fields, body)), (fields, body))

    def test_missing_fields_and_bad_values(self):
        fields, body = night.parse_spec("model: gpt\nfoo: 1\n---\n")
        with self.assertRaises(night.NightError) as e:
            night.validate(fields, body)
        msg = str(e.exception)
        for part in ("files", "verify", "goal", "model", "unknown keys"):
            self.assertIn(part, msg)

    def test_opus_needs_a_reason(self):
        fields, body = night.parse_spec(SPEC.replace("kind: tests", "model: opus"))
        with self.assertRaises(night.NightError) as e:
            night.validate(fields, body)
        self.assertIn("model_why", str(e.exception))
        fields["model_why"] = "fifteen long texts, wording quality is the point"
        night.validate(fields, body)
        self.assertIn("model_why: fifteen", night.render(fields, body))

    def test_no_separator(self):
        with self.assertRaises(night.NightError):
            night.parse_spec("files: a.py\nverify: x\n")

    def test_scan(self):
        self.assertEqual(night.scan("user@example.com 203.0.113.5 10.0.0.1 version 1.2.3.4a"), [])
        hits = night.scan("mail someone@mail.invalid host 8.8.8.8 key ghp_" + "a" * 30 + " Surnameplaceholder",
                          extra=["surnameplaceholder"])
        self.assertEqual(len(hits), 4, hits)

    def test_slug(self):
        self.assertEqual(night.slug("\nAdd tests for parse_date in src/a.py."), "add-tests-for-parse-date-in")


class QueueFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.env = {**os.environ, **GIT_ENV,
                    "NIGHT_QUEUE_REPO": str(t / "queue.git"), "NIGHT_QUEUE_CACHE": str(t / "cache")}
        self.env.pop("NIGHT_SCRUB_FILE", None)
        for name in ("queue", "proj"):
            run("git", "init", "-q", "--bare", "-b", "main", str(t / f"{name}.git"), cwd=t, env=self.env)
            seed = t / f"{name}-seed"
            run("git", "clone", "-q", str(t / f"{name}.git"), str(seed), cwd=t, env=self.env)
            (seed / "README.md").write_text("x\n")
            run("git", "add", "README.md", cwd=seed, env=self.env)
            run("git", "commit", "-q", "-m", "init", cwd=seed, env=self.env)
            run("git", "push", "-q", "origin", "HEAD:main", cwd=seed, env=self.env)
        self.proj = t / "proj-seed"
        self.spec = t / "spec.md"
        self.spec.write_text(SPEC)

    def tearDown(self):
        self.tmp.cleanup()

    def night(self, *args, ok=True):
        p = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=self.proj,
                           capture_output=True, text=True, env=self.env)
        if ok and p.returncode != 0:
            raise AssertionError(p.stderr)
        return p

    def test_add_list_status_cancel(self):
        out = self.night("add", str(self.spec), "--first").stdout
        task_id = out.split()[-1]
        self.assertFalse(self.spec.exists(), "spec file is deleted after queueing")
        check = Path(self.tmp.name) / "check"
        run("git", "clone", "-q", self.env["NIGHT_QUEUE_REPO"], str(check), cwd=self.tmp.name, env=self.env)
        fields, _ = night.parse_spec((check / "queue" / "open" / f"{task_id}.md").read_text())
        self.assertEqual((fields["repo"], fields["base"], fields["model"], fields["risk"]),
                         ("proj", "main", "sonnet", "low"))
        self.assertEqual(len(fields["after"]), 40)
        self.assertIn(task_id, self.night("list").stdout)
        self.assertEqual(self.night("status").stdout.strip(), "night tasks still queued: 1")
        self.night("cancel", task_id)
        self.assertIn("no open night tasks", self.night("list").stdout)
        self.assertEqual(self.night("status").stdout, "")

    def test_machine(self):
        p = self.night("machine", ok=False)
        self.assertEqual((p.returncode, p.stdout.split(":")[0]), (1, "unknown"))
        self.put({"metrics/machine.md": "# Night machine\n\n- Commands: uv, ffmpeg.\n"})
        self.assertIn("Commands: uv, ffmpeg.", self.night("machine").stdout)

    def test_first_task_of_a_repo_needs_first(self):
        p = self.night("add", str(self.spec), ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("token covers this repo", p.stderr)
        self.assertTrue(self.spec.exists())
        self.put({"queue/done/d.md": self.task(extra="pr: https://example.com/pr/1\n")})
        self.assertIn("queued", self.night("add", str(self.spec)).stdout)

    def test_unpushed_head_is_refused(self):
        (self.proj / "b.txt").write_text("y\n")
        run("git", "add", "b.txt", cwd=self.proj, env=self.env)
        run("git", "commit", "-q", "-m", "local", cwd=self.proj, env=self.env)
        p = self.night("add", str(self.spec), ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("push it first", p.stderr)
        self.assertTrue(self.spec.exists())

    def test_personal_data_is_refused(self):
        self.spec.write_text(SPEC + "Ask someone@mail.invalid\n")
        p = self.night("add", str(self.spec), ok=False)
        self.assertIn("must not leave", p.stderr)

    def put(self, files):
        """Push files into the queue repo the way the runner does: {relative path: text}."""
        t = Path(self.tmp.name)
        work = t / "runner"
        if not work.exists():
            run("git", "clone", "-q", self.env["NIGHT_QUEUE_REPO"], str(work), cwd=t, env=self.env)
        run("git", "pull", "-q", cwd=work, env=self.env)
        for rel, text in files.items():
            (work / rel).parent.mkdir(parents=True, exist_ok=True)
            (work / rel).write_text(text)
            run("git", "add", rel, cwd=work, env=self.env)
        run("git", "commit", "-q", "-m", "runner", cwd=work, env=self.env)
        run("git", "push", "-q", "origin", "HEAD:main", cwd=work, env=self.env)

    def task(self, priority="2", extra=""):
        return f"repo: proj\nfiles: a.py, b.py\nverify: x\npriority: {priority}\n{extra}---\nGoal\n"

    def forecast(self, account="vzinko", age_h=1, max_prs=2):
        return json.dumps({"night": "2026-12-23", "computed": int(time.time() - age_h * 3600),
                           "account": account, "reasons": {"vzinko": "ahead of pace"}, "max_prs": max_prs})

    def test_status_running_and_did_not_run(self):
        self.put({"queue/running/t1.md": self.task(extra="started: 2026-12-23 00:05 on vzinko\n"),
                  "queue/open/t2.md": self.task(extra="waiting: 2026-12-23 the night window ended\n"),
                  "queue/open/t3.md": self.task()})
        out = self.night("status").stdout.splitlines()
        self.assertEqual(out, ["night RUNNING now t1 (started 2026-12-23 00:05 on vzinko): do not touch a.py, b.py",
                               "night DID NOT RUN t2: 2026-12-23 the night window ended",
                               "night tasks still queued: 1"])
        self.assertIn("RUNNING now", self.night("list").stdout)

    def test_cancel_refuses_running(self):
        self.put({"queue/running/t1.md": self.task()})
        p = self.night("cancel", "t1", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("running on the night machine", p.stderr)

    def test_fits(self):
        self.put({"metrics/forecast.json": self.forecast(), "queue/open/t1.md": self.task("1"),
                  "queue/open/t2.md": self.task("2"), "queue/open/t3.md": self.task("2")})
        p = self.night("fits")
        self.assertEqual(p.returncode, 0)
        self.assertTrue(p.stdout.startswith("fits tonight: 1 tasks before it"), p.stdout)
        p = self.night("fits", "--priority", "2", ok=False)
        self.assertTrue(p.stdout.startswith("does not fit: 3 tasks run before it"), p.stdout)

    def test_fits_no_room_stale_or_missing(self):
        self.assertTrue(self.night("fits", ok=False).stdout.startswith("unknown: no forecast"))
        self.put({"metrics/forecast.json": self.forecast(account=None)})
        self.assertIn("no account has room tonight (vzinko: ahead of pace)", self.night("fits", ok=False).stdout)
        self.put({"metrics/forecast.json": self.forecast(age_h=30)})
        self.assertTrue(self.night("fits", ok=False).stdout.startswith("unknown: the forecast is 30 h old"))

    def test_where(self):
        self.put({"queue/running/r.md": self.task(extra="started: 2026-12-23 00:05 on vzinko\n"),
                  "queue/open/o.md": self.task(extra="waiting: 2026-12-23 the night window ended\n"),
                  "queue/open/q.md": self.task(),
                  "queue/failed/f.md": self.task(extra="reason: verify failed: 1 test\n"),
                  "queue/done/d.md": self.task(extra="pr: https://example.com/pr/1\n")})
        old = night.pr_state
        night.pr_state = lambda url: "MERGED"      # in-process: no gh call
        try:
            import contextlib
            import io
            buf = io.StringIO()
            os.environ.update(NIGHT_QUEUE_REPO=self.env["NIGHT_QUEUE_REPO"],
                              NIGHT_QUEUE_CACHE=self.env["NIGHT_QUEUE_CACHE"])
            with contextlib.redirect_stdout(buf):
                night.cmd_where(["r", "o", "q", "f", "d", "gone"])
        finally:
            night.pr_state = old
            os.environ.pop("NIGHT_QUEUE_REPO", None)
            os.environ.pop("NIGHT_QUEUE_CACHE", None)
        self.assertEqual(buf.getvalue().splitlines(),
                         ["r running started 2026-12-23 00:05 on vzinko",
                          "o open waiting: 2026-12-23 the night window ended",
                          "q open",
                          "f failed: verify failed: 1 test",
                          "d done https://example.com/pr/1 MERGED",
                          "gone none"])

    def test_status_silent_without_queue(self):
        self.env.pop("NIGHT_QUEUE_REPO")
        self.assertEqual(self.night("status").stdout, "")


if __name__ == "__main__":
    unittest.main()
