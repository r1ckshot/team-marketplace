#!/usr/bin/env python3
"""Unit tests for refspec_hits_main in plugins/devflow/hooks/git_gate.py."""

import os
import sys
import unittest

HOOKS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "../hooks")
sys.path.insert(0, HOOKS_DIR)

import git_gate  # noqa: E402

refspec_hits_main = git_gate.refspec_hits_main


class RefSpecHitsMainTests(unittest.TestCase):
    def _check(self, cases):
        for spec, current, expected in cases:
            with self.subTest(spec=spec, current=current, expected=expected):
                self.assertIs(
                    refspec_hits_main(spec, current),
                    expected,
                    f"refspec_hits_main({spec!r}, {current!r})",
                )

    def test_plain_branch_names(self):
        self._check([
            ("main", None, True),
            ("master", None, True),
            ("develop", None, False),
            ("feature", None, False),
            ("Main", None, False),
            ("MASTER", None, False),
            ("main ", None, False),
            (" main", None, False),
            ("main+", None, False),
            ("", None, False),
            ("origin/main", None, False),
            ("feature/main", None, False),
            ("main/main", None, False),
            ("/main", None, False),
            ("heads/main", None, False),
        ])

    def test_leading_plus_is_stripped(self):
        self._check([
            ("+main", None, True),
            ("++main", None, True),
            ("+++master", None, True),
            ("+develop", None, False),
            ("+Main", None, False),
            ("+", None, False),
            ("++", None, False),
            ("+++", None, False),
            ("+refs/heads/main", None, True),
            ("++refs/heads/master", None, True),
            ("+refs/heads/feature", None, False),
        ])

    def test_refspecs_with_colons(self):
        self._check([
            ("main:main", None, True),
            ("feature:main", None, True),
            ("feature:master", None, True),
            ("main:feature", None, False),
            ("feature:develop", None, False),
            (":main", None, True),
            (":master", None, True),
            (":feature", None, False),
            ("feature:refs/heads/main", None, True),
            ("feature:refs/heads/master", None, True),
            ("feature:refs/heads/feature", None, False),
            ("main:refs/heads/feature", None, False),
            ("refs/heads/main:refs/heads/master", None, True),
            ("refs/heads/feature:refs/heads/develop", None, False),
            ("a:b:c", None, False),
            ("a:b:main", None, False),
            ("feature:+main", None, False),
            ("feature:+refs/heads/main", None, False),
        ])

    def test_deletion_form_uses_source_branch(self):
        self._check([
            ("main:", None, True),
            ("master:", None, True),
            ("develop:", None, False),
            ("feature:", None, False),
            ("refs/heads/main:", None, True),
            ("refs/heads/master:", None, True),
            ("refs/heads/feature:", None, False),
            ("+main:", None, True),
            ("+feature:", None, False),
            ("+refs/heads/main:", None, True),
            ("a:", None, False),
            (":", None, False),
            ("::", None, False),
            ("+:", None, False),
        ])

    def test_head_without_known_current_branch(self):
        self._check([
            ("HEAD", None, None),
            ("+HEAD", None, None),
            ("++HEAD", None, None),
            ("HEAD:", None, None),
            ("HEAD:HEAD", None, None),
            (":HEAD", None, None),
            ("feature:HEAD", None, None),
            ("+feature:HEAD", None, None),
            ("refs/heads/HEAD", None, False),
            ("head", None, False),
            ("HEAD:main", None, True),
            ("HEAD:master", None, True),
            ("HEAD:feature", None, False),
            ("+HEAD:main", None, True),
            ("feature:HEAD:main", None, False),
        ])

    def test_head_with_known_current_branch(self):
        self._check([
            ("HEAD", "main", True),
            ("HEAD", "master", True),
            ("HEAD", "develop", False),
            ("HEAD", "Main", False),
            ("HEAD", "", False),
            ("HEAD", "refs/heads/main", True),
            ("HEAD", "refs/heads/master", True),
            ("HEAD", "refs/heads/feature", False),
            ("+HEAD", "main", True),
            ("+HEAD", "develop", False),
            ("HEAD:", "main", True),
            ("HEAD:", "develop", False),
            ("HEAD:HEAD", "master", True),
            ("HEAD:HEAD", "develop", False),
            (":HEAD", "main", True),
            (":HEAD", "develop", False),
            ("feature:HEAD", "main", True),
            ("feature:HEAD", "master", True),
            ("feature:HEAD", "develop", False),
        ])

    def test_wildcards_in_target(self):
        self._check([
            ("*", None, True),
            ("?", None, True),
            ("[", None, True),
            ("main*", None, True),
            ("*main", None, True),
            ("feature/*", None, True),
            ("refs/heads/*", None, True),
            ("foo?bar", None, True),
            ("foo[0-9]", None, True),
            ("HEAD*", None, True),
            ("?HEAD", None, True),
            ("HEAD[0]", None, True),
            ("develop:feature*", None, True),
            ("main:feature?", None, True),
            ("a:b?", None, True),
            ("feature*:develop", None, False),
            ("feature*:refs/heads/develop", None, False),
            ("HEAD", "*", True),
            ("HEAD", "release/*", True),
        ])

    def test_refs_heads_prefix(self):
        self._check([
            ("refs/heads/main", None, True),
            ("refs/heads/master", None, True),
            ("refs/heads/Main", None, False),
            ("refs/heads/feature", None, False),
            ("refs/heads/", None, False),
            ("refs/heads/main/", None, False),
            ("refs/heads/main/extra", None, False),
            ("refs/heads/refs/heads/main", None, False),
            ("x/refs/heads/main", None, False),
            ("refs/refs/heads/main", None, False),
            ("refs/heads/HEAD", None, False),
            ("+refs/heads/main", None, True),
            ("+refs/heads/master", None, True),
            ("+refs/heads/refs/heads/main", None, False),
            ("feature:refs/heads/main", None, True),
            ("refs/heads/main:refs/heads/main", None, True),
            ("refs/heads/main:refs/heads/feature", None, False),
        ])


if __name__ == "__main__":
    unittest.main()
