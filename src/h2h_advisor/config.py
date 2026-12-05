"""User configuration loaded from ``config.toml`` (missing file means defaults)."""

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Literal

from h2h_advisor import paths
from h2h_advisor.identity import normalize_name

# Where the rest-of-season projections and the schedule come from: Yahoo's players pages
# and ESPN's scoreboard (the default: free), or Basketball Monster (needs a subscription).
# One source for every league.
PROJECTION_SOURCES = ("yahoo", "bbm")
# How the skills present an answer: console text (the default), or a slide deck in a theme the
# user names in words. The theme's colours, fonts and motif are worked out from it, never set.
PRESENTATION_FORMATS = ("console", "deck")
PRESENTATION_KEYS = frozenset({"format", "theme"})
HOUR = 3600
DAY = 24 * HOUR
TABLES = frozenset({"global", "league", "limits", "ttl_s", "aliases", "presentation"})
GLOBAL_KEYS = frozenset(
    {"never_drop", "projections", "drop_margin", "light_day_max_games", "rotation_mpg", "rotation_gain_mpg"}
)


def _default_ttl_s() -> dict[str, int]:
    return {
        "settings": 7 * DAY,
        "matchup": 20 * 60,
        "standings": DAY,  # the league home page's season Moves
        "adds": 2 * HOUR,  # the opponent's adds page
        "roster": 20 * 60,
        "free_agents": 60 * 60,
        "bbm_day": 3 * HOUR,
        "bbm_week": 12 * HOUR,
        "bbm_ros": 12 * HOUR,
        "espn_minutes": 6 * HOUR,
        "espn_schedule": 12 * HOUR,
    }


@dataclass
class Limits:
    yahoo_daily_pages: int = 250
    bbm_daily_pages: int = 80
    delay_min_s: float = 4.0
    delay_max_s: float = 9.0


@dataclass
class LeagueConfig:
    never_drop: list[str] = field(default_factory=list)
    stream_slots: int | None = None
    max_adds: int | None = None
    build: dict[str, list[str]] | None = None  # raw; parsed by analysis.build
    bbm_league_id: str | None = None  # BBM league option value; None: match by name


@dataclass
class Presentation:
    format: Literal["console", "deck"] = "console"
    theme: str | None = None


@dataclass
class Config:
    never_drop: list[str] = field(default_factory=list)
    leagues: dict[str, LeagueConfig] = field(default_factory=dict)
    limits: Limits = field(default_factory=Limits)
    ttl_s: dict[str, int] = field(default_factory=_default_ttl_s)
    drop_margin: float = 0.25
    aliases: dict[str, str] = field(default_factory=dict)
    light_day_max_games: int = 4
    rotation_mpg: float = 20.0  # recent minutes a night below which nobody counts as a rotation player
    # minutes above the baseline (BBM's projection; in Yahoo mode the season average) that show a new role
    rotation_gain_mpg: float = 3.0
    projections: Literal["yahoo", "bbm"] = "yahoo"
    presentation: Presentation = field(default_factory=Presentation)

    def never_drop_for(self, league_id: str) -> set[str]:
        names = list(self.never_drop)
        league = self.leagues.get(league_id)
        if league is not None:
            names += league.never_drop
        return {normalize_name(n) for n in names}


def load_config(path: Path | None = None) -> Config:
    path = path or paths.config_file()
    if not path.exists():
        return Config()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ValueError(f"invalid TOML in {path}: {e}") from e

    # A misspelt table or key (``[leagues."123"]``, ``[global] projection``) would otherwise
    # load as defaults without a word: refuse it, naming what is known.
    _check_known(data, TABLES, "config.toml", "table", path)
    global_section = data.get("global", {})
    _check_known(global_section, GLOBAL_KEYS, "[global]", "key", path)
    defaults = Config()
    leagues = data.get("league", {})
    _check_never_drop(global_section, "[global]", path)
    projections = global_section.get("projections", defaults.projections)
    if projections not in PROJECTION_SOURCES:
        raise ValueError(
            f"[global] projections must be one of {', '.join(map(repr, PROJECTION_SOURCES))}, "
            f"got {projections!r}, in {path}"
        )
    for league_id, section in leagues.items():
        _check_never_drop(section, f"[league.{league_id}]", path)
    return Config(
        never_drop=list(global_section.get("never_drop", [])),
        leagues={
            league_id: _build(LeagueConfig, section, f"[league.{league_id}]", path)
            for league_id, section in leagues.items()
        },
        limits=_build(Limits, data.get("limits", {}), "[limits]", path),
        ttl_s={**defaults.ttl_s, **data.get("ttl_s", {})},
        drop_margin=global_section.get("drop_margin", defaults.drop_margin),
        aliases=dict(data.get("aliases", {})),
        light_day_max_games=global_section.get("light_day_max_games", defaults.light_day_max_games),
        rotation_mpg=global_section.get("rotation_mpg", defaults.rotation_mpg),
        rotation_gain_mpg=global_section.get("rotation_gain_mpg", defaults.rotation_gain_mpg),
        projections=projections,
        presentation=_presentation(data.get("presentation", {}), path),
    )


def _presentation(section: object, path: Path) -> Presentation:
    if not isinstance(section, dict):  # `presentation = "deck"` instead of a [presentation] table
        raise ValueError(f'[presentation] must be a table, such as [presentation] format = "deck", in {path}')  # noqa: TRY004
    _check_known(section, PRESENTATION_KEYS, "[presentation]", "key", path)
    fmt = section.get("format", "console")
    if fmt not in PRESENTATION_FORMATS:
        raise ValueError(
            f"[presentation] format must be one of {', '.join(map(repr, PRESENTATION_FORMATS))}, got {fmt!r}, in {path}"
        )
    theme = section.get("theme")
    if theme is not None and not isinstance(theme, str):
        raise ValueError(f"[presentation] theme must be text, such as a club or colours, in {path}")
    theme = (theme or "").strip() or None
    if fmt == "deck" and theme is None:
        raise ValueError(f'[presentation] format = "deck" needs a theme (a club, colours, a mood), in {path}')
    return Presentation(format=fmt, theme=theme)


def _build[T](cls: type[T], section: dict, where: str, path: Path) -> T:
    """``cls(**section)``, with a key ``cls`` does not have reported as a ValueError."""
    known = {f.name for f in fields(cls)}  # type: ignore[arg-type]
    unknown = sorted(set(section) - known)
    if unknown:
        raise ValueError(
            f"{where} has unknown key(s) {', '.join(unknown)} in {path}; known keys: {', '.join(sorted(known))}"
        )
    return cls(**section)


def _check_known(section: dict, known: frozenset[str], where: str, kind: str, path: Path) -> None:
    unknown = sorted(set(section) - known)
    if unknown:
        raise ValueError(
            f"{where} has unknown {kind}(s) {', '.join(unknown)} in {path}; known {kind}s: {', '.join(sorted(known))}"
        )


def _check_never_drop(section: dict, where: str, path: Path) -> None:
    if isinstance(section.get("never_drop"), str):
        raise ValueError(f"{where} never_drop must be a list of names, not a string, in {path}")  # noqa: TRY004
