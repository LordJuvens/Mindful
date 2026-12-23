"""What Mindful sends to Ollama. Run: python tests/test_llm_post.py"""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mindful.core import gpu  # noqa: E402

CHAT = "http://localhost:11434/api/chat"
GENERATE = "http://localhost:11434/api/generate"


def sent(url: str, body: dict) -> dict:
    with patch.object(gpu, "gpu_busy", return_value=False), patch.object(gpu.requests, "post") as post:
        gpu.llm_post(url, json=body)
    return post.call_args.kwargs["json"]


class LlmPostTest(unittest.TestCase):
    def test_chat_gets_one_system_message_first(self):
        body = {"system": "You are Echo.", "messages": [
            {"role": "system", "content": "[Earlier: tea]"}, {"role": "user", "content": "hi"}]}
        out = sent(CHAT, body)
        self.assertNotIn("system", out)
        self.assertEqual(out["messages"], [
            {"role": "system", "content": "You are Echo.\n\n[Earlier: tea]"}, {"role": "user", "content": "hi"}])
        self.assertEqual(len(body["messages"]), 2)  # the caller's list is untouched, for retries
        self.assertIn("system", body)

    def test_generate_keeps_system_field(self):
        self.assertEqual(sent(GENERATE, {"system": "S", "prompt": "p"})["system"], "S")

    def test_thinking_off_unless_asked(self):
        self.assertIs(sent(GENERATE, {"prompt": "p"})["think"], False)
        self.assertIs(sent(GENERATE, {"prompt": "p", "think": True})["think"], True)


if __name__ == "__main__":
    unittest.main()
