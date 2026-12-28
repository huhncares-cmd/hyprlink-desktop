"""The language of HyprLink: the one chosen in its settings, otherwise the one of the desktop.

hyprlink-shell has a language setting as well; without a choice of its own HyprLink follows that
one, and without the shell or a choice there the language of the system.

The English text is the key, `locale/de.json` holds the German one; the QML pages read the same
file (qml/HyprCore/I18n.qml). Texts without a translation appear in English. The command line, log
messages and everything written for the AI model stay English.
"""

from __future__ import annotations

import contextvars
import functools
import json
import os
import re
from pathlib import Path

LANGUAGES = ("en", "de")
LOCALE_DIR = Path(__file__).resolve().parent / "locale"

# Set while the daemon answers a phone: errors then appear there in the language of the phone.
_request: contextvars.ContextVar[str] = contextvars.ContextVar("hyprlink_language", default="")


def _supported(raw: str) -> str:
    code = raw.strip().replace("-", "_").split("_")[0].split(".")[0].lower()
    return code if code in LANGUAGES else ""


def system_language() -> str:
    """Language of the session. Like gettext: LC_ALL before LC_MESSAGES before LANG."""
    raw = next((v for k in ("LC_ALL", "LC_MESSAGES", "LANG") if (v := os.environ.get(k, "").strip())), "")
    # LANGUAGE is a list of wishes, but gettext ignores it in the C locale.
    if raw and raw.split(".")[0] not in ("C", "POSIX"):
        for wish in os.environ.get("LANGUAGE", "").split(":"):
            if _supported(wish):
                return _supported(wish)
    if not raw:  # a user service may start without the variables of the session
        try:
            for line in Path("/etc/locale.conf").read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                if key.strip() in ("LANG", "LC_MESSAGES"):
                    raw = value.strip().strip("\"'")
        except OSError:
            pass
    return _supported(raw) or "en"


def shell_language() -> str:
    """The language chosen in the settings of hyprlink-shell, '' without the shell or a choice there."""
    from . import config, updates

    settings = config.read_json_dict(config.XDG_CONFIG_HOME / "hyprlink-shell" / "settings.json")
    chosen = settings.get("language")
    return chosen if chosen in LANGUAGES and updates.shell_version() else ""


def choice() -> str:
    """The setting: 'auto' (follow the desktop) or a language."""
    from . import config

    raw = str(config.load_user_config().get("language") or "auto").strip().lower()
    return raw if raw in LANGUAGES else "auto"


def set_choice(value: str) -> str:
    from . import config

    val = value if value in LANGUAGES else "auto"
    config.save_user_config({"language": val})
    return val


def pc_language() -> str:
    picked = choice()
    return shell_language() or system_language() if picked == "auto" else picked


def language() -> str:
    """Language of the reader: the phone while its request is answered, otherwise the PC's."""
    return _request.get() or _supported(os.environ.get("HYPRLINK_LANGUAGE", "")) or pc_language()


def use_request(accept_language: str | None) -> None:
    """Takes over the Accept-Language header of a request (the first language HyprLink speaks)."""
    wishes = (part.split(";")[0] for part in str(accept_language or "")[:200].split(","))
    _request.set(next((code for w in wishes if (code := _supported(w))), ""))


@functools.lru_cache(maxsize=None)
def _texts(lang: str) -> dict[str, str]:
    try:
        return json.loads((LOCALE_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _translate(lang: str, text: str, values: dict) -> str:
    out = _texts(lang).get(text, text) if lang != "en" else text
    return re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), out) if values else out


def tr(text: str, **values: object) -> str:
    """`text` for the reader, with {name} replaced from `values`."""
    return _translate(language(), text, values)


def tr_pc(text: str, **values: object) -> str:
    """`text` for the screen of this PC, also while a phone with another language is served."""
    return _translate(pc_language(), text, values)


def percent(value: object) -> str:
    return f"{value}\u00a0%" if pc_language() == "de" else f"{value}%"
