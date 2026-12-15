#!/usr/bin/env python3
"""Unit tests for the pure helpers in hooks/interim_text.py."""

import os
import sys
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../hooks"))

try:
    import _common  # noqa: F401
except ImportError:
    sys.modules["_common"] = types.ModuleType("_common")

import interim_text  # noqa: E402


class IsPromptTests(unittest.TestCase):
    def test_assistant_type_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "assistant", "message": {"content": "hi"}}))

    def test_missing_type_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"message": {"content": "hi"}}))

    def test_meta_user_is_not_prompt(self):
        entry = {"type": "user", "isMeta": True, "message": {"content": "hi"}}
        self.assertFalse(interim_text.is_prompt(entry))

    def test_sidechain_user_is_not_prompt(self):
        entry = {"type": "user", "isSidechain": True, "message": {"content": "hi"}}
        self.assertFalse(interim_text.is_prompt(entry))

    def test_falsy_meta_and_sidechain_are_ignored(self):
        entry = {"type": "user", "isMeta": False, "isSidechain": False, "message": {"content": "hi"}}
        self.assertTrue(interim_text.is_prompt(entry))

    def test_non_dict_message_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user", "message": "hi"}))

    def test_missing_message_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user"}))

    def test_nonempty_string_content_is_prompt(self):
        self.assertTrue(interim_text.is_prompt({"type": "user", "message": {"content": "hello"}}))

    def test_padded_string_content_is_prompt(self):
        self.assertTrue(interim_text.is_prompt({"type": "user", "message": {"content": " hi "}}))

    def test_empty_string_content_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user", "message": {"content": ""}}))

    def test_whitespace_string_content_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user", "message": {"content": " \n\t "}}))

    def test_list_with_text_is_prompt(self):
        entry = {"type": "user", "message": {"content": [{"type": "text", "text": "hi"}]}}
        self.assertTrue(interim_text.is_prompt(entry))

    def test_list_with_text_and_tool_result_is_not_prompt(self):
        entry = {
            "type": "user",
            "message": {
                "content": [
                    {"type": "text", "text": "hi"},
                    {"type": "tool_result", "content": "out"},
                ]
            },
        }
        self.assertFalse(interim_text.is_prompt(entry))

    def test_list_with_only_tool_result_is_not_prompt(self):
        entry = {"type": "user", "message": {"content": [{"type": "tool_result"}]}}
        self.assertFalse(interim_text.is_prompt(entry))

    def test_empty_list_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user", "message": {"content": []}}))

    def test_list_without_text_is_not_prompt(self):
        entry = {"type": "user", "message": {"content": [{"type": "thinking", "thinking": "x"}]}}
        self.assertFalse(interim_text.is_prompt(entry))

    def test_non_dict_list_items_are_ignored(self):
        entry = {"type": "user", "message": {"content": [None, "x", 3]}}
        self.assertFalse(interim_text.is_prompt(entry))

    def test_non_dict_items_do_not_hide_text(self):
        entry = {"type": "user", "message": {"content": [None, {"type": "text", "text": "hi"}]}}
        self.assertTrue(interim_text.is_prompt(entry))

    def test_other_content_type_is_not_prompt(self):
        self.assertFalse(interim_text.is_prompt({"type": "user", "message": {"content": 123}}))


class SpokenTests(unittest.TestCase):
    def test_text_is_trimmed(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": "  hello world \n"}), "hello world")

    def test_missing_text_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "text"}), "")

    def test_none_text_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": None}), "")

    def test_empty_text_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": ""}), "")

    def test_whitespace_text_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": " \t\n "}), "")

    def test_zero_text_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": 0}), "")

    def test_numeric_text_is_stringified(self):
        self.assertEqual(interim_text.spoken({"type": "text", "text": 123}), "123")

    def test_thinking_is_trimmed(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": "  plan \n"}), "plan")

    def test_missing_thinking_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "thinking"}), "")

    def test_none_thinking_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": None}), "")

    def test_empty_thinking_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": ""}), "")

    def test_whitespace_thinking_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": " \r\n "}), "")

    def test_zero_thinking_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": 0}), "")

    def test_numeric_thinking_is_stringified(self):
        self.assertEqual(interim_text.spoken({"type": "thinking", "thinking": 456}), "456")

    def test_other_type_is_empty(self):
        self.assertEqual(interim_text.spoken({"type": "tool_use", "text": "x"}), "")

    def test_missing_type_is_empty(self):
        self.assertEqual(interim_text.spoken({}), "")

    def test_text_takes_precedence_over_thinking(self):
        block = {"type": "text", "text": "say", "thinking": "think"}
        self.assertEqual(interim_text.spoken(block), "say")

    def test_thinking_ignores_text_field(self):
        block = {"type": "thinking", "text": "say", "thinking": "think"}
        self.assertEqual(interim_text.spoken(block), "think")


class InterimMessagesTests(unittest.TestCase):
    def test_empty_blocks(self):
        self.assertEqual(interim_text.interim_messages([]), [])

    def test_no_tool_use_returns_empty(self):
        blocks = [{"type": "text", "text": "a"}, {"type": "thinking", "thinking": "b"}]
        self.assertEqual(interim_text.interim_messages(blocks), [])

    def test_tool_use_at_index_zero_returns_empty(self):
        blocks = [{"type": "tool_use"}, {"type": "text", "text": "after"}]
        self.assertEqual(interim_text.interim_messages(blocks), [])

    def test_text_before_final_tool_use(self):
        blocks = [{"type": "text", "text": "a"}, {"type": "tool_use"}]
        self.assertEqual(interim_text.interim_messages(blocks), ["a"])

    def test_multiple_texts_before_tool_use(self):
        blocks = [
            {"type": "text", "text": " a "},
            {"type": "text", "text": "b"},
            {"type": "tool_use"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["a", "b"])

    def test_text_after_final_tool_use_is_excluded(self):
        blocks = [
            {"type": "text", "text": "a"},
            {"type": "tool_use"},
            {"type": "text", "text": "after"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["a"])

    def test_last_tool_use_wins(self):
        blocks = [
            {"type": "text", "text": "a"},
            {"type": "tool_use"},
            {"type": "text", "text": "b"},
            {"type": "tool_use"},
            {"type": "text", "text": "after"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["a", "b"])

    def test_thinking_before_tool_use_is_included(self):
        blocks = [
            {"type": "thinking", "thinking": " plan "},
            {"type": "tool_use"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["plan"])

    def test_empty_spoken_values_are_filtered(self):
        blocks = [
            {"type": "text", "text": "  "},
            {"type": "thinking", "thinking": ""},
            {"type": "tool_use"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), [])

    def test_other_block_types_are_ignored(self):
        blocks = [{"type": "image"}, {"type": "tool_use"}]
        self.assertEqual(interim_text.interim_messages(blocks), [])

    def test_mixed_spoken_types_preserve_order(self):
        blocks = [
            {"type": "text", "text": "first"},
            {"type": "image"},
            {"type": "thinking", "thinking": "second"},
            {"type": "tool_use"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["first", "second"])

    def test_all_blocks_before_tool_use_are_considered(self):
        blocks = [
            {"type": "text", "text": "a"},
            {"type": "text", "text": "b"},
            {"type": "text", "text": "c"},
            {"type": "tool_use"},
        ]
        self.assertEqual(interim_text.interim_messages(blocks), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
