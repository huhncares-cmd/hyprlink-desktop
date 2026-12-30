"""API keys go to the server they were entered for, and those from the environment stay there."""

from __future__ import annotations

import os
import unittest
from unittest import mock

from hyprlink_desktop import ai_storage as store
from hyprlink_desktop import common as qc
from hyprlink_desktop.ai import oauth, providers

from _base import IsolatedEnvTestCase

NAMES = ("OPENAI_API_KEY", "GEMINI_API_KEY", "CUSTOM_API_KEY", "CUSTOM_API_BASE_URL", "MOONSHOT_API_KEY", "KIMI_API_KEY")


def env(**values: str):
    return mock.patch.dict(os.environ, {**dict.fromkeys(NAMES, ""), **values})


class KeyTests(IsolatedEnvTestCase):
    def _file(self) -> str:
        return store.config_path().read_text()

    def test_keys_from_the_environment_are_used_but_not_written(self) -> None:
        with env(OPENAI_API_KEY="sk-env-openai", GEMINI_API_KEY="env-gemini"):
            shown = store.load_config()["api_keys"]
            self.assertEqual((shown["openai_api"], shown["gemini_api"]), ("sk-env-openai", "env-gemini"))
            cfg, _ = store.apply_config_update({"screen_context": True, "api_keys": {"openai_api": "sk-env-openai"}})  # the field as it was filled
            self.assertEqual(cfg["api_keys"]["openai_api"], "sk-env-openai")
            self.assertNotIn("env", self._file())
            store.apply_config_update({"api_keys": {"openai_api": "sk-own"}})
            self.assertEqual(store.load_config()["api_keys"]["openai_api"], "sk-own")
        with env():
            self.assertEqual(store.load_config()["api_keys"], {"openai_api": "sk-own", "gemini_api": "", "custom": ""})

    def test_another_server_does_not_get_the_old_key(self) -> None:
        with env():
            store.apply_config_update({"provider": "custom", "base_url": "https://one.example/v1", "api_keys": {"custom": "key-one"}})
            store.apply_config_update({"base_url": "https://one.example/v2"})
            self.assertEqual(store.load_config()["api_keys"]["custom"], "key-one")
            for same in ({}, {"api_keys": {"custom": "key-one"}}):
                store.apply_config_update({"base_url": "https://one.example/v1", "api_keys": {"custom": "x"}})
                store.apply_config_update({"api_keys": {"custom": "key-one"}})
                cfg, _ = store.apply_config_update({"base_url": "https://two.example/v1", **same})
                self.assertEqual((cfg["base_url"], cfg["api_keys"]["custom"]), ("https://two.example/v1", ""))
                self.assertNotIn("key-one", self._file())
            cfg, _ = store.apply_config_update({"base_url": "http://localhost:11434/v1", "api_keys": {"custom": "key-two"}})
            self.assertEqual(cfg["api_keys"]["custom"], "key-two")

    def test_a_key_from_the_environment_has_its_server_too(self) -> None:
        def key(url: str) -> str:
            store.save_config({**store.DEFAULT_CONFIG, "base_url": url})
            return store.load_config()["api_keys"]["custom"]

        with env(MOONSHOT_API_KEY="moon"):
            self.assertEqual([key(u) for u in ("https://api.moonshot.ai/v1", "https://api.openai.com/v1", "https://moonshot.ai.evil.example/v1")], ["moon", "", ""])
        with env(CUSTOM_API_KEY="mine", CUSTOM_API_BASE_URL="https://own.example/v1"):
            self.assertEqual([key(u) for u in ("https://own.example/v1", "https://api.openai.com/v1", "https://other.example/v1")], ["mine", "mine", ""])
        with env(CUSTOM_API_KEY="mine"):
            self.assertEqual(key("https://other.example/v1"), "mine")


class CodexTests(IsolatedEnvTestCase):
    def test_the_codex_cli_stays_signed_in(self) -> None:
        codex = self.tmp / "auth.json"
        qc.write_json(codex, {"tokens": {"access_token": "a.b.c", "refresh_token": "belongs-to-codex"}})
        with mock.patch.object(oauth, "CODEX_AUTH_PATH", codex):
            status = oauth.get_oauth_status()
            self.assertEqual((status["connected"], status["borrowed"], status["refresh_token"]), (True, True, None))
            turn = mock.Mock(model="m")
            with mock.patch.object(providers, "call_codex", side_effect=PermissionError), mock.patch.object(oauth, "_token_request") as request, \
                    self.assertRaisesRegex(RuntimeError, "Codex CLI"):
                providers.run_codex_oauth(turn, status, "hi", None, False)
            request.assert_not_called()
            qc.write_json(oauth.oauth_path(), {"tokens": {"access_token": "d.e.f", "refresh_token": "ours"}})
            status = oauth.get_oauth_status()
            self.assertEqual((status["borrowed"], status["refresh_token"]), (False, "ours"))


if __name__ == "__main__":
    unittest.main()
