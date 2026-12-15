import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../scripts"))

import core


class ParseTasksTests(unittest.TestCase):
    def test_empty_text(self):
        self.assertEqual(core.parse_tasks(""), [])

    def test_ignores_non_task_lines(self):
        text = "\n".join(
            [
                "# Tasks",
                "",
                "- [x] T1 already done",
                "- [ ] T1task",
                "- [ ] T1",
                "- [ ] -T1 task",
                "- [ ] _T1 task",
                "- [ ] T.1 task",
                "- [ ]  T1 task",
                "- [] T1 task",
                "- [ ] T1\ttask",
            ]
        )
        self.assertEqual(core.parse_tasks(text), [])

    def test_single_task_without_header(self):
        self.assertEqual(
            core.parse_tasks("- [ ] T1 fix bug"),
            [("T1", "\n---\nfix bug\n")],
        )

    def test_single_task_with_header(self):
        self.assertEqual(
            core.parse_tasks("- [ ] T2 do it | files: a.py | verify: pytest"),
            [("T2", "files: a.py\nverify: pytest\n---\ndo it\n")],
        )

    def test_only_first_section_is_task(self):
        self.assertEqual(
            core.parse_tasks("- [ ] T1 a | b | c"),
            [("T1", "b\nc\n---\na\n")],
        )

    def test_id_allowed_characters(self):
        self.assertEqual(
            core.parse_tasks("- [ ] Task_1-x do it"),
            [("Task_1-x", "\n---\ndo it\n")],
        )

    def test_single_character_id_and_task(self):
        self.assertEqual(
            core.parse_tasks("- [ ] A x"),
            [("A", "\n---\nx\n")],
        )

    def test_surrounding_whitespace_is_stripped(self):
        self.assertEqual(
            core.parse_tasks("   - [ ] T1 spaces   "),
            [("T1", "\n---\nspaces\n")],
        )

    def test_multiple_tasks_and_ignored_lines_keep_order(self):
        text = "\n".join(
            [
                "- [ ] T1 first",
                "not a task",
                "- [ ] T2 second | files: b.py",
                "- [x] T3 skipped",
            ]
        )
        self.assertEqual(
            core.parse_tasks(text),
            [
                ("T1", "\n---\nfirst\n"),
                ("T2", "files: b.py\n---\nsecond\n"),
            ],
        )

    def test_crlf_input(self):
        self.assertEqual(
            core.parse_tasks("- [ ] T1 x\r\n- [ ] T2 y\r\n"),
            [
                ("T1", "\n---\nx\n"),
                ("T2", "\n---\ny\n"),
            ],
        )


class GateDiffTests(unittest.TestCase):
    def test_no_changes(self):
        self.assertEqual(core.gate_diff([], [], 0), "no changes")
        self.assertEqual(core.gate_diff([], ["a.py"], 500), "no changes")

    def test_all_changed_allowed(self):
        self.assertIsNone(core.gate_diff(["a.py"], ["a.py", "b.py"], 0))

    def test_duplicate_changed_paths(self):
        self.assertIsNone(core.gate_diff(["a.py", "a.py"], ["a.py"], 300))

    def test_diff_limit_boundary(self):
        self.assertIsNone(core.gate_diff(["a.py"], ["a.py"], 300))
        self.assertEqual(
            core.gate_diff(["a.py"], ["a.py"], 301),
            "diff is 301 lines (limit 300)",
        )

    def test_negative_diff_lines_allowed(self):
        self.assertIsNone(core.gate_diff(["a.py"], ["a.py"], -1))

    def test_single_extra_file(self):
        self.assertEqual(
            core.gate_diff(["b.py", "a.py"], ["a.py"], 0),
            "changed files outside the spec: b.py",
        )

    def test_multiple_extra_files_sorted(self):
        self.assertEqual(
            core.gate_diff(["d.py", "b.py", "c.py"], [], 0),
            "changed files outside the spec: b.py, c.py, d.py",
        )

    def test_extra_files_take_precedence_over_diff_limit(self):
        self.assertEqual(
            core.gate_diff(["x.py"], ["a.py"], 999),
            "changed files outside the spec: x.py",
        )

    def test_allowed_empty_with_changes(self):
        self.assertEqual(
            core.gate_diff(["a.py"], [], 0),
            "changed files outside the spec: a.py",
        )

    def test_extra_file_at_diff_limit(self):
        self.assertEqual(
            core.gate_diff(["a.py", "b.py"], ["a.py"], 300),
            "changed files outside the spec: b.py",
        )


if __name__ == "__main__":
    unittest.main()
