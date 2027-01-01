import os
import unittest
from unittest.mock import patch

import llm_generator


class GroqGenerationTests(unittest.TestCase):
    @patch("llm_generator._post_json")
    def test_gpt_oss_uses_completion_budget_and_retries_empty_response(self, post):
        post.side_effect = [
            {
                "id": "first-response",
                "choices": [{
                    "finish_reason": "length",
                    "message": {"content": "", "reasoning": "internal reasoning"},
                }],
                "usage": {"completion_tokens": 1200},
            },
            {
                "id": "second-response",
                "choices": [{
                    "finish_reason": "stop",
                    "message": {"content": "A useful generated title."},
                }],
                "usage": {"completion_tokens": 240},
            },
        ]

        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=False):
            result = llm_generator._chat_groq("Write a short title.", 0.6, 400)

        self.assertEqual(result, "A useful generated title.")
        first_payload = post.call_args_list[0].kwargs["payload"]
        second_payload = post.call_args_list[1].kwargs["payload"]
        self.assertEqual(first_payload["max_completion_tokens"], 1200)
        self.assertEqual(first_payload["reasoning_effort"], "low")
        self.assertFalse(first_payload["include_reasoning"])
        self.assertNotIn("max_tokens", first_payload)
        self.assertEqual(second_payload["max_completion_tokens"], 2400)

    @patch("llm_generator._post_json")
    def test_empty_response_error_includes_finish_reason(self, post):
        post.return_value = {
            "id": "empty-response",
            "choices": [{
                "finish_reason": "length",
                "message": {"content": "", "reasoning": "reasoning only"},
            }],
            "usage": {"completion_tokens": 2400},
        }

        with patch.dict(os.environ, {"GROQ_API_KEY": "test-key"}, clear=False):
            with self.assertRaisesRegex(RuntimeError, "finish_reason=length"):
                llm_generator._chat_groq("Write a title.", 0.6, 400)


if __name__ == "__main__":
    unittest.main()
