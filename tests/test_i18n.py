"""Every text exists in English and German, and each reader gets their own language."""

from __future__ import annotations

import ast
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from _base import IsolatedEnvTestCase

from hyprlink_desktop import config, gui, i18n
from hyprlink_desktop import policy as pol

PACKAGE = Path(__file__).resolve().parent.parent / "hyprlink_desktop"
GERMAN = json.loads((PACKAGE / "locale" / "de.json").read_text(encoding="utf-8"))
QML = sorted((PACKAGE / "qml").rglob("*.qml"))
QML_CALL = re.compile(r'I18n\.tr\(\s*("(?:[^"\\]|\\.)*")')


def _python_texts() -> set[str]:
    found = set()
    for path in PACKAGE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("tr", "tr_pc")):
                continue
            first = node.args[0]
            for part in (first.body, first.orelse) if isinstance(first, ast.IfExp) else (first,):
                if isinstance(part, ast.Constant):
                    found.add(part.value)
    return found


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"\{\w+\}", text))


class DictionaryTests(unittest.TestCase):
    def test_nothing_is_missing_or_left_over(self):
        # Texts that reach tr() through a variable.
        used = _python_texts() | set(config.MODULE_NAMES.values()) | {"System settings", "HyprLink colours"}
        for path in QML:
            used |= {json.loads(text) for text in QML_CALL.findall(path.read_text(encoding="utf-8"))}
        used |= set(re.findall(r"\{\{(.+?)\}\}", (PACKAGE / "web" / "index.html").read_text(encoding="utf-8")))
        self.assertGreater(len(used), 350)
        self.assertEqual(used - set(GERMAN), set(), "no German text")
        self.assertEqual(set(GERMAN) - used, set(), "German text nobody uses")

    def test_both_languages_fill_in_the_same_values(self):
        for english, german in GERMAN.items():
            self.assertEqual(_placeholders(english), _placeholders(german), english)
            self.assertTrue(german.strip(), english)
            self.assertNotIn("—", english + german)

    def test_qml_shows_no_text_past_the_dictionary(self):
        shown = re.compile(r'\b(?:text|title|subtitle|label|hint|placeholder): (?:[^"\n;]*\? )?"([A-Z][a-z]+[^"]*)"')
        names = {"HyprLink", "HyprLink ", "New Chat", "GitHub", "ChatGPT", "OpenAI", "Gemini", "English", "Deutsch"}
        for path in QML:
            self.assertEqual({t for t in shown.findall(path.read_text(encoding="utf-8")) if t not in names}, set(), path.name)


class LanguageTests(IsolatedEnvTestCase):
    def tearDown(self) -> None:
        i18n.use_request(None)
        super().tearDown()

    def _system(self, **env: str) -> str:
        clean = {k: "" for k in ("LC_ALL", "LC_MESSAGES", "LANG", "LANGUAGE")}
        with mock.patch.dict(os.environ, {**clean, **env}):
            return i18n.system_language()

    def test_follows_the_system(self):
        self.assertEqual(self._system(LANG="de_AT.UTF-8"), "de")
        self.assertEqual(self._system(LANG="en_US.UTF-8"), "en")
        self.assertEqual(self._system(LANG="fr_FR.UTF-8"), "en")
        self.assertEqual(self._system(LANG="de_DE.UTF-8", LC_MESSAGES="en_GB.UTF-8"), "en")
        self.assertEqual(self._system(LANG="en_US.UTF-8", LANGUAGE="fr:de"), "de")
        self.assertEqual(self._system(LANG="C.UTF-8", LANGUAGE="de"), "en")

    def test_the_setting_wins_and_can_go_back(self):
        self.assertEqual((i18n.choice(), i18n.tr("Settings")), ("auto", "Settings"))
        res = gui._handle_action({"action": "set_language", "language": "de"})
        self.assertEqual((res["language"], res["message"]), ("de", "Gespeichert"))
        self.assertEqual((config.load_user_config()["language"], i18n.tr("Settings")), ("de", "Einstellungen"))
        self.assertEqual(gui._handle_action({"action": "set_language", "language": "xx"})["language"], "auto")
        self.assertEqual(i18n.tr("Settings"), "Settings")

    def test_without_a_choice_it_follows_the_shell(self):
        settings, shell = self.tmp / "hyprlink-shell" / "settings.json", self.tmp / "quickshell"
        settings.parent.mkdir()
        settings.write_text('{"language": "de"}')
        with mock.patch.object(config, "XDG_CONFIG_HOME", self.tmp):
            self.assertEqual(i18n.pc_language(), "en")  # left over from a shell that is gone
            shell.mkdir()
            (shell / "shell.qml").touch()
            (shell / "hyprlink-shell.version").write_text("3.2.0")
            self.assertEqual((i18n.pc_language(), i18n.choice()), ("de", "auto"))
            for text in ('{"language": "auto"}', '{"language": ["de"]}', "[]", "broken"):
                settings.write_text(text)
                self.assertEqual(i18n.pc_language(), "en", text)
            settings.write_text('{"language": "de"}')
            i18n.set_choice("en")
            self.assertEqual(i18n.pc_language(), "en")

    def test_a_phone_is_answered_in_its_language_but_the_pc_keeps_its_own(self):
        i18n.use_request("de-DE,de;q=0.9,en;q=0.5")
        self.assertEqual((i18n.tr("Deny"), i18n.tr_pc("Deny")), ("Ablehnen", "Deny"))
        _auth, err = pol.authenticate_request({}, "192.168.1.9", limiter=mock.Mock(blocked=lambda *_a, **_k: False))
        self.assertEqual(err[1]["error"], "Dieses Handy ist nicht mehr angemeldet")
        i18n.set_choice("de")
        i18n.use_request("en")
        self.assertEqual((i18n.tr("Deny"), i18n.tr_pc("Deny")), ("Deny", "Ablehnen"))
        i18n.use_request("fr")
        self.assertEqual(i18n.tr("Deny"), "Ablehnen")

    def test_the_page_in_a_browser_speaks_the_language_of_the_browser(self):
        from hyprlink_desktop.routes import auth

        for header, lang, text in (("de-CH,de;q=0.9", "de", "Auf diesem PC läuft HyprLink"), ("en-GB", "en", "HyprLink is running on this PC")):
            i18n.use_request(header)
            request = mock.Mock()
            auth.web_app(request)
            page = request.h.send_bytes.call_args[0][1].decode()
            self.assertIn(f'<html lang="{lang}">', page)
            self.assertIn(text, page)
            self.assertNotIn("{{", page)

    def test_values_are_filled_in_once(self):
        self.assertEqual(i18n.tr("{name} copied", name="{name} $1"), "{name} $1 copied")


if __name__ == "__main__":
    unittest.main()
