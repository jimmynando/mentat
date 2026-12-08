"""User settings, kept in a small TOML file: ~/.config/mentat/config.toml."""

import json
import os
import tomllib
from pathlib import Path


def path() -> Path:
    """Where settings live: $MENTAT_CONFIG, else the XDG config folder."""
    if override := os.environ.get("MENTAT_CONFIG"):
        return Path(override)
    config_home = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(config_home) / "mentat" / "config.toml"


def load() -> dict:
    """Read the settings. A missing or broken file counts as no settings."""
    try:
        return tomllib.loads(path().read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def online_search() -> bool:
    """Whether searches may also ask Feedly. On, unless the file says `online_search = false`."""
    return load().get("online_search") is not False


def set_value(key: str, value: str | int | bool) -> None:
    """Change one setting, keeping the others."""
    settings = load()
    settings[key] = value
    target = path()
    target.parent.mkdir(parents=True, exist_ok=True)
    # json.dumps writes strings, numbers and booleans in a form TOML also accepts.
    target.write_text(
        "".join(f"{name} = {json.dumps(val)}\n" for name, val in settings.items()),
        encoding="utf-8",
    )
