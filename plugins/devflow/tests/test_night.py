#!/usr/bin/env python3
"""Tests for plugins/devflow/skills/night/scripts/night.py (local bare repos, no network)."""

import os
import subprocess
import sys
import tempfile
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
        out = self.night("add", str(self.spec)).stdout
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

    def test_status_silent_without_queue(self):
        self.env.pop("NIGHT_QUEUE_REPO")
        self.assertEqual(self.night("status").stdout, "")


if __name__ == "__main__":
    unittest.main()
