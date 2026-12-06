"""User configuration loaded from ``config.toml`` (missing file means defaults)."""

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import NoneType, UnionType
from typing import Literal, get_args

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
# Each table config.toml knows, with an example of it for an error naming one set as a plain value.
_TABLE_EXAMPLES = {
    "global": '[global] projections = "yahoo"',
    "league": '[league."<league id>"] stream_slots = 2',
    "limits": "[limits] yahoo_daily_pages = 250",
    "ttl_s": "[ttl_s] roster = 1200",
    "aliases": '[aliases] "Nic Claxton" = "Nicolas Claxton"',
    "presentation": '[presentation] format = "deck"',
}
TABLES = frozenset(_TABLE_EXAMPLES)
GLOBAL_KEYS = frozenset(
    {"never_drop", "projections", "drop_margin", "light_day_max_games", "rotation_mpg", "rotation_gain_mpg"}
)
# What a setting of each scalar type must be, in words, and an example for a setting with no default.
_KIND_WORDS = {int: "a whole number", float: "a number", str: "text"}
_KIND_EXAMPLES = {"stream_slots": "2", "max_adds": "7", "bbm_league_id": '"30101"'}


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
    # A table set as a plain value (`global = 1`, `limits = "x"`) would be iterated as one and
    # stop the server with a TypeError: refuse it, naming the table.
    for name in sorted(TABLES & set(data)):
        _check_table(data[name], f"[{name}]", _TABLE_EXAMPLES[name], path)
    for league_id, section in data.get("league", {}).items():
        where = f'[league."{league_id}"]'
        _check_table(section, where, f"{where} stream_slots = 2", path)
    global_section = data.get("global", {})
    _check_known(global_section, GLOBAL_KEYS, "[global]", "key", path)
    global_section = _check_scalars(Config, global_section, "[global]", path)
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
    _check_aliases(data.get("aliases", {}), path)
    _check_ttl_s(data.get("ttl_s", {}), path)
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


def _presentation(section: dict, path: Path) -> Presentation:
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
    return cls(**_check_scalars(cls, section, where, path))


def _scalar_kind(tp: object) -> type | None:
    """``int``, ``float`` or ``str`` for a field of that type, or of it or None; else None."""
    if isinstance(tp, UnionType):
        args = set(get_args(tp)) - {NoneType}
        tp = args.pop() if len(args) == 1 else None
    return tp if tp in _KIND_WORDS else None  # type: ignore[return-value]


def _check_scalars(cls: type, section: dict, where: str, path: Path) -> dict:
    """``section``, with each whole-number, number or text setting of ``cls`` checked against its type.

    A wrong-typed value would otherwise load as written and fail mid-tool-call at its first sum or
    comparison. A number takes a whole one; an unquoted id (``bbm_league_id = 30101``) is its text.
    """
    checked = dict(section)
    for f in fields(cls):
        kind = _scalar_kind(f.type)
        if kind is None or f.name not in section:
            continue
        value = section[f.name]
        if isinstance(value, bool):
            ok = False
        elif kind is str and isinstance(value, int):
            checked[f.name], ok = str(value), True
        else:
            ok = isinstance(value, (int, float) if kind is float else kind)
        if not ok:
            example = _KIND_EXAMPLES.get(f.name, f.default)
            raise ValueError(f"{where} {f.name} must be {_KIND_WORDS[kind]}, such as {f.name} = {example}, in {path}")
    return checked


def _check_table(section: object, where: str, example: str, path: Path) -> None:
    if not isinstance(section, dict):
        raise ValueError(f"{where} must be a table, such as {example}, in {path}")  # noqa: TRY004


def _check_known(section: dict, known: frozenset[str], where: str, kind: str, path: Path) -> None:
    unknown = sorted(set(section) - known)
    if unknown:
        raise ValueError(
            f"{where} has unknown {kind}(s) {', '.join(unknown)} in {path}; known {kind}s: {', '.join(sorted(known))}"
        )


def _check_never_drop(section: dict, where: str, path: Path) -> None:
    names = section.get("never_drop", [])
    if isinstance(names, str):
        raise ValueError(f"{where} never_drop must be a list of names, not a string, in {path}")  # noqa: TRY004
    if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
        raise ValueError(
            f'{where} never_drop must be a list of names, such as never_drop = ["Nikola Jokic"], in {path}'
        )


def _check_aliases(section: dict, path: Path) -> None:
    for name, to in section.items():
        if not isinstance(to, str):
            raise ValueError(  # noqa: TRY004
                f'[aliases] "{name}" must be set to a player\'s name, such as "Nic Claxton" = "Nicolas Claxton", '
                f"in {path}"
            )


def _check_ttl_s(section: dict, path: Path) -> None:
    _check_known(section, frozenset(_default_ttl_s()), "[ttl_s]", "key", path)
    for kind, seconds in section.items():
        if isinstance(seconds, bool) or not isinstance(seconds, int):
            raise ValueError(  # noqa: TRY004
                f"[ttl_s] {kind} must be a whole number of seconds, such as {kind} = 1200, in {path}"
            )
