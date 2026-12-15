#!/usr/bin/env python3
"""Unit tests for relay. No network, no real coding CLI."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
import core  # noqa: E402
import lanes  # noqa: E402
import relay  # noqa: E402

NOW = datetime(2026, 12, 11, 15, 30, tzinfo=timezone.utc)  # a Friday


def at(*a):
    return datetime(*a, tzinfo=timezone.utc)


def lane(id="x", window="day", amount=50, tier="A", privacy="no-train", **kw):
    return {"id": id, "tier": tier, "privacy": privacy, "limit": {"window": window, "amount": amount}, **kw}


def call(lane_id="x", ts=NOW, **kw):
    return {"lane": lane_id, "ts": ts.isoformat(), **kw}


class Windows(unittest.TestCase):
    def test_each_window_type(self):
        cases = {
            "hour": (at(2026, 12, 11, 15), at(2026, 12, 11, 16)),
            "day": (at(2026, 12, 11), at(2026, 12, 12)),
            "week": (at(2026, 12, 7), at(2026, 12, 14)),
            "month": (at(2026, 12, 1), at(2027, 1, 1)),
            "unknown": (None, None),
        }
        for w, (start, reset) in cases.items():
            with self.subTest(w):
                self.assertEqual(core.window_start(w, NOW), start)
                self.assertEqual(core.next_reset(w, NOW), reset)


class Ledger(unittest.TestCase):
    def test_remaining_counts_only_current_window(self):
        log = [call(ts=at(2026, 12, 10, 9)), call(used=3), call(), call("other")]
        self.assertEqual(core.remaining(lane(), log, NOW), 46)

    def test_remaining_unknown(self):
        self.assertIsNone(core.remaining(lane(window="unknown"), [], NOW))
        self.assertIsNone(core.remaining(lane(amount=None), [], NOW))

    def test_429_blocks_until_reset(self):
        self.assertEqual(core.exhausted_until(lane(), [call(http_429=True)], NOW), at(2026, 12, 12))

    def test_429_unknown_reset_backs_off(self):
        log = [call(http_429=True)] * 3
        self.assertEqual(core.exhausted_until(lane(window="unknown"), log, NOW), at(2026, 12, 11, 19, 30))
        self.assertEqual(core.exhausted_until(lane(window="unknown"), log * 4, NOW), at(2026, 12, 12, 15, 30))

    def test_success_clears_429(self):
        self.assertIsNone(core.exhausted_until(lane(), [call(http_429=True), call()], NOW))


class Bench(unittest.TestCase):
    def fails(self, n, ts=NOW):
        return [call(ts=ts, infra=True)] * n

    def test_pause_starts_at_threshold(self):
        self.assertIsNone(core.benched_until(lane(), self.fails(2), NOW))
        self.assertEqual(core.benched_until(lane(), self.fails(3), NOW), at(2026, 12, 11, 16))

    def test_pause_doubles_and_caps_at_one_day(self):
        self.assertEqual(core.benched_until(lane(), self.fails(4), NOW), at(2026, 12, 11, 16, 30))
        self.assertEqual(core.benched_until(lane(), self.fails(30), NOW), at(2026, 12, 12, 15, 30))

    def test_pause_expires_by_itself(self):
        old = at(2026, 12, 11, 14)
        self.assertIsNone(core.benched_until(lane(), self.fails(3, old), NOW))
        self.assertEqual(core.choose_lanes([lane()], "A", False, self.fails(3, old), NOW), [lane()])

    def test_an_answer_or_429_resets_the_streak(self):
        self.assertIsNone(core.benched_until(lane(), self.fails(2) + [call()] + self.fails(2), NOW))
        self.assertIsNone(core.benched_until(lane(), self.fails(2) + [call(infra=True, http_429=True)] + self.fails(1), NOW))

    def test_other_lanes_do_not_count_and_chosen_skips_benched(self):
        other = [call("y", infra=True)] * 3
        self.assertEqual(core.choose_lanes([lane("x")], "A", False, other, NOW), [lane("x")])
        self.assertEqual(core.choose_lanes([lane("x")], "A", False, self.fails(3), NOW), [])


class DailyCaps(unittest.TestCase):
    def test_rpd_counts_today_only(self):
        log = [call(ts=at(2026, 12, 10, 23)), call(), call()]
        self.assertFalse(core.over_daily(lane(rpd=3), log, NOW))
        self.assertTrue(core.over_daily(lane(rpd=2), log, NOW))
        self.assertEqual(core.unavailable_until(lane(rpd=2), log, NOW), at(2026, 12, 12))

    def test_tpd_sums_tokens(self):
        log = [call(tokens=600), call(tokens=500), call()]
        self.assertTrue(core.over_daily(lane(tpd=1100), log, NOW))
        self.assertFalse(core.over_daily(lane(tpd=1101), log, NOW))

    def test_no_cap_no_limit_and_choice_skips_capped(self):
        self.assertFalse(core.over_daily(lane(), [call()] * 99, NOW))
        self.assertEqual(core.choose_lanes([lane(rpd=1)], "A", False, [call()], NOW), [])

    def test_unavailable_until_takes_the_latest(self):
        log = [call(http_429=True)]  # day window: until tomorrow
        self.assertEqual(core.unavailable_until(lane(), log, NOW), at(2026, 12, 12))
        self.assertIsNone(core.unavailable_until(lane(), [], NOW))


class Choice(unittest.TestCase):
    def test_order_and_filters(self):
        lanes = [
            lane("scarce", "month", last_resort=True),
            lane("weekly", "week"),
            lane("daily", "day"),
            lane("weak", "hour", tier="B"),
            lane("trains", "hour", privacy="trains"),
            lane("unsure", "hour", privacy="unknown"),
        ]

        def ids(tier, private):
            return [x["id"] for x in core.choose_lanes(lanes, tier, private, [], NOW)]

        self.assertEqual(ids("A", True), ["daily", "weekly", "scarce"])
        self.assertEqual(ids("B", True), ["daily", "weekly", "weak", "scarce"])
        self.assertEqual(ids("A", False)[:2], ["trains", "unsure"])

    def test_used_up_lane_is_skipped(self):
        self.assertEqual(core.choose_lanes([lane(amount=1)], "A", False, [call()], NOW), [])

    def test_kind_uses_good_for(self):
        pool = [lane("any"), lane("tests-only", good_for=["tests"]), lane("both", good_for=["tests", "bug-symptom"])]

        def ids(kind):
            return sorted(x["id"] for x in core.choose_lanes(pool, "A", False, [], NOW, kind))

        self.assertEqual(ids(""), ["any", "both", "tests-only"])
        self.assertEqual(ids("tests"), ["any", "both", "tests-only"])
        self.assertEqual(ids("bug-symptom"), ["any", "both"])

    def test_fractional_credits(self):
        log = [call(used=0.4), call(used=0.25)]
        self.assertEqual(core.remaining(lane(amount=200), log, NOW), 199.35)


class Neurons(unittest.TestCase):
    def run_dir(self, text):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in d.iterdir()] or d.rmdir())
        if text is not None:
            (d / "stdout").write_text(text, "utf-8")
        return d

    def test_gpt_oss_cost_from_step_tokens(self):
        step = '{"tokens":{"total":0,"input":%d,"output":%d,"reasoning":%d}}\n'
        harness = lanes.HARNESSES["opencode-cf"]
        with mock.patch.object(harness, "model", "cloudflare/@cf/openai/gpt-oss-120b"):
            cost = harness.credits(self.run_dir(step % (1000, 100, 50) + step % (2000, 10, 0)))
        # input 3000 * 31818 + output 160 * 68182, per million
        self.assertEqual(cost, round((3000 * 31818 + 160 * 68182) / 1e6, 1))

    def test_unknown_model_or_missing_file_is_none(self):
        harness = lanes.HARNESSES["opencode-cf"]
        with mock.patch.object(harness, "model", "cloudflare/@cf/openai/gpt-oss-120b"):
            self.assertIsNone(harness.credits(self.run_dir(None)))
        with mock.patch.object(harness, "model", "cloudflare/@cf/other/model"):
            self.assertIsNone(harness.credits(self.run_dir('{"tokens":{"total":1,"input":1,"output":0,"reasoning":0}}')))

    def test_lane_gets_provider_config_only_with_credentials(self):
        harness = lanes.HARNESSES["opencode-cf"]
        with mock.patch.dict(os.environ, {"CLOUDFLARE_ACCOUNT_ID": "acc", "CLOUDFLARE_API_TOKEN": "tok"}):
            cfg = json.loads(harness.env(Path("."))["OPENCODE_CONFIG_CONTENT"])
            self.assertIn("/accounts/acc/ai/v1", cfg["provider"]["cloudflare"]["options"]["baseURL"])
            probe = json.loads(harness.env(Path("."), "http://127.0.0.1:1")["OPENCODE_CONFIG_CONTENT"])
            self.assertNotIn("cloudflare", probe["provider"])
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertNotIn("provider", json.loads(harness.env(Path("."))["OPENCODE_CONFIG_CONTENT"]))


class Policy(unittest.TestCase):
    def policy(self, cfg):
        with tempfile.TemporaryDirectory() as tmp:
            if cfg is not None:
                (Path(tmp) / ".claude").mkdir()
                (Path(tmp) / ".claude" / "relay.json").write_text(json.dumps(cfg), "utf-8")
            return relay.project_policy(Path(tmp))

    def test_every_repo_may_use_every_lane_unless_sensitive(self):
        with mock.patch.object(relay.subprocess, "run", side_effect=AssertionError("must not ask GitHub")):
            self.assertFalse(self.policy(None)["no_train_only"])
            self.assertFalse(self.policy({"class": "private"})["no_train_only"])
            self.assertTrue(self.policy({"class": "sensitive"})["no_train_only"])

    def test_disabled_project_is_blocked_and_verify_is_read(self):
        with self.assertRaises(relay.Blocked):
            self.policy({"enabled": False})
        self.assertEqual(self.policy({"verify": "pytest"})["verify"], "pytest")


class LaneOptions(unittest.TestCase):
    base = {"OPENCODE_CONFIG_CONTENT": json.dumps({"share": "disabled"})}

    def config(self, lane_fields, env=None):
        with mock.patch.dict(os.environ, env or {}, clear=True):
            out = lanes.with_lane_options(self.base, {"model": "opencode/m1", **lane_fields})
        return json.loads(out["OPENCODE_CONFIG_CONTENT"])

    def test_headers_and_params_resolve_env_refs(self):
        cfg = self.config({"headers": {"X-Key": "Bearer ${K}", "X-Plain": "1"}, "params": {"temperature": 0.2, "tag": "${T}"}},
                          {"K": "secret", "T": "t1"})  # fmt: skip
        self.assertEqual(cfg["provider"]["opencode"]["options"]["headers"], {"X-Key": "Bearer secret", "X-Plain": "1"})
        self.assertEqual(cfg["provider"]["opencode"]["models"]["m1"]["options"], {"temperature": 0.2, "tag": "t1"})
        self.assertEqual(cfg["share"], "disabled")

    def test_unset_variable_drops_only_that_entry(self):
        cfg = self.config({"headers": {"X-Key": "${MISSING}", "X-Plain": "1"}})
        self.assertEqual(cfg["provider"]["opencode"]["options"]["headers"], {"X-Plain": "1"})

    def test_no_fields_or_other_harness_leaves_env_alone(self):
        self.assertIs(lanes.with_lane_options(self.base, {"model": "a/b"}), self.base)
        other = {"COPILOT_HOME": "x"}
        self.assertIs(lanes.with_lane_options(other, {"model": "a/b", "headers": {"h": "1"}}), other)

    def test_merges_into_existing_provider_config(self):
        env = {"OPENCODE_CONFIG_CONTENT": json.dumps({"provider": {"cloudflare": {"options": {"apiKey": "k"}}}})}
        out = lanes.with_lane_options(env, {"model": "cloudflare/@cf/x", "headers": {"h": "1"}})
        opts = json.loads(out["OPENCODE_CONFIG_CONTENT"])["provider"]["cloudflare"]["options"]
        self.assertEqual(opts, {"apiKey": "k", "headers": {"h": "1"}})


class Tokens(unittest.TestCase):
    def test_opencode_tokens_sum_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            harness = lanes.HARNESSES["opencode"]
            self.assertIsNone(harness.tokens(d))  # no stdout
            (d / "stdout").write_text('{"tokens":{"total":0,"input":1000,"output":100,"reasoning":50}}\n', "utf-8")
            self.assertEqual(harness.tokens(d), 1150)


class Spec(unittest.TestCase):
    def test_parse(self):
        s = core.parse_spec("files: a.py, t\\b.py\r\nverify: python -m unittest\r\ntier: b\r\n---\r\nAdd docstrings.\r\n")
        self.assertEqual(s["files"], ["a.py", "t/b.py"])
        self.assertEqual((s["tier"], s["verify"], s["task"]), ("B", "python -m unittest", "Add docstrings."))

    def test_suite_kind_and_mutants(self):
        s = core.parse_spec("files: a.py\nsuite: pytest\nkind: Tests\nmutants: a.py :: x < 1 :: x <= 1 ;; b/c.py :: + :: -\n"
                            "---\nt")  # fmt: skip
        self.assertEqual((s["suite"], s["kind"]), ("pytest", "tests"))
        self.assertEqual(s["mutants"], [("a.py", "x < 1", "x <= 1"), ("b/c.py", "+", "-")])

    def test_bad_mutants(self):
        for bad in ("a.py :: x", "a.py :: x :: x", "../a.py :: x :: y", "a.py ::  :: y"):
            with self.subTest(bad), self.assertRaises(ValueError):
                core.parse_spec(f"files: a.py\nmutants: {bad}\n---\nt")

    def test_line_endings(self):
        self.assertEqual(core.normalize_eol(b"a\r\nb\r\n", b"a\nb\n"), b"a\nb\n")
        self.assertEqual(core.normalize_eol(b"a\r\n", None), b"a\n")
        self.assertEqual(core.normalize_eol(b"a\r\nb\r\n", b"a\r\nb\r\n"), b"a\r\nb\r\n")
        self.assertEqual(core.normalize_eol(b"\0\r\n", b"x"), b"\0\r\n")

    def test_rejects(self):
        for bad in ("no header", "tier: A\n---\ntask", "files: ../x\n---\nt", "files: /etc/x\n---\nt",
                    "files: C:/x\n---\nt", "files: .git/config\n---\nt", "files: a\ntier: Z\n---\nt"):  # fmt: skip
            with self.subTest(bad), self.assertRaises(ValueError):
                core.parse_spec(bad)


class Scrub(unittest.TestCase):
    def test_paths(self):
        for p in (".env", "a/.env.local", "prod.env", "k/server.pem", "id_rsa", "credentials.json", "secrets.yml"):
            with self.subTest(p):
                self.assertTrue(core.blocked_path(p, []))
        for p in (".env.example", "id_rsa.pub", "hooks/secrets_guard.py", "id_utils.py"):
            with self.subTest(p):
                self.assertIsNone(core.blocked_path(p, []))

    def test_relayignore(self):
        for p in ("bot/money.py", "money.py"):
            self.assertTrue(core.blocked_path(p, ["money.py"]))
        self.assertTrue(core.blocked_path("internal/a/b.py", ["internal/"]))

    def test_text(self):
        token = "ghp_" + "a1B2" * 9  # built at runtime so no scanner sees a token here
        self.assertEqual(core.scrub_text(f"x = {token}", []), "GitHub token")
        hit = core.scrub_text("mail Someone@Example.org", ["someone@example.org"])
        self.assertEqual(hit, "personal string #1 from scrub.txt")
        self.assertIsNone(core.scrub_text('api_key = "your-example-key-goes-here"', ["nobody"]))


class PersonalShapes(unittest.TestCase):
    def test_blocks_real_looking_personal_data(self):
        cases = {
            "contact jan.kowalski@gmail.com": "email address",
            "host = '8.8.8.8'": "public IP address",
            "tel +48 601 234 567": "phone number",
            "tel +380 (67) 123-45-67": "phone number",
            "konto PL61 1090 1014 0000 0712 1981 2874": "bank account number (IBAN)",
        }
        for text, label in cases.items():
            with self.subTest(text):
                self.assertEqual(core.scrub_text(text, []), label)

    def test_placeholders_and_code_pass(self):
        for text in (
            "user@example.com", "noreply@whatever.io", "a@b.example.com", "Co-Authored-By: C <noreply@anthropic.com>",
            "logo@2x.png", "x@y.T", "@pytest.mark.slow", "bind 127.0.0.1 or 192.168.1.5 or 10.0.0.1",
            "version 1.2.3", "range 300.1.1.1", "+ 1234567890 plus", "a + b", "id 12345678901234",
        ):
            with self.subTest(text):
                self.assertIsNone(core.scrub_text(text, []))


class Gate(unittest.TestCase):
    def test_gate(self):
        self.assertIsNone(core.gate_diff(["a"], ["a", "b"], 10))
        self.assertEqual(core.gate_diff([], ["a"], 0), "no changes")
        self.assertIn("outside", core.gate_diff(["c"], ["a"], 1))
        self.assertIn("limit", core.gate_diff(["a"], ["a"], 301))

STUB = """
import json, os, sys, urllib.request
from pathlib import Path
url, mode = os.environ.get("STUB_URL"), os.environ.get("STUB_MODE", "good")
if url:
    sent = sys.argv[1] + (os.environ.get("STUB_LEAK") or "")
    urllib.request.urlopen(url, json.dumps({"messages": [{"content": sent}]}).encode()).read()
elif mode == "good":
    Path("a.py").write_text("X = 2\\n")
elif mode == "wrong":
    Path("a.py").write_text("X = 5\\n")
elif mode == "crlf":
    Path("a.py").write_bytes(b"X = 2\\r\\n")
elif mode == "extra":
    Path("a.py").write_text("X = 2\\n")
    Path("b.py").write_text("Y = 1\\n")
elif mode == "quota":
    sys.exit("HTTP 429 rate limit")
"""


class Stub:
    """A fake harness: a Python script instead of a coding CLI."""

    def __init__(self, script, mode="good", leak=""):
        self.script, self.mode, self.leak = script, mode, leak

    def find(self):
        return sys.executable

    def env(self, home, probe_url=None):
        env = {"STUB_MODE": self.mode, "STUB_LEAK": self.leak}
        return env | {"STUB_URL": probe_url} if probe_url else env

    def command(self, exe, model, work, prompt, run_dir, probe=False):
        return [exe, str(self.script), prompt]


class Job(unittest.TestCase):
    """End to end with real git and a stub harness. No network."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.repo, self.home, self.script = root / "repo", root / "relay", root / "stub.py"
        self.repo.mkdir()
        self.script.write_text(STUB)
        (self.repo / "a.py").write_text("X = 1\n")
        (self.repo / ".env").write_text("A=1\n")
        for args in (["init", "-q"], ["add", "-A", "-f"], ["commit", "-q", "-m", "base"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.repo, check=True)
        self.spec = root / "job.md"
        self.write_spec()
        real_home = mock.patch.object(lanes.Path, "home", return_value=root / "nobody")
        self.addCleanup(real_home.stop)
        real_home.start()

    def write_spec(self, files="a.py", verify="X == 2", extra=""):
        check = f'"{sys.executable}" -c "import sys; sys.path.insert(0, \'.\'); import a; assert a.{verify}"'
        self.spec.write_text(f"files: {files}\nverify: {check}\n{extra}---\nSet X to 2.\n")

    def run_job(self, *stubs):
        pool = [lane(f"l{i}", harness=f"stub{i}", model="m") for i in range(len(stubs))]
        with mock.patch.dict(lanes.HARNESSES, {f"stub{i}": s for i, s in enumerate(stubs)}):
            return relay.run_job(self.spec, self.repo, self.home, 60, pool)

    def test_passing_job_returns_diff_and_leaves_repo_alone(self):
        result = self.run_job(Stub(self.script))
        self.assertTrue(result["passed"], result)
        self.assertIn("+X = 2", Path(result["diff"]).read_text())
        self.assertEqual((self.repo / "a.py").read_text(), "X = 1\n")
        self.assertEqual(relay.read_ledger(self.home)[0]["outcome"], "gated")

    def test_change_outside_spec_is_rejected(self):
        self.assertIn("outside", self.run_job(Stub(self.script, "extra"))["reason"])

    def test_failed_verify(self):
        self.write_spec(verify="X == 3")
        self.assertIn("verify failed", self.run_job(Stub(self.script))["reason"])

    def test_quota_moves_to_next_lane(self):
        result = self.run_job(Stub(self.script, "quota"), Stub(self.script))
        self.assertEqual((result["lane"], result["passed"]), ("l1", True))
        self.assertTrue(relay.read_ledger(self.home)[0]["http_429"])

    def test_leaking_harness_never_gets_the_job(self):
        self.home.mkdir()
        (self.home / "scrub.txt").write_text("jane@private.test\n")
        with self.assertRaisesRegex(relay.Blocked, "leak check failed: 1 personal"):
            self.run_job(Stub(self.script, leak="jane@private.test"))
        self.assertEqual(relay.read_ledger(self.home), [])

    def test_secret_file_is_never_sent(self):
        self.write_spec(files=".env")
        with self.assertRaisesRegex(relay.Blocked, "secret file name"):
            self.run_job(Stub(self.script))

    def test_crlf_from_the_model_does_not_inflate_the_diff(self):
        result = self.run_job(Stub(self.script, "crlf"))
        self.assertTrue(result["passed"], result)
        self.assertNotIn(b"\r", Path(result["diff"]).read_bytes())
        self.assertEqual(result["diff_lines"], 2)

    def test_verify_keeps_the_user_name(self):
        check = f'"{sys.executable}" -c "import os; assert os.environ.get(\'USERNAME\') == \'tester\'"'
        self.spec.write_text(f"files: a.py\nverify: {check}\n---\nSet X to 2.\n")
        with mock.patch.dict(os.environ, {"USERNAME": "tester"}):
            self.assertTrue(self.run_job(Stub(self.script))["passed"])

    def test_old_suite_runs_after_verify(self):
        fail = f'suite: "{sys.executable}" -c "raise SystemExit(3)"\n'
        self.write_spec(extra=fail)
        self.assertEqual(self.run_job(Stub(self.script))["reason"], "old suite failed (exit 3)")

    def test_mutant_caught_passes_and_surviving_mutant_rejects(self):
        self.write_spec(extra="mutants: a.py :: X = 2 :: X = 3\n")
        self.assertTrue(self.run_job(Stub(self.script))["passed"])
        self.write_spec(verify="__name__ == 'a'", extra="mutants: a.py :: X = 2 :: X = 3\n")  # weak check
        self.assertIn("mutant survived", self.run_job(Stub(self.script))["reason"])
        self.write_spec(extra="mutants: a.py :: nothing here :: x\n")
        self.assertIn("does not apply", self.run_job(Stub(self.script))["reason"])

    def best_of(self, n, *stubs):
        pool = [lane(f"l{i}", harness=f"stub{i}", model="m") for i in range(len(stubs))]
        with mock.patch.dict(lanes.HARNESSES, {f"stub{i}": s for i, s in enumerate(stubs)}):
            return relay.run_best_of(self.spec, self.repo, self.home, n, 60, pool)

    def test_best_of_moves_to_the_next_lane_after_a_rejected_result(self):
        bad, good = Stub(self.script, "wrong"), Stub(self.script)
        one = self.best_of(1, bad, good)
        self.assertFalse(one["passed"])
        self.assertEqual(len(one["attempts"]), 1)
        two = self.best_of(2, bad, good)
        self.assertEqual((two["passed"], two["lane"]), (True, "l1"))
        self.assertEqual([a["passed"] for a in two["attempts"]], [False, True])
        self.assertNotEqual(two["attempts"][0]["run_dir"], two["attempts"][1]["run_dir"])

    def test_best_of_stops_when_lanes_run_out(self):
        result = self.best_of(3, Stub(self.script, "wrong"), Stub(self.script, "wrong"))
        self.assertFalse(result["passed"])
        self.assertEqual(len(result["attempts"]), 2)

    def test_kind_filters_lanes_and_credits_are_logged(self):
        class Paid(Stub):
            def credits(self, run_dir):
                return 0.4

        self.write_spec(extra="kind: bug-symptom\n")
        pool = [lane("l0", harness="stub0", model="m", good_for=["tests"])]
        with mock.patch.dict(lanes.HARNESSES, {"stub0": Paid(self.script)}):
            with self.assertRaisesRegex(relay.Blocked, "no lane available"):
                relay.run_job(self.spec, self.repo, self.home, 60, pool)
            self.write_spec(extra="kind: tests\n")
            self.assertTrue(relay.run_job(self.spec, self.repo, self.home, 60, pool)["passed"])
        self.assertEqual(relay.read_ledger(self.home)[0]["used"], 0.4)


class Night(unittest.TestCase):
    """TASKS.md -> patches and report -> pushed branch and PR. gh is faked, origin is a local bare repo."""

    setUp, write_spec = Job.setUp, Job.write_spec

    def queue(self, *lines):
        check = f'"{sys.executable}" -c "import sys; sys.path.insert(0, \'.\'); import a; assert a.X == 2"'
        text = "".join(f"- [ ] {line} | verify: {check}\n" for line in lines)
        (self.repo / "TASKS.md").write_text(f"# queue\n- [x] T0 ticked | files: a.py\n{text}")

    def night(self, done=(), stub=None):
        pool = [lane("l0", harness="stub0", model="m")]
        with mock.patch.dict(lanes.HARNESSES, {"stub0": stub or Stub(self.script)}), mock.patch.object(
            relay, "status", return_value=["home", "l0 ok"]
        ):
            return relay.night(self.repo, self.home, self.home / "out", set(done), pool)

    def test_limit_done_and_bad_line(self):
        self.queue("T1 x | files: ../a", "T2 x | files: a.py", "T3 x | files: a.py", "T4 x | files: a.py",
                   "T5 x | files: a.py")  # fmt: skip
        jobs = self.night(done=["T2"])["jobs"]
        self.assertEqual([(j["id"], j["passed"]) for j in jobs], [("T1", False), ("T3", True), ("T4", True)])
        self.assertTrue((self.home / "out" / "T3.patch").is_file())

    def publish(self):
        origin = self.repo.parent / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
        for args in (["remote", "add", "origin", str(origin)], ["config", "user.name", "t"],
                     ["config", "user.email", "t@t"]):  # fmt: skip
            subprocess.run(["git", *args], cwd=self.repo, check=True)
        with mock.patch.object(relay, "_gh", return_value="https://pr/1\n"):
            report = relay.publish(self.repo, self.home / "out")
        show = ["git", "--git-dir", str(origin), "for-each-ref", "--format=%(refname:short)"]
        return report["jobs"][0], subprocess.run(show, capture_output=True, text=True, check=True).stdout.split()

    def test_publish_pushes_a_branch_and_leaves_the_tree_alone(self):
        self.queue("T1 Set X to 2 | files: a.py")
        self.night()
        job, branches = self.publish()
        self.assertEqual(job.get("pr"), "https://pr/1", job)
        self.assertRegex(branches[0], r"^relay/night-\d{8}-T1$")
        self.assertEqual((self.repo / "a.py").read_text(), "X = 1\n")

    def test_publish_rejects_a_tampered_patch(self):
        self.queue("T1 Set X to 2 | files: a.py")
        self.night()
        patch = self.home / "out" / "T1.patch"
        patch.write_bytes(patch.read_bytes().replace(b"a.py", b"c.py"))
        job, branches = self.publish()
        self.assertIn("outside", job["reason"])
        self.assertEqual(branches, [])

    def test_done_ids_come_from_open_and_merged_prs(self):
        prs = [{"headRefName": "relay/night-20261211-T1", "state": "OPEN"},
               {"headRefName": "relay/night-20261211-T2", "state": "CLOSED"},
               {"headRefName": "relay/night-20261210-T-3", "state": "MERGED"},
               {"headRefName": "feature", "state": "OPEN"}]  # fmt: skip
        with mock.patch.object(relay, "_gh", return_value=json.dumps(prs)):
            self.assertEqual(relay.night_done(self.repo), {"T1", "T-3"})


class Leaks(unittest.TestCase):
    def test_silent_harness_is_not_trusted(self):
        self.assertIn("cannot be verified", lanes.leaks([], ["x"]))

    def test_json_escaping_does_not_hide_a_path(self):
        body = '{"c": "%s C:\\\\Users\\\\jane"}' % lanes.PROBE_TASK
        self.assertTrue(lanes.leaks([body], ["C:\\Users\\jane"]))

    def test_isolated_env_has_no_real_profile(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"MY_TOKEN": "1"}):
            env = lanes.isolated_env(Path(tmp))
            self.assertNotIn("MY_TOKEN", env)
            self.assertEqual(env["USERPROFILE"], tmp)
            self.assertNotIn(str(Path.home()).lower() + os.sep, env["PATH"].lower())


class Home(unittest.TestCase):
    def test_default_path_does_not_name_the_user(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("RELAY_HOME", None)
            path = str(relay.relay_home()).lower()
        self.assertNotIn(str(Path.home()).lower(), path)

    def test_private_folder_stays_usable_by_its_owner(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            home = Path(tmp) / "relay"
            relay.make_private(home)
            relay.make_private(home)
            (home / "x").write_text("ok")
            self.assertEqual((home / "x").read_text(), "ok")


class Discovery(unittest.TestCase):
    def test_free_models_changed_page_and_unreadable_source(self):
        zen = {"data": [{"id": "free", "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}}},
                        {"id": "paid", "cost": {"text": {"input": {"price": 1}, "output": {"price": 2}}}}]}  # fmt: skip

        def fetch(url):
            if url == relay.MODEL_LISTS["zen"]:
                return json.dumps(zen).encode()
            if url == "page":
                return b"<p>new terms</p>"
            raise OSError

        registry = {"lanes": [{"id": "z", "provider": "zen", "model": "opencode/gone", "source": "page"}]}
        old = {"providers": {"openrouter": ["kept"]}, "pages": {"page": "old"}}
        data, notes = relay.discover(old, registry, fetch)
        self.assertEqual(data["providers"], {"zen": ["free"], "openrouter": ["kept"]})
        self.assertEqual(len(notes), 3, notes)

    def test_fetch_uses_short_timeout(self):
        with mock.patch.object(relay.urllib.request, "urlopen") as opened:
            opened.return_value.__enter__.return_value.read.return_value = b"x"
            relay._fetch("https://example.invalid")
        self.assertEqual(opened.call_args.kwargs["timeout"], 5)

    def test_all_sources_down_keeps_last_good_catalog(self):
        def down(url):
            raise TimeoutError

        old = {"date": "2026-12-10", "providers": {"zen": ["a"]}, "pages": {"page": "h"}}
        registry = {"lanes": [{"id": "z", "provider": "zen", "model": "opencode/a", "source": "page"}]}
        data, notes = relay.discover(old, registry, down)
        self.assertEqual(data, old)
        self.assertTrue(notes)

    def test_catalog_falls_back_to_bundled(self):
        def offline(url):
            raise OSError

        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn("providers", relay.catalog(Path(tmp), offline))


if __name__ == "__main__":
    unittest.main()
