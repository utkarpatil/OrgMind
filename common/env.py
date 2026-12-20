"""Reads settings from the environment, falling back to the project's .env file.

Inside Docker, Compose passes .env in as environment variables. On the Mac, tools run from
the project folder read .env directly, so both work without extra setup.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_loaded = False


def load_env(path: Path = ROOT / ".env") -> None:
    """Copy KEY=VALUE lines from .env into os.environ, never overriding what is already set."""
    global _loaded
    if _loaded or not path.exists():
        _loaded = True
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0].strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)
    _loaded = True


def in_docker() -> bool:
    return Path("/.dockerenv").exists()


def get(key: str, default: str | None = None) -> str | None:
    load_env()
    return os.environ.get(key, default)


def require(key: str) -> str:
    value = get(key)
    if not value:
        raise RuntimeError(f"{key} is not set (see .env.example)")
    return value
