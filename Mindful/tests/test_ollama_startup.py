"""Ollama startup contract; all server and executable calls are mocked."""
import os
import unittest
from unittest.mock import patch

import requests
from mindful.core import ollama_startup as o

LOCAL = "http://127.0.0.1:11434"


class OllamaStartupTest(unittest.TestCase):
    def test_existing_service_is_not_restarted(self):
        with patch.object(o, "probe", return_value=["local-model"]), patch.object(o, "start_service") as start:
            self.assertEqual(o.ensure(LOCAL), ["local-model"])
            start.assert_not_called()

    def test_stopped_service_started_once(self):
        refused = requests.ConnectionError("offline")
        with patch.dict(os.environ, {"MINDFUL_AUTO_START_OLLAMA": "1"}), patch.object(o, "probe", side_effect=[refused, refused, []]), \
                patch.object(o, "installed_ollama", return_value="ollama.exe"), patch.object(o, "start_service") as start:
            self.assertEqual(o.ensure(LOCAL), [])
            start.assert_called_once_with("ollama.exe")

    def test_concurrent_start_is_reused(self):
        with patch.dict(os.environ, {"MINDFUL_AUTO_START_OLLAMA": "1"}), patch.object(o, "probe", side_effect=[requests.ConnectionError(), ["model"]]), \
                patch.object(o, "installed_ollama", return_value="ollama.exe"), patch.object(o, "start_service") as start:
            self.assertEqual(o.ensure(LOCAL), ["model"])
            start.assert_not_called()

    def test_remote_or_nondefault_endpoint_never_launches(self):
        for url in ("http://example.invalid:11434", "http://localhost:9000", "https://localhost:11434", "http://localhost:11434/path"):
            with self.subTest(url=url), patch.object(o, "probe", side_effect=requests.ConnectionError()), patch.object(o, "start_service") as start:
                self.assertIsNone(o.ensure(url))
                start.assert_not_called()

    def test_disabled_missing_or_unexpected_response(self):
        with patch.dict(os.environ, {"MINDFUL_AUTO_START_OLLAMA": "0"}), patch.object(o, "probe", side_effect=requests.ConnectionError()), patch.object(o, "start_service") as start:
            self.assertIsNone(o.ensure(LOCAL))
            start.assert_not_called()
        for error in (requests.HTTPError(), requests.Timeout(), ValueError(), KeyError()):
            with patch.object(o, "probe", side_effect=error), patch.object(o, "start_service") as start:
                self.assertIsNone(o.ensure(LOCAL))
                start.assert_not_called()
        with patch.dict(os.environ, {"MINDFUL_AUTO_START_OLLAMA": "1"}), patch.object(o, "probe", side_effect=requests.ConnectionError()), \
                patch.object(o, "installed_ollama", return_value=None), patch.object(o, "start_service") as start:
            self.assertIsNone(o.ensure(LOCAL))
            start.assert_not_called()

    def test_bounded_wait_and_failed_launch(self):
        for failure in (None, OSError("missing")):
            with patch.dict(os.environ, {"MINDFUL_AUTO_START_OLLAMA": "1"}), patch.object(o, "probe", side_effect=requests.ConnectionError()), \
                    patch.object(o, "installed_ollama", return_value="ollama.exe"), patch.object(o, "start_service", side_effect=failure) as start:
                self.assertIsNone(o.ensure(LOCAL, wait=0))
                start.assert_called_once()

    def test_command_is_local_and_no_model_arguments(self):
        with patch.object(o.subprocess, "Popen") as launch:
            o.start_service("installed-ollama.exe")
            self.assertEqual(launch.call_args.args[0], ["installed-ollama.exe", "serve"])
            self.assertEqual(launch.call_args.kwargs["env"]["OLLAMA_HOST"], "127.0.0.1:11434")
            self.assertFalse(launch.call_args.kwargs.get("shell", False))