from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import date
from enum import StrEnum
from typing import Literal


class Category(StrEnum):
    FG_PCT = "FG_PCT"
    FT_PCT = "FT_PCT"
    TPM = "TPM"
    PTS = "PTS"
    REB = "REB"
    AST = "AST"
    STL = "STL"
    BLK = "BLK"
    TO = "TO"


NINE_CAT: tuple[Category, ...] = (
    Category.FG_PCT,
    Category.FT_PCT,
    Category.TPM,
    Category.PTS,
    Category.REB,
    Category.AST,
    Category.STL,
    Category.BLK,
    Category.TO,
)


@dataclass(frozen=True)
class StatLine:
    fgm: float = 0.0
    fga: float = 0.0
    ftm: float = 0.0
    fta: float = 0.0
    tpm: float = 0.0
    pts: float = 0.0
    reb: float = 0.0
    ast: float = 0.0
    stl: float = 0.0
    blk: float = 0.0
    to: float = 0.0

    def __add__(self, other: StatLine) -> StatLine:
        if not isinstance(other, StatLine):
            return NotImplemented
        return StatLine(**{f.name: getattr(self, f.name) + getattr(other, f.name) for f in fields(self)})

    def scale(self, k: float) -> StatLine:
        return StatLine(**{f.name: getattr(self, f.name) * k for f in fields(self)})


@dataclass(frozen=True)
class Player:
    key: str
    name: str
    nba_team: str
    positions: tuple[str, ...]
    status: str | None = None
    yahoo_id: str | None = None


@dataclass(frozen=True)
class AnalystTag:
    """A Basketball Monster analyst's badge on a player: ``Josh`` / ``Buy Low`` and the
    tooltip note that explains it, which ends with its age (``(23.6h)``, ``(2.1d)``)."""

    analyst: str
    # Must Add, Maybe Add, Droppable, Watch, Stream, Buy Low, Sell High, Hold, some with a
    # league size ("Droppable 12 teams"); None for a badge that is only a note.
    tag: str | None
    note: str | None = None


@dataclass(frozen=True)
class YahooProjection:
    """Yahoo's projection of a player in one projection view of the players page: the
    games projected (``GP*``, fractional) and the per-game line (each total ÷ ``GP*``)."""

    games: float
    per_game: StatLine


@dataclass(frozen=True)
class ProjectedRow:
    """A row of a players page in a projection view: the player and his projection,
    None when Yahoo projects him no games."""

    player: Player
    projection: YahooProjection | None


@dataclass(frozen=True)
class PlayerValue:
    """A player's value over a pool of projections and his category values (z-scores)."""

    value: float
    cat_values: dict[Category, float]


@dataclass(frozen=True)
class RosteredPlayer:
    """A player on a fantasy team's roster, with the team that holds him."""

    player: Player
    team_id: str
    team_name: str
    # Yahoo's rest-of-season projection from the same players page; None when Yahoo
    # projects him no games or the page's projection columns could not be read.
    projection: YahooProjection | None = None
    # True when his row's projection columns were read, so a None projection means no
    # games; False when they could not be (or the list predates the flag): unknown.
    projection_read: bool = False


@dataclass(frozen=True)
class RosterEntry:
    player: Player
    slot: str  # PG, SG, G, SF, PF, F, C, Util, BN, IL, IL+


@dataclass(frozen=True)
class LeagueSettings:
    league_id: str
    name: str
    categories: tuple[Category, ...]
    roster_slots: dict[str, int]
    max_adds_per_week: int
    week_start: date
    week_end: date
    current_week: int
    lineup_effective: Literal["today", "tomorrow"]
    scoring_type: Literal["categories", "one_win"] = "categories"
    waiver_type: str | None = None  # raw "Waiver Type:" text
    faab: bool = False  # waivers are claimed with a FAB (free agent budget)
    # Yahoo status codes an IL slot takes ("IL-eligible statuses:"); None when the page
    # does not say, and then only the ruled-out statuses (OUT_STATUSES) are assumed.
    il_statuses: tuple[str, ...] | None = None
    il_unknown: tuple[str, ...] = ()  # labels of that line with no known status code
    il_direct_add: bool | None = None  # injured free agents may be added straight to IL


@dataclass(frozen=True)
class Matchup:
    league_id: str
    week: int
    opponent_team_id: str
    opponent_name: str
    my_totals: StatLine
    opp_totals: StatLine
    moves_used: int
    my_games_played: int | None = None
    my_games_total: int | None = None
    opp_games_played: int | None = None
    opp_games_total: int | None = None
    my_games_remaining: int | None = None
    opp_games_remaining: int | None = None
    cats_won: int | None = None
    cats_lost: int | None = None


@dataclass(frozen=True)
class ManagerActivity:
    """How actively a manager works the waiver wire: Yahoo's season Moves for the team,
    and the players it added this week."""

    team_id: str
    name: str
    moves: int  # season add/drop moves, the standings table's Moves column
    adds_this_week: int | None = None  # None: not read
    # False when every add on the page read is from this week and the page has a next
    # one: then adds_this_week is a lower bound.
    adds_complete: bool = True


@dataclass(frozen=True)
class FreeAgent:
    player: Player
    on_waivers: bool
    waiver_clear: date | None = None
    # Yahoo's rest-of-season projection from the players page he was listed on; None
    # when Yahoo projects him no games, the page's projection columns could not be
    # read, or the list came from elsewhere.
    projection: YahooProjection | None = None
    # True when his row's projection columns were read, so a None projection means no
    # games; False when they could not be, or the list came from elsewhere: unknown.
    projection_read: bool = False


@dataclass(frozen=True)
class Projection:
    player_key: str
    name: str
    nba_team: str
    per_game: StatLine
    value: float | None
    cat_values: dict[Category, float] = field(default_factory=dict)
    minutes: float | None = None  # projected minutes per game, where the page has the column
