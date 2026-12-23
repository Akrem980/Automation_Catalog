"""Local configuration storage for grid-pulse.

Only non-secret settings are stored here.  The Active Directory domain is
kept in the user's application-config directory, not in the project folder.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path
from typing import Optional

APP_NAME = "grid-pulse"
CONFIG_FILENAME = "settings.json"
_DOMAIN_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class ConfigError(Exception):
    """Raised when grid-pulse settings exist but cannot be read safely."""


def config_directory() -> Path:
    """Return the platform-appropriate per-user configuration directory."""
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        if not base:
            base = str(Path.home() / "AppData" / "Roaming")
        return Path(base) / APP_NAME

    xdg_home = os.environ.get("XDG_CONFIG_HOME")
    base_path = Path(xdg_home).expanduser() if xdg_home else Path.home() / ".config"
    return base_path / APP_NAME


def settings_path() -> Path:
    """Return the full path to the JSON settings file."""
    return config_directory() / CONFIG_FILENAME


def validate_domain(domain: str) -> str:
    """Validate and normalize an AD DNS domain name.

    A domain must contain at least two DNS labels. Labels may contain ASCII
    letters, digits and internal hyphens, and must be 1-63 characters long.
    A trailing root dot is accepted and removed.
    """
    if not isinstance(domain, str):
        raise ValueError("The domain must be text.")

    normalized = domain.strip().rstrip(".").lower()
    if not normalized:
        raise ValueError("Enter an Active Directory DNS domain, for example 'akrem.local'.")
    if len(normalized) > 253:
        raise ValueError("The domain name cannot exceed 253 characters.")

    labels = normalized.split(".")
    if len(labels) < 2:
        raise ValueError("Enter a fully qualified domain with at least two labels.")

    for label in labels:
        if not 1 <= len(label) <= 63 or not _DOMAIN_LABEL_RE.fullmatch(label):
            raise ValueError(
                f"Invalid DNS label '{label}'. Use letters, digits, and internal hyphens."
            )

    return normalized


def load_domain(path: Optional[str | Path] = None) -> Optional[str]:
    """Load the saved AD domain, or return None when no setting exists.

    Raises ConfigError for malformed JSON, a missing/invalid domain field, or
    an unreadable settings file. Corrupt settings are not silently replaced.
    """
    source = Path(path) if path is not None else settings_path()
    if not source.exists():
        return None

    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Could not read settings file '{source}': {exc}") from exc

    if not isinstance(data, dict) or "domain" not in data:
        raise ConfigError("The settings file does not contain a valid 'domain' setting.")

    try:
        return validate_domain(data["domain"])
    except ValueError as exc:
        raise ConfigError(f"The saved AD domain is invalid: {exc}") from exc


def save_domain(domain: str, path: Optional[str | Path] = None) -> Path:
    """Validate and atomically save the AD domain; return the settings path."""
    normalized = validate_domain(domain)
    destination = Path(path) if path is not None else settings_path()
    destination.parent.mkdir(parents=True, exist_ok=True)

    payload = json.dumps({"domain": normalized}, indent=2, ensure_ascii=False) + "\n"
    temporary_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)

        os.replace(temporary_path, destination)
    except OSError:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    return destination
