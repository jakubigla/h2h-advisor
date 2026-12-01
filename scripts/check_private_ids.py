"""Fail when a file names one of the league ids in the local h2h-advisor config.

Usage:
    uv run python scripts/check_private_ids.py FILE ...

The ids are the Yahoo league ids (the ``[league."<id>"]`` tables) and their
``bbm_league_id`` values in the config file ``h2h_advisor.paths.config_file()``
resolves (``$H2H_ADVISOR_HOME/.config/h2h-advisor/config.toml``, else
``~/.config/h2h-advisor/config.toml``). A whole number equal to one, in a file's
path or text, is reported by file and line, never by the id itself. With no config
(CI, a fresh machine) it checks nothing and exits 0. ``uv.lock`` is skipped: its
package hashes hold digit runs that are not ids. The ``lint:private-ids`` task runs
it on the staged files; tests/test_packaging.py checks the id shapes in CI.
"""

import re
import sys
import tomllib
from pathlib import Path

from h2h_advisor import paths

SKIPPED_NAMES = {"uv.lock"}
FOUND = "a configured league id"


def configured_ids(config: Path) -> set[str]:
    """The Yahoo league ids and BBM league ids in the config; empty without one."""
    if not config.is_file():
        return set()
    leagues = tomllib.loads(config.read_text(encoding="utf-8")).get("league", {})
    ids = set(leagues)
    ids |= {str(section.get("bbm_league_id", "")) for section in leagues.values() if isinstance(section, dict)}
    return {league_id.strip() for league_id in ids if league_id.strip().isdigit()}


def findings(path: Path, pattern: re.Pattern[str]) -> list[str]:
    """One line per place the path or the file's text holds a configured id (masked in the path)."""
    shown = pattern.sub("<league id>", str(path))
    found = [f"{shown}: {FOUND} in the file name"] if shown != str(path) else []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return found
    for number, line in enumerate(text.splitlines(), start=1):
        if pattern.search(line):
            found.append(f"{shown}:{number}: {FOUND}")
    return found


def main(argv: list[str] | None = None) -> int:
    files = [Path(name) for name in (sys.argv[1:] if argv is None else argv)]
    config = paths.config_file()
    try:
        ids = configured_ids(config)
    except (tomllib.TOMLDecodeError, OSError) as error:
        print(f"check_private_ids: cannot read {config}: {error.__class__.__name__}", file=sys.stderr)
        return 2
    if not ids:
        return 0
    pattern = re.compile(r"(?<![0-9])(?:" + "|".join(sorted(ids)) + r")(?![0-9])")
    problems = [line for path in files if path.name not in SKIPPED_NAMES for line in findings(path, pattern)]
    for problem in problems:
        print(problem, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
