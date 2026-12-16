"""Model id validation for provider URLs (Gemini path interpolation)."""

from __future__ import annotations

import json
import unittest
from unittest import mock

from hyprlink_desktop.ai import parsing as ai_parsing
from hyprlink_desktop.ai import providers as ai_providers

from _base import IsolatedEnvTestCase


class GeminiModelIdTests(unittest.TestCase):
    def test_path_and_method_injection_is_rejected(self):
        for bad in (
            "gemini-2.5-flash:streamGenerateContent",
            "../tunedModels/x",
            "models/../../v1/files",
            "gemini/../../x",
            "tunedModels/my-model",
            "gemini-2.5-flash?key=x",
            "gemini 2.5",
            "-gemini",
            "",
        ):
            with self.subTest(bad), self.assertRaises(ValueError):
                ai_providers._validate_gemini_model_id(bad)

    def test_valid_ids_and_models_prefix(self):
        self.assertEqual(ai_providers._validate_gemini_model_id("gemini-3.5-flash"), "gemini-3.5-flash")
        self.assertEqual(ai_providers._validate_gemini_model_id(" models/gemini-2.5-pro "), "gemini-2.5-pro")
        self.assertEqual(ai_providers._validate_gemini_model_id("gemini-3-flash-preview_09"), "gemini-3-flash-preview_09")

    def test_generic_validator_still_allows_openai_compatible_ids(self):
        # OpenAI-compatible / OpenRouter / Ollama ids legitimately contain "/" and ":" (sent in JSON, not the URL path)
        self.assertEqual(ai_providers._validate_model_id("meta-llama/llama-4:free"), "meta-llama/llama-4:free")


class RunGeminiUrlTests(IsolatedEnvTestCase):
    def test_injected_model_never_reaches_the_url(self):
        urls: list[str] = []

        def fake_post(url, headers, payload, timeout=45):
            urls.append(url)
            return 200, json.dumps({"candidates": [{"content": {"parts": [{"text": "hi"}]}}]})

        turn = ai_parsing.Turn([], "gemini-2.5-flash:streamGenerateContent")
        with mock.patch.object(ai_providers, "http_post_json", side_effect=fake_post):
            ai_providers.run_gemini(turn, "key", [], "hello", None, False)
        self.assertTrue(urls)
        for url in urls:
            path_model = url.split("/models/", 1)[1]
            self.assertEqual(path_model.count(":"), 1, url)
            self.assertTrue(path_model.endswith(":generateContent"), url)
            self.assertNotIn("streamGenerateContent", url)


if __name__ == "__main__":
    unittest.main()
