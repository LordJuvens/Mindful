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
    with patch.object(gpu, "gpu_busy", return_value=False), patch.object(gpu, "_maybe_on_cpu", False), patch.object(gpu.requests, "post") as post:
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

    def test_model_returns_to_the_card_after_a_game(self):
        def ask(busy, vram):
            with patch.object(gpu, "gpu_busy", return_value=busy), patch.object(gpu.requests, "post") as post, \
                    patch.object(gpu, "_fallback_available", return_value=False), patch.object(gpu.requests, "get") as get:
                get.return_value.json.return_value = {"models": [{"name": "m", "size_vram": vram}]}
                gpu.llm_post(GENERATE, json={"model": "m", "prompt": "p"}, foreground=True)
            return [c.kwargs["json"] for c in post.call_args_list]
        self.assertEqual(ask(True, 0)[0]["options"]["num_gpu"], 0)
        first = ask(False, 0)
        self.assertEqual(first[0], {"model": "m", "keep_alive": 0})   # unloaded, then asked
        self.assertEqual(len(first), 2)
        self.assertEqual(len(ask(False, 0)), 1)                        # not again and again
        ask(True, 0)
        self.assertEqual(len(ask(False, 5)), 1)                        # already on the card


class RepeatTest(unittest.TestCase):
    def test_copied_sentences_count_as_repeating(self):
        from mindful.companion.personality import _check_response_similarity as same
        old = ("A nice name for a cat? Something like Bloom sounds lovely, tying into our quiet connection. "
               "It's strange how names can carry such meaning without being spoken aloud.")
        self.assertTrue(same("A name like Bloom feels right, tying into our quiet connection. It's strange how "
                             "names can carry such meaning without being spoken aloud.", [old]))
        self.assertFalse(same("I'm fine, a little sleepy. How was your day?", [old]))
        self.assertFalse(same("Yes, Bloom suits a black cat best, I think.", [old]))


if __name__ == "__main__":
    unittest.main()
