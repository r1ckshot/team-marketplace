#!/usr/bin/env python3
"""Unit tests for the secret-name helpers in secrets_guard."""

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../hooks"))

try:
    import _common  # noqa: F401
except ModuleNotFoundError as exc:
    if exc.name != "_common":
        raise
    sys.modules["_common"] = types.ModuleType("_common")

import secrets_guard


class CleanBaseTests(unittest.TestCase):
    def test_empty_string(self):
        self.assertEqual(secrets_guard._clean_base(""), "")

    def test_only_whitespace(self):
        self.assertEqual(secrets_guard._clean_base("   "), "")
        self.assertEqual(secrets_guard._clean_base("\t\r\n"), "")

    def test_only_quotes(self):
        self.assertEqual(secrets_guard._clean_base('""'), "")
        self.assertEqual(secrets_guard._clean_base("''"), "")

    def test_plain_name_is_lowercased(self):
        self.assertEqual(secrets_guard._clean_base("secret.PEM"), "secret.pem")
        self.assertEqual(secrets_guard._clean_base("Mixed.CaSe"), "mixed.case")

    def test_forward_slash_path_uses_last_component(self):
        self.assertEqual(secrets_guard._clean_base("/a/b/.env"), ".env")
        self.assertEqual(secrets_guard._clean_base("a/b/c.txt"), "c.txt")

    def test_backslash_path_uses_last_component(self):
        self.assertEqual(secrets_guard._clean_base(r"C:\Users\me\.env"), ".env")
        self.assertEqual(secrets_guard._clean_base(r"one\two\ID_RSA"), "id_rsa")

    def test_mixed_separators(self):
        self.assertEqual(secrets_guard._clean_base(r"a\b/c\d/file.key"), "file.key")

    def test_trailing_separator_produces_empty_base(self):
        self.assertEqual(secrets_guard._clean_base("/a/b/"), "")
        self.assertEqual(secrets_guard._clean_base("C:\\"), "")
        self.assertEqual(secrets_guard._clean_base("///"), "")

    def test_double_quotes_are_stripped(self):
        self.assertEqual(secrets_guard._clean_base('".env"'), ".env")

    def test_single_quotes_are_stripped(self):
        self.assertEqual(secrets_guard._clean_base("'ID_RSA'"), "id_rsa")

    def test_outer_whitespace_before_quotes_is_stripped(self):
        self.assertEqual(secrets_guard._clean_base('  ".env"  '), ".env")
        self.assertEqual(secrets_guard._clean_base(" 'ID_RSA' "), "id_rsa")

    def test_quotes_only_stripped_at_the_whole_path_edges(self):
        self.assertEqual(secrets_guard._clean_base("/tmp/'file.txt'"), "'file.txt")

    def test_ntfs_alternate_data_stream_is_removed(self):
        self.assertEqual(secrets_guard._clean_base(".env::$DATA"), ".env")
        self.assertEqual(secrets_guard._clean_base(r"C:\x\.env::$DATA"), ".env")
        self.assertEqual(secrets_guard._clean_base(".env::stream::extra"), ".env")

    def test_trailing_dots_are_removed(self):
        self.assertEqual(secrets_guard._clean_base("file.txt..."), "file.txt")
        self.assertEqual(secrets_guard._clean_base(".env...."), ".env")
        self.assertEqual(secrets_guard._clean_base("FILE.TXT..."), "file.txt")

    def test_trailing_dot_and_space_exposed_after_quote_strip(self):
        self.assertEqual(secrets_guard._clean_base("'.env.. '"), ".env")
        self.assertEqual(secrets_guard._clean_base("'file.txt. ' "), "file.txt")

    def test_trailing_space_exposed_after_quote_strip(self):
        self.assertEqual(secrets_guard._clean_base("'.env ' "), ".env")

    def test_leading_space_exposed_after_quote_strip_is_kept(self):
        self.assertEqual(secrets_guard._clean_base("' .env '"), " .env")

    def test_case_folding_happens_last(self):
        self.assertEqual(secrets_guard._clean_base(r"C:\TMP\SECRET.PEM..."), "secret.pem")


class ExpandBracesTests(unittest.TestCase):
    def test_no_braces_returns_single_result(self):
        self.assertEqual(secrets_guard._expand_braces(""), [""])
        self.assertEqual(secrets_guard._expand_braces("plain"), ["plain"])
        self.assertEqual(secrets_guard._expand_braces("a,b"), ["a,b"])
        self.assertEqual(secrets_guard._expand_braces(".env"), [".env"])

    def test_unmatched_braces_are_left_alone(self):
        self.assertEqual(secrets_guard._expand_braces("{a,b"), ["{a,b"])
        self.assertEqual(secrets_guard._expand_braces("a}b"), ["a}b"])
        self.assertEqual(secrets_guard._expand_braces("}{"), ["}{"])

    def test_single_alternative(self):
        self.assertEqual(secrets_guard._expand_braces("{a}"), ["a"])
        self.assertEqual(secrets_guard._expand_braces("pre{a}post"), ["preapost"])

    def test_two_alternatives_preserve_order(self):
        self.assertEqual(secrets_guard._expand_braces("{a,b}"), ["a", "b"])
        self.assertEqual(
            secrets_guard._expand_braces(".env{.local,}"), [".env.local", ".env"]
        )

    def test_three_alternatives_preserve_order(self):
        self.assertEqual(
            secrets_guard._expand_braces("{a,b,c}"), ["a", "b", "c"]
        )

    def test_empty_alternative(self):
        self.assertEqual(
            secrets_guard._expand_braces("x{a,,b}y"), ["xay", "xy", "xby"]
        )

    def test_only_empty_alternatives(self):
        self.assertEqual(secrets_guard._expand_braces("{,}"), ["", ""])
        self.assertEqual(secrets_guard._expand_braces("{,,}"), ["", "", ""])

    def test_empty_braces(self):
        self.assertEqual(secrets_guard._expand_braces("{}"), [""])
        self.assertEqual(secrets_guard._expand_braces("a{}b"), ["ab"])

    def test_braces_in_the_middle(self):
        self.assertEqual(
            secrets_guard._expand_braces("a{b,c}d"), ["abd", "acd"]
        )

    def test_multiple_brace_groups(self):
        self.assertEqual(
            secrets_guard._expand_braces("a{b,c}d{e,f}"),
            ["abde", "abdf", "acde", "acdf"],
        )
        self.assertEqual(
            secrets_guard._expand_braces("{a,b}{c,d}"),
            ["ac", "ad", "bc", "bd"],
        )

    def test_nested_braces_expand_innermost_first(self):
        self.assertEqual(
            secrets_guard._expand_braces("{a,{b,c}}"), ["a", "b", "a", "c"]
        )
        self.assertEqual(secrets_guard._expand_braces("{{a,b}}"), ["a", "b"])

    def test_depth_three_still_expands_once(self):
        self.assertEqual(secrets_guard._expand_braces("{a,b}", 3), ["a", "b"])

    def test_depth_three_stops_before_a_deeper_expansion(self):
        self.assertEqual(
            secrets_guard._expand_braces("{a,{b,c}}", 3), ["{a,b}", "{a,c}"]
        )

    def test_depth_four_returns_input_unchanged(self):
        self.assertEqual(secrets_guard._expand_braces("{a,b}", 4), ["{a,b}"])
        self.assertEqual(
            secrets_guard._expand_braces("{a,{b,c}}", 4), ["{a,{b,c}}"]
        )

    def test_depth_check_only_applies_when_braces_exist(self):
        self.assertEqual(secrets_guard._expand_braces("plain", 4), ["plain"])


if __name__ == "__main__":
    unittest.main()
