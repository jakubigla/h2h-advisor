"""Filesystem locations. Everything hangs off ``home()`` so tests can redirect it."""

import os
import re
import sys
from pathlib import Path


class RealHomeInTests(BaseException):
    """A test reached the user's real home: notes, cache, config or the Chrome profile could be overwritten.

    A ``BaseException``, like pytest's own ``Failed``, so no ``except Exception`` (a league's failure turned into a
    notice, an unreadable notes file) swallows it: the test fails instead.
    """


def home() -> Path:
    override = os.environ.get("H2H_ADVISOR_HOME")
    if override:
        return Path(override)
    if "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
        raise RealHomeInTests(
            "h2h-advisor refuses the real home folder under pytest: set H2H_ADVISOR_HOME to a temp dir "
            "(tests/conftest.py's autouse fixture does; a test collected without it must set it itself)"
        )
    return Path.home()


def _data_dir() -> Path:
    return home() / ".local" / "share" / "h2h-advisor"


def profile_dir() -> Path:
    return _data_dir() / "chrome-profile"


def cache_db() -> Path:
    return _data_dir() / "cache.db"


def notes_file() -> Path:
    return _data_dir() / "notes.json"


def cockpit_file() -> Path:
    """The running cockpit server's pid, port, token and start time (mode 0600)."""
    return _data_dir() / "cockpit.json"


def cockpit_model() -> Path:
    """The cockpit's last built model (a pickle, mode 0600), so a new server serves at once."""
    return _data_dir() / "cockpit-model.pickle"


def cockpit_log() -> Path:
    return _data_dir() / "cockpit.log"


def config_file() -> Path:
    return home() / ".config" / "h2h-advisor" / "config.toml"


def theme_file(theme: str) -> Path:
    """Where a deck theme's worked-out design is cached: one file per theme text."""
    slug = re.sub(r"[\W_]+", "-", theme.strip().lower()).strip("-")[:64] or "theme"
    return _data_dir() / "themes" / f"{slug}.json"
