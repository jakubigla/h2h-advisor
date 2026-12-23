"""Advisor service: fetch-or-cache, one browser session per call, graceful fallbacks.

Fake sources stand in for Yahoo and BBM; every source method "loads" a page through
the session the Advisor hands it, so page loads and session openings are counted
exactly as the real sources would cause them. No live site is touched.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from h2h_advisor import paths
from h2h_advisor import service as service_module
from h2h_advisor.analysis.outlook import analyze_week as analyze_week_ctx
from h2h_advisor.analysis.projection import lineup_by_day
from h2h_advisor.analysis.sits import Sit, SitPlan
from h2h_advisor.analysis.streamers import AddPlan, IlMove, PlannedMove
from h2h_advisor.analysis.value import z_values
from h2h_advisor.browser.ratelimit import DailyCapReached
from h2h_advisor.browser.session import BrowserBusy, FetchFailed, NeedsLogin, PageResult
from h2h_advisor.cache import Cache
from h2h_advisor.config import Config, LeagueConfig, Presentation
from h2h_advisor.identity import player_key
from h2h_advisor.models import (
    NINE_CAT,
    AnalystTag,
    Category,
    FreeAgent,
    LeagueSettings,
    ManagerActivity,
    Matchup,
    Player,
    Projection,
    RosteredPlayer,
    RosterEntry,
    StatLine,
    YahooProjection,
)
from h2h_advisor.service import BACKOFF_COOLDOWN_S, Advisor, _no_trades_reason, _Week, match_bbm_leagues
from h2h_advisor.sources.bbm.parsers import BbmPage, BbmRow, parse_page
from h2h_advisor.sources.errors import ParseError
from h2h_advisor.sources.espn import EspnError, RecentMinutes
from h2h_advisor.sources.yahoo import urls as yahoo_urls
from h2h_advisor.sources.yahoo.parsers import LeagueRef, TeamMoves, parse_league_list
from h2h_advisor.sources.yahoo.source import WAIVERS_LIMIT as YAHOO_WAIVERS_LIMIT

FIXTURES = Path(__file__).parent / "fixtures" / "yahoo"
BBM_FIXTURES = Path(__file__).parent / "fixtures" / "bbm"
NOW = datetime(2026, 11, 25, 17, 0, tzinfo=UTC)  # noon US Eastern, Wed 25 Nov
WEEK_START, WEEK_END = date(2026, 11, 23), date(2026, 11, 29)
A, B = "52201", "55501"
SLOTS = {"G": 1, "F": 1, "C": 1, "Util": 1, "BN": 2, "IL": 1}
SCHEDULE = {
    date(2026, 11, 25): frozenset({"LAL", "BOS", "MIA", "NYK", "DEN", "PHX"}),
    date(2026, 11, 26): frozenset({"LAL", "MIA", "DEN", "GSW"}),
    date(2026, 11, 27): frozenset({"BOS", "NYK", "PHX", "GSW", "CHI", "ATL"}),
    date(2026, 11, 28): frozenset({"LAL", "BOS", "DEN", "CHI"}),
    date(2026, 11, 29): frozenset({"MIA", "NYK", "PHX", "GSW", "ATL", "CHI"}),
}


def line(pts: float, reb: float = 4, ast: float = 3, tpm: float = 1.5) -> StatLine:
    return StatLine(
        fgm=pts * 0.18, fga=pts * 0.4, ftm=pts * 0.1, fta=pts * 0.13, tpm=tpm,
        pts=pts, reb=reb, ast=ast, stl=1.0, blk=0.6, to=1.8,
    )  # fmt: skip


@dataclass(frozen=True)
class P:
    name: str
    team: str
    positions: tuple[str, ...]
    value: float
    pts: float

    @property
    def key(self) -> str:
        return player_key(self.name, self.team)

    def player(self) -> Player:
        return Player(self.key, self.name, self.team, self.positions)


STAR = P("Star Guard", "LAL", ("PG", "SG"), 8.0, 28)
MID = P("Nickeil Alexander-Walker", "BOS", ("SF", "PF"), 3.0, 15)
BIG = P("Big Center", "DEN", ("C",), 5.0, 20)
WING = P("Bench Wing", "MIA", ("SF",), -1.0, 6)
SPARE = P("Spare Guard", "NYK", ("SG",), -0.5, 7)
OPP = [
    P("Opp One", "PHX", ("PG",), 6.0, 26),
    P("Opp Two", "BOS", ("PF",), 4.0, 18),
    P("Opp Three", "GSW", ("C",), 3.0, 16),
    P("Opp Four", "CHI", ("SF",), 2.0, 14),
]
HOT = P("Hot Pickup", "GSW", ("SF", "PF"), 2.0, 22)
WAIVER = P("Waiver Guy", "CHI", ("PG",), 4.0, 24)
MEH = P("Meh Center", "ATL", ("C",), -2.0, 5)
MINE = [STAR, MID, BIG, WING, SPARE]
MY_SLOTS = ["G", "F", "C", "Util", "BN"]
EVERYONE = [*MINE, *OPP, HOT, WAIVER, MEH]


def settings(league: str, name: str, **kw) -> LeagueSettings:
    base = {
        "league_id": league, "name": name, "categories": NINE_CAT, "roster_slots": SLOTS,
        "max_adds_per_week": 4, "week_start": WEEK_START, "week_end": WEEK_END,
        "current_week": 6, "lineup_effective": "today",
    }  # fmt: skip
    return LeagueSettings(**{**base, **kw})


def matchup(league: str, week: int = 6, moves_used: int = 1) -> Matchup:
    return Matchup(
        league_id=league, week=week, opponent_team_id="4", opponent_name="Rivals",
        my_totals=line(300, 120, 70, 30), opp_totals=line(320, 125, 72, 33),
        moves_used=moves_used,
    )  # fmt: skip


def bbm_row(
    p: P,
    games: float = 1.0,
    own=None,
    status: str | None = None,
    minutes: float | None = None,
    per_game: StatLine | None = None,
) -> BbmRow:
    cats = {c: p.value / 9 for c in NINE_CAT}
    return BbmRow(
        Projection(p.key, p.name, p.team, per_game or line(p.pts), p.value, cats, minutes),
        own=own, bbm_id=p.name, games=games, positions=p.positions, status=status,
    )  # fmt: skip


@dataclass
class World:
    leagues: list[LeagueRef] = field(
        default_factory=lambda: [
            LeagueRef(A, "Hoops League", "9", "My Team"),
            LeagueRef(B, "Big Men League", "9", "My Other Team"),
        ]
    )
    settings: dict[str, LeagueSettings] = field(
        default_factory=lambda: {
            A: settings(A, "Hoops League"),
            B: settings(B, "Big Men League", faab=True),
        }
    )
    matchups: dict[str, Matchup] = field(default_factory=lambda: {A: matchup(A), B: matchup(B)})
    moves: list[TeamMoves] = field(
        default_factory=lambda: [TeamMoves("9", "My Team", 20), TeamMoves("4", "Rivals", 40)]
    )
    adds: tuple[int, bool] = (1, True)  # the opponent's adds this week, whole
    league_options: dict[str, str] = field(
        default_factory=lambda: {
            "1001": "_1. Hoops League (Yahoo!)",
            "1002": "_2. Big Men Le… (Yahoo!)",
        }
    )
    # day -> teams whose games the games table omits (their players still have g = 1)
    omitted_games: dict[date, tuple[str, ...]] = field(default_factory=dict)
    day_games: dict[tuple[str, date], float] = field(default_factory=dict)  # override g
    ros_games: dict[str, float] = field(default_factory=dict)  # name -> ROS g
    proj_minutes: dict[str, float] = field(default_factory=dict)  # name -> BBM projected m/g
    bbm_status: dict[str, str] = field(default_factory=dict)  # name -> BBM injury label
    yahoo_status: dict[str, str] = field(default_factory=dict)  # name -> Yahoo injury status (O, Q)
    my_slots: list[str] = field(default_factory=lambda: list(MY_SLOTS))  # slot of each of MINE
    opp_slots: list[str] = field(default_factory=lambda: ["G", "F", "C", "Util"])  # slot of each of OPP
    stale_taken: tuple[str, ...] = ()  # names Yahoo's cached taken list still misses (added since)
    week_seq: list[int] = field(default_factory=list)  # week() answers, then the matchup's
    raise_on: dict[str, Exception] = field(default_factory=dict)  # site -> raised on fetch
    attempts: list[str] = field(default_factory=list)  # every fetch, even failed ones
    yahoo_waivers: list[FreeAgent] = field(
        default_factory=lambda: [
            FreeAgent(
                Player(WAIVER.key, WAIVER.name, WAIVER.team, ("PG", "SG")),
                on_waivers=True,
                waiver_clear=date(2026, 11, 27),
            )
        ]
    )
    # BBM name -> the shortened name Yahoo shows for the same player
    yahoo_names: dict[str, str] = field(default_factory=dict)
    # BBM free agents listed in the league view before the waiver player
    bbm_extra_fas: list[P] = field(default_factory=list)
    # rostered on Yahoo by a third team (BBM may still list them as free)
    yahoo_taken: list[P] = field(default_factory=list)
    # name -> ROS row changes: "rank", "value", "cats", "tags"
    ros_edit: dict[str, dict] = field(default_factory=dict)
    errors: dict[tuple[str, str], Exception] = field(default_factory=dict)
    needs_login: set[str] = field(default_factory=set)
    loads: list[str] = field(default_factory=list)
    history_calls: list[tuple[str, list[int]]] = field(default_factory=list)
    # Yahoo mode: the players pages carry Yahoo's projection (per game line(pts), GP*)
    projected: bool = False
    yahoo_games: dict[str, float] = field(default_factory=dict)  # name -> GP* (default 40; 0: no games)
    unread: set[str] = field(default_factory=set)  # names whose projection columns could not be read
    lines: dict[str, StatLine] = field(default_factory=dict)  # name -> BBM per-game line (default line(pts))

    def count(self, url: str) -> int:
        return self.loads.count(url)

    def yahoo_player(self, p: P) -> Player:
        name = self.yahoo_names.get(p.name, p.name)
        return Player(player_key(name, p.team), name, p.team, p.positions, self.yahoo_status.get(p.name))

    def with_projection(self, entry):
        """A players-page entry (RosteredPlayer or FreeAgent) as Yahoo mode reads it."""
        if not self.projected:
            return entry
        p = next(p for p in (*EVERYONE, *self.yahoo_taken, *self.bbm_extra_fas) if p.key == entry.player.key)
        games = self.yahoo_games.get(p.name, 40.0)
        projection = YahooProjection(games, line(p.pts)) if games > 0 else None
        player = replace(entry.player, yahoo_id=f"y-{p.name}")
        return replace(entry, player=player, projection=projection, projection_read=p.name not in self.unread)


class FakeSession:
    def __init__(self, world: World) -> None:
        self.world = world

    def fetch(self, site: str, url: str) -> PageResult:
        self.world.attempts.append(url)
        if site in self.world.raise_on:
            raise self.world.raise_on[site]
        if site in self.world.needs_login:
            raise NeedsLogin(site, "redirected to login")
        self.world.loads.append(url)
        return PageResult(url, url, "", NOW)


class FakeYahoo:
    def __init__(self, session, world: World) -> None:
        self.s, self.w = session, world

    def _load(self, method: str, league: str, *urls: str) -> None:
        for url in urls:
            self.s.fetch("yahoo", url)
        if (method, league) in self.w.errors:
            raise self.w.errors[(method, league)]

    def leagues(self):
        self._load("leagues", "", "y/home")
        return self.w.leagues

    def settings(self, league):
        self._load("settings", league, f"y/settings/{league}", f"y/matchup/{league}")
        return self.w.settings[league]

    def week(self, league):
        self._load("week", league, f"y/matchup/{league}")
        s = self.w.settings[league]
        week = self.w.week_seq.pop(0) if self.w.week_seq else self.w.matchups[league].week
        return (week, s.week_start, s.week_end)

    def matchup(self, league, week=None):
        self._load("matchup", league, f"y/matchup/{league}", f"y/team/{league}/9")
        return self.w.matchups[league]

    def moves(self, league):
        self._load("moves", league, f"y/league/{league}")
        return self.w.moves

    def adds_since(self, league, team_id, since):
        assert since == self.w.settings[league].week_start
        self._load("adds", league, f"y/adds/{league}/{team_id}")
        return self.w.adds

    def history(self, league, weeks):
        self.w.history_calls.append((league, list(weeks)))
        self._load("history", league, *[f"y/matchup/{league}?week={n}" for n in weeks])
        return [replace(matchup(league, week=n, moves_used=0)) for n in weeks]

    def roster(self, league, team_id):
        self._load("roster", league, f"y/team/{league}/{team_id}")
        if str(team_id) == "9":
            return [RosterEntry(self.w.yahoo_player(p), s) for p, s in zip(MINE, self.w.my_slots, strict=True)]
        return [RosterEntry(self.w.yahoo_player(p), s) for p, s in zip(OPP, self.w.opp_slots, strict=True)]

    def free_agents(self, league, limit=50, position=None):
        self._load("free_agents", league, f"y/players/{league}?status=A")
        listed = [FreeAgent(HOT.player(), False), FreeAgent(MEH.player(), False), *self.w.yahoo_waivers]
        return [self.w.with_projection(f) for f in listed]

    def waivers(self, league):
        self._load("waivers", league, f"y/players/{league}?status=W")
        return [self.w.with_projection(f) for f in self.w.yahoo_waivers]

    def taken(self, league):
        self._load("taken", league, f"y/players/{league}?status=T")
        teams = [("9", "My Team", MINE), ("4", "Rivals", OPP), ("5", "Third Team", self.w.yahoo_taken)]
        return [
            self.w.with_projection(RosteredPlayer(self.w.yahoo_player(p), tid, name))
            for tid, name, ps in teams
            for p in ps
            if p.name not in self.w.stale_taken
        ]


class FakeBbm:
    def __init__(self, session, world: World) -> None:
        self.s, self.w = session, world

    def _page(self, rows, game_date=None, league=None, games=(), uncovered=()) -> BbmPage:
        return BbmPage(
            rows,
            game_date,
            "All",
            league,
            dict(self.w.league_options),
            games,
            uncovered,
        )

    def day(self, d):
        self.s.fetch("bbm", f"b/day/{d.isoformat()}")
        if ("day", d.isoformat()) in self.w.errors:
            raise self.w.errors[("day", d.isoformat())]
        teams = SCHEDULE.get(d, frozenset())
        ordered = sorted(teams)
        games = tuple(zip(ordered[::2], ordered[1::2], strict=True))
        omitted = self.w.omitted_games.get(d, ())
        games = tuple(g for g in games if not set(g) & set(omitted))
        listed = {t for g in games for t in g}
        uncovered = tuple(sorted(teams - listed)) if omitted else ()
        rows = [
            bbm_row(
                p,
                games=self.w.day_games.get((p.name, d), 1.0),
                status=self.w.bbm_status.get(p.name),
                per_game=self.w.lines.get(p.name),
            )
            for p in EVERYONE
            if p.team in teams
        ]
        return self._page(rows, game_date=d, games=games, uncovered=uncovered)

    def ros(self):
        self.s.fetch("bbm", "b/ros")
        rows = [
            bbm_row(
                p,
                games=self.w.ros_games.get(p.name, 40),
                status=self.w.bbm_status.get(p.name),
                minutes=self.w.proj_minutes.get(p.name),
                per_game=self.w.lines.get(p.name),
            )
            for p in (*EVERYONE, *self.w.bbm_extra_fas)
        ]
        return self._page([self._edited(r) for r in rows])

    def _edited(self, row: BbmRow) -> BbmRow:
        edit = self.w.ros_edit.get(row.projection.name)
        if not edit:
            return row
        cats = edit.get("cats", row.projection.cat_values)
        projection = replace(
            row.projection,
            value=edit.get("value", row.projection.value),
            cat_values=dict(cats),
        )
        return replace(row, projection=projection, rank=edit.get("rank"), tags=edit.get("tags", ()))

    def league_view(self, bbm_league_id):
        self.s.fetch("bbm", f"b/league/{bbm_league_id}")
        if ("league_view", bbm_league_id) in self.w.errors:
            raise self.w.errors[("league_view", bbm_league_id)]
        st = self.w.bbm_status.get
        rows = [bbm_row(p, own="mine") for p in MINE]
        rows += [bbm_row(p, own="free_agent", status=st(p.name)) for p in (HOT, MEH)]
        rows += [bbm_row(p, own="free_agent") for p in self.w.bbm_extra_fas]
        rows += [bbm_row(WAIVER, own="waivers", status=st(WAIVER.name))]
        return self._page(rows, league=bbm_league_id)


class Factory:
    def __init__(self, world: World) -> None:
        self.world = world
        self.calls = 0
        self.busy = False

    def __call__(self):
        self.calls += 1
        return self._open()

    @contextmanager
    def _open(self):
        if self.busy:
            raise BrowserBusy()
        yield FakeSession(self.world)


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += timedelta(**kw)


@dataclass
class Rig:
    advisor: Advisor
    world: World
    factory: Factory
    clock: Clock
    cache: Cache


@pytest.fixture
def make(tmp_path):
    built = 0

    def build(world: World | None = None, config: Config | None = None, espn=None, bbm_source=None) -> Rig:
        nonlocal built
        built += 1
        world = world or World()
        factory, clock = Factory(world), Clock()
        cache = Cache(tmp_path / f"cache{built}.db")
        advisor = Advisor(
            config or Config(projections="bbm"),
            cache,
            factory,
            clock,
            yahoo_source=lambda session, index, today: FakeYahoo(session, world),
            bbm_source=bbm_source or (lambda session, index: FakeBbm(session, world)),
            espn_source=espn,
        )
        return Rig(advisor, world, factory, clock, cache)

    return build


def ages(env) -> dict[str, object]:
    return {a.source: a for a in env.ages}


# -- fetch-or-cache --------------------------------------------------------------


def test_fresh_cache_does_not_open_browser(make):
    rig = make()
    first = rig.advisor.matchup(A)
    assert rig.factory.calls == 1
    rig.clock.advance(minutes=5)
    again = rig.advisor.matchup(A)
    assert rig.factory.calls == 1
    assert again.data == first.data
    assert again.notices == []
    assert all(not a.stale for a in again.ages)


def test_stale_triggers_single_session_for_whole_call(make):
    rig = make()
    env = rig.advisor.analyze_week("hoops")
    assert env.data is not None
    assert rig.factory.calls == 1
    # settings, week and matchup share one load of the matchup page (memoised per call)
    assert rig.world.count(f"y/matchup/{A}") == 1
    assert rig.world.count(f"y/team/{A}/9") == 1


def test_needs_login_returns_cached_stale_with_notice(make):
    rig = make()
    before = rig.advisor.matchup(A).data
    rig.clock.advance(minutes=30)
    rig.world.needs_login.add("yahoo")
    calls_before, attempts_before = rig.factory.calls, len(rig.world.attempts)

    env = rig.advisor.matchup(A)

    assert env.data == before
    assert ages(env)[f"yahoo:matchup:{A}"].stale is True
    login = [n for n in env.notices if n.startswith("yahoo needs login")]
    assert login and "/h2h-advisor:setup" in login[0]
    assert "uv run --directory <path to the h2h-advisor plugin> h2h-advisor login" in login[0]
    assert rig.factory.calls == calls_before + 1
    assert len(rig.world.attempts) == attempts_before + 1  # one attempt, no retry


def test_needs_login_stops_every_later_yahoo_fetch_in_the_call(make):
    rig = make()
    rig.advisor.list_leagues()
    rig.world.needs_login.add("yahoo")
    attempts_before = len(rig.world.attempts)
    env = rig.advisor.analyze_week(A)  # settings, week, matchup, rosters all missing
    assert env.data is None
    assert len(rig.world.attempts) == attempts_before + 1


def test_daily_cap_returns_cached_with_notice(make):
    rig = make()
    before = rig.advisor.matchup(A).data
    rig.clock.advance(minutes=30)
    rig.world.raise_on["yahoo"] = DailyCapReached("yahoo", 250)
    env = rig.advisor.matchup(A)
    assert env.data == before
    assert ages(env)[f"yahoo:matchup:{A}"].stale is True
    assert any("daily page-load cap reached for yahoo (250)" in n for n in env.notices)


@pytest.mark.parametrize("status", [403, 429, 500, 503])
def test_blocking_status_backs_off_the_site_for_the_rest_of_the_call(make, status):
    rig = make()
    rig.advisor.list_leagues()
    rig.clock.advance(minutes=30)
    rig.world.raise_on["yahoo"] = FetchFailed("yahoo", status)
    attempts_before = len(rig.world.attempts)
    env = rig.advisor.analyze_week(A)  # settings, week, matchup, rosters all missing
    assert len(rig.world.attempts) == attempts_before + 1  # no further Yahoo URL
    assert any(f"yahoo answered {status}: backing off" in n for n in env.notices)


def test_back_off_persists_across_calls_then_expires(make):
    rig = make()
    before = rig.advisor.matchup(A).data
    rig.clock.advance(minutes=30)
    rig.world.raise_on["yahoo"] = FetchFailed("yahoo", 429)
    rig.advisor.matchup(A)
    del rig.world.raise_on["yahoo"]
    attempts_before = len(rig.world.attempts)

    rig.clock.advance(minutes=5)
    env = rig.advisor.matchup(A)  # still cooling down: cached, no load
    assert env.data == before
    assert len(rig.world.attempts) == attempts_before
    assert ages(env)[f"yahoo:matchup:{A}"].stale is True
    assert any("yahoo backed off until" in n for n in env.notices)
    assert rig.advisor.status().data["sites"]["yahoo"]["backed_off_until"] is not None

    rig.clock.advance(minutes=BACKOFF_COOLDOWN_S // 60)
    env = rig.advisor.matchup(A)
    assert len(rig.world.attempts) > attempts_before  # loads again
    assert not any("back" in n for n in env.notices)
    assert rig.advisor.status().data["sites"]["yahoo"]["backed_off_until"] is None


def test_other_fetch_failures_do_not_back_off(make):
    rig = make()
    rig.advisor.list_leagues()
    rig.clock.advance(minutes=30)
    rig.world.raise_on["yahoo"] = FetchFailed("yahoo", 404)
    attempts_before = len(rig.world.attempts)
    rig.advisor.analyze_week(A)
    assert len(rig.world.attempts) > attempts_before + 1  # each URL is still tried
    assert rig.cache.get("backoff:yahoo") is None


def test_busy_refresh_within_ttl_is_not_stale(make):
    rig = make()
    rig.advisor.matchup(A)
    rig.clock.advance(minutes=5)
    rig.factory.busy = True
    env = rig.advisor.matchup(A, refresh=True)
    assert "browser busy in another session; showing cached data" in env.notices
    assert ages(env)[f"yahoo:matchup:{A}"].stale is False


def test_value_error_from_a_source_is_a_notice(make):
    world = World(errors={("matchup", A): ValueError("odd page")})
    env = make(world).advisor.matchup(A)
    assert env.data is None
    assert any("odd page" in n for n in env.notices)


def test_needs_login_is_remembered_by_status(make):
    rig = make()
    rig.advisor.matchup(A)
    rig.clock.advance(minutes=30)
    rig.world.needs_login.add("yahoo")
    rig.advisor.matchup(A)
    status = rig.advisor.status().data
    assert status["sites"]["yahoo"]["logged_in"] is False
    assert status["sites"]["yahoo"]["daily_cap"] == 250
    assert "matchup" in status["cache"]


def test_busy_returns_cached_with_notice(make):
    rig = make()
    before = rig.advisor.matchup(A).data
    rig.clock.advance(minutes=30)
    rig.factory.busy = True
    env = rig.advisor.matchup(A)
    assert env.data == before
    assert "browser busy in another session; showing cached data" in env.notices
    assert ages(env)[f"yahoo:matchup:{A}"].stale is True


def test_no_cache_and_busy_gives_none(make):
    rig = make()
    rig.advisor.list_leagues()
    rig.factory.busy = True
    env = rig.advisor.matchup(A)
    assert env.data is None
    assert "browser busy in another session; showing cached data" in env.notices


def test_refresh_floor_120s(make):
    rig = make()
    rig.advisor.matchup(A)
    rig.clock.advance(seconds=60)
    rig.advisor.matchup(A, refresh=True)
    assert rig.factory.calls == 1
    rig.clock.advance(seconds=90)
    rig.advisor.matchup(A, refresh=True)
    assert rig.factory.calls == 2


def test_parse_error_names_page_and_gives_none(make):
    world = World(errors={("matchup", A): ParseError("matchup", "no stat table")})
    rig = make(world)
    env = rig.advisor.matchup(A)
    assert env.data is None
    assert any("matchup" in n and "no stat table" in n for n in env.notices)


def test_league_name_lookup_ambiguous_raises(make):
    world = World()
    world.leagues = [
        LeagueRef(A, "Hoops League", "9", "x"),
        LeagueRef(B, "Hoops Cup", "9", "y"),
    ]
    rig = make(world)
    with pytest.raises(ValueError, match="Hoops League") as exc:
        rig.advisor.matchup("hoops")
    assert "Hoops Cup" in str(exc.value)
    assert rig.advisor.matchup("CUP").data.league_id == B
    assert rig.advisor.matchup(A).data.league_id == A


def test_settings_week_comes_from_matchup_ttl_data(make):
    rig = make()
    rig.advisor.league_settings(A)
    rig.world.matchups[A] = matchup(A, week=7)
    rig.clock.advance(hours=1)  # settings (7 d) still fresh, week info (20 min) stale
    env = rig.advisor.league_settings(A)
    assert env.data.current_week == 7
    assert rig.world.count(f"y/settings/{A}") == 1


def test_settings_and_week_share_matchup_page_with_real_yahoo_source(tmp_path):
    pages = {
        yahoo_urls.home(): "home.html",
        yahoo_urls.league_settings(52201): "settings_52201.html",
        yahoo_urls.matchup(52201): "matchup_52201.html",
    }
    loads: list[str] = []

    class Session:
        def fetch(self, site, url):
            loads.append(url)
            return PageResult(url, url, (FIXTURES / pages[url]).read_text("utf-8"), NOW)

    @contextmanager
    def factory():
        yield Session()

    advisor = Advisor(Config(projections="bbm"), Cache(tmp_path / "c.db"), factory, Clock())
    env = advisor.league_settings("52201")
    assert env.data.current_week == 6
    assert loads.count(yahoo_urls.matchup(52201)) == 1


# -- week projections from day pages -----------------------------------------------


def test_week_projections_use_day_pages(make):
    healthy = make().advisor.analyze_week(A).data["analysis"]
    world = World(day_games={(BIG.name, date(2026, 11, 26)): 0.0})
    rig = make(world)
    hurt = rig.advisor.analyze_week(A).data["analysis"]
    # Big Center is projected not to play on 26 Nov: that day loses his points.
    assert healthy.my_proj.pts - hurt.my_proj.pts == pytest.approx(BIG.pts)
    days = [f"b/day/{d.isoformat()}" for d in sorted(SCHEDULE)]
    assert [rig.world.count(u) for u in days] == [1, 1, 1, 1, 1]


def test_short_yahoo_name_gets_its_bbm_projection(make):
    full = make().advisor.analyze_week(A)
    world = World(yahoo_names={MID.name: "N. Alexander-Walker"})
    short = make(world).advisor.analyze_week(A)
    assert not any("no BBM projection" in n for n in short.notices)
    assert short.data["analysis"].my_proj.pts == pytest.approx(full.data["analysis"].my_proj.pts)
    assert short.data["analysis"].my_proj.pts > 0


def test_short_opponent_name_gets_its_bbm_projection(make):
    full = make().advisor.analyze_week(A)
    world = World(yahoo_names={OPP[0].name: "O. One"})
    short = make(world).advisor.analyze_week(A)
    assert not any("no BBM projection" in n for n in short.notices)
    assert short.data["analysis"].opp_proj.pts == pytest.approx(full.data["analysis"].opp_proj.pts)


def test_unmatched_yahoo_name_is_still_reported_without_a_projection(make):
    world = World(yahoo_names={MID.name: "Z. Unknown-Person"})
    env = make(world).advisor.analyze_week(A)
    assert any("no BBM projection for Z. Unknown-Person" in n for n in env.notices)


def test_unavailable_day_page_leaves_that_day_out_with_notice(make):
    world = World(errors={("day", "2026-11-26"): ParseError("bbm", "no table")})
    healthy = make().advisor.analyze_week(A).data["analysis"]
    env = make(world).advisor.analyze_week(A)
    # 26 Nov has neither schedule nor projections: Star, Big and Wing (LAL, DEN, MIA)
    # play that day in the healthy week, and nothing is invented in their place.
    lost = STAR.pts + BIG.pts + WING.pts
    assert healthy.my_proj.pts - env.data["analysis"].my_proj.pts == pytest.approx(lost)
    assert any("2026-11-26" in n and "unavailable" in n for n in env.notices)


def test_no_day_page_at_all_means_no_week_analysis(make):
    world = World(errors={("day", d.isoformat()): ParseError("bbm", "no table") for d in SCHEDULE})
    env = make(world).advisor.analyze_week(A)
    assert env.data is None
    assert any("no BBM day page available" in n for n in env.notices)


def test_schedule_comes_from_day_pages_and_has_no_separate_source(make):
    rig = make()
    env = rig.advisor.analyze_week(A)
    sources = {a.source for a in env.ages}
    assert not any(s.startswith("nba") or s.endswith("schedule") for s in sources)
    assert {f"bbm:day:{d.isoformat()}" for d in SCHEDULE} <= sources


def test_today_page_is_loaded_for_the_schedule_when_lineups_take_effect_tomorrow(
    make,
):
    world = World()
    world.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    rig = make(world)
    rig.advisor.analyze_week(A)
    assert rig.world.count("b/day/2026-11-25") == 1


def test_day_without_games_is_an_empty_schedule_day(make):
    rig = make()
    day = date(2026, 11, 24)  # not in SCHEDULE: the fake page lists no games
    env = rig.advisor.schedule(day, day)
    assert env.data == {day: []}


def test_analyze_week_envelope_has_objective_build_and_targets(make):
    world = World()
    world.settings[A] = settings(A, "Hoops League", scoring_type="one_win")
    data = make(world).advisor.analyze_week(A).data
    assert data["objective"] == "one_win"
    assert data["matchup_win_prob"] == data["analysis"].matchup_win_prob
    assert data["expected_cats_won"] == data["analysis"].expected_cats_won
    assert len(data["targets"]) == 5
    assert "build" in data and "at_risk_strong" in data
    assert (data["sits"] is None) != (data["sit_reason"] is None)


def test_brief_carries_sits_and_says_they_ignore_the_planned_adds(make, monkeypatch):
    seen = make().advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert (seen["sits"] is None) != (seen["sit_reason"] is None)

    plan = SitPlan([], {}, "categories", 4.0, 4.2, 0.5, 0.6)
    monkeypatch.setattr(service_module, "plan_sits", lambda ctx, build: (plan, None))
    brief = make().advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert brief["sits"] is plan and brief["sit_reason"] is None
    said = "Sits are scored on the roster as it is, without the planned adds"
    assert brief["potential"].moves and said in brief["facts"]

    monkeypatch.setattr(service_module, "plan_sits", lambda ctx, build: (None, "none pays"))
    brief = make().advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert brief["sits"] is None and brief["sit_reason"] == "none pays"
    assert brief["potential"].moves and said not in brief["facts"]


# -- free agents, BBM league match, waivers ------------------------------------------


def no_taken(*leagues: str) -> dict:
    """World errors: Yahoo's list of rostered players cannot be read, so who is free
    falls back to BBM's league view."""
    return {("taken", lg): ParseError("players", "no table") for lg in leagues}


def test_who_is_free_is_decided_by_yahoo_rosters_not_bbm(make):
    # BBM still lists Hot Pickup as a free agent; on Yahoo another team has him.
    rig = make(World(yahoo_taken=[HOT]))
    env = rig.advisor.free_agents(B)
    assert {f.player.key for f in env.data["free_agents"]} == {MEH.key, WAIVER.key}
    assert rig.world.count(f"y/players/{B}?status=T") == 1
    assert not any(u.startswith("b/league/") for u in rig.world.loads)
    assert not any("bbm_league_id" in n or "matched" in n for n in env.notices)
    options = rig.advisor.rank_streamers(B, "rest_of_week").data["options"]
    assert HOT.key not in {o.add.key for o in options}


def test_rostered_player_is_matched_by_yahoo_short_name_or_across_a_trade(make):
    short = World(yahoo_taken=[HOT], yahoo_names={HOT.name: "H. Pickup"})
    traded = World(yahoo_taken=[replace(HOT, team="NYK")])  # BBM still has him on GSW
    for world in (short, traded):
        fas = make(world).advisor.free_agents(B).data["free_agents"]
        assert HOT.key not in {f.player.key for f in fas}


def test_unreadable_yahoo_rosters_fall_back_to_bbm_with_a_notice(make):
    rig = make(World(errors=no_taken(B)))
    env = rig.advisor.free_agents(B)
    assert rig.world.count("b/league/1002") == 1
    assert any("can lag behind Yahoo" in n for n in env.notices)
    assert {f.player.key for f in env.data["free_agents"]} == {HOT.key, MEH.key, WAIVER.key}


def test_bbm_league_auto_match_unique(make):
    rig = make(World(errors=no_taken(B)))
    env = rig.advisor.free_agents("Big Men")
    assert rig.world.count("b/league/1002") == 1
    assert rig.world.count(f"y/players/{B}?status=A") == 0
    keys = {f.player.key for f in env.data["free_agents"]}
    assert keys == {HOT.key, MEH.key, WAIVER.key}


def test_bbm_league_ambiguous_falls_back_to_yahoo_with_notice(make):
    world = World(
        league_options={"1001": "_1. Hoops… (Yahoo!)", "1003": "_3. Hoops Lea…"},
        errors=no_taken(A),
    )
    rig = make(world)
    env = rig.advisor.free_agents(A)
    assert rig.world.count(f"y/players/{A}?status=A") == 1
    assert not any(u.startswith("b/league/") for u in rig.world.loads)
    notice = next(n for n in env.notices if "set bbm_league_id for Hoops League" in n)
    # The option value is what goes in the config, so the notice carries it.
    assert "1001 = _1. Hoops… (Yahoo!); 1003 = _3. Hoops Lea…" in notice
    assert {f.player.key for f in env.data["free_agents"]} == {
        HOT.key,
        MEH.key,
        WAIVER.key,
    }


def test_configured_bbm_league_id_wins(make):
    config = Config(leagues={A: LeagueConfig(bbm_league_id="1002")}, projections="bbm")
    rig = make(World(errors=no_taken(A)), config=config)
    rig.advisor.free_agents(A)
    assert rig.world.count("b/league/1002") == 1


def test_waiver_merge_takes_date_and_positions_from_yahoo(make):
    rig = make()
    env = rig.advisor.free_agents(B)
    waiver = next(f for f in env.data["free_agents"] if f.player.key == WAIVER.key)
    assert waiver.on_waivers and waiver.waiver_clear == date(2026, 11, 27)
    assert waiver.player.positions == ("PG", "SG")
    assert env.data["claims"] == {WAIVER.key: {"waiver_clear": "2026-11-27", "faab": True}}


def test_short_yahoo_waiver_name_matches_the_bbm_waiver_player(make):
    short = Player(player_key("W. Guy", "CHI"), "W. Guy", "CHI", ("PG", "SG"))
    world = World(yahoo_waivers=[FreeAgent(short, True, waiver_clear=date(2026, 11, 27))])
    env = make(world).advisor.free_agents(B)
    waivers = [f for f in env.data["free_agents"] if f.on_waivers]
    assert [f.player.key for f in waivers] == [WAIVER.key]  # one player, BBM's key
    assert waivers[0].waiver_clear == date(2026, 11, 27)
    assert not any("no Yahoo waiver date" in n for n in env.notices)


def test_waiver_player_reconciled_to_one_row_is_not_merged_into_another(make):
    short = Player(player_key("W. Guy", "CHI"), "W. Guy", "CHI", ("PG", "SG"))
    # a BBM free agent on another team whose name alone equals the Yahoo waiver's
    namesake = P("W. Guy", "ATL", ("PG",), 0.0, 8)
    world = World(
        yahoo_waivers=[FreeAgent(short, True, waiver_clear=date(2026, 11, 27))],
        bbm_extra_fas=[namesake],
    )
    env = make(world).advisor.free_agents(B)
    fas = env.data["free_agents"]
    waivers = [f for f in fas if f.on_waivers]
    assert [f.player.key for f in waivers] == [WAIVER.key]
    assert next(f for f in fas if f.player.key == namesake.key).on_waivers is False
    assert len(fas) == len({f.player.key for f in fas})


def test_bbm_waiver_player_missing_from_a_complete_yahoo_list_is_a_free_agent(make):
    # BBM's Own column lags: Yahoo's full waivers list is the authority.
    world = World(yahoo_waivers=[])
    env = make(world).advisor.free_agents(B)
    player = next(f for f in env.data["free_agents"] if f.player.key == WAIVER.key)
    assert not player.on_waivers and player.waiver_clear is None
    assert not any("no Yahoo waiver date" in n for n in env.notices)


def test_waiver_without_yahoo_date_keeps_none_when_the_yahoo_list_is_cut_off(make):
    others = [
        FreeAgent(
            Player(player_key(f"Other {i}", "SAC"), f"Other {i}", "SAC", ("C",)),
            on_waivers=True,
            waiver_clear=date(2026, 11, 28),
        )
        for i in range(YAHOO_WAIVERS_LIMIT)
    ]
    world = World(yahoo_waivers=others, errors=no_taken(B))
    env = make(world).advisor.free_agents(B)
    waiver = next(f for f in env.data["free_agents"] if f.player.key == WAIVER.key)
    assert waiver.on_waivers and waiver.waiver_clear is None
    assert any("Waiver Guy" in n for n in env.notices)


# -- streamers, history, brief ---------------------------------------------------------


def test_rank_streamers_never_suggests_never_drop(make, monkeypatch):
    # Spare Guard's swaps gain ~0.04 expected categories: below the negligible cut.
    monkeypatch.setattr("h2h_advisor.analysis.streamers.MIN_GAIN", 1e-9)
    config = Config(never_drop=[WING.name], projections="bbm")  # Bench Wing is the lowest ROS value on my roster
    env = make(config=config).advisor.rank_streamers(A, "rest_of_week")
    options = env.data["options"]
    assert options, env.data["reason"]
    assert all(o.drop.key != WING.key for o in options)
    assert all(o.follow_up is None or o.follow_up.drop.key != WING.key for o in options)


def test_brief_names_a_drop_pool_the_protections_exhausted(make):
    # Every cheap player protected: the pool falls back to a starter worth more than any free agent.
    config = Config(never_drop=[WING.name, SPARE.name, MID.name], projections="bbm")
    league = make(config=config).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    exhausted = [f for f in league["facts"] if f.startswith("Only ")]
    assert exhausted == [
        (
            f"Only {BIG.name} can be dropped, worth more than a free agent at his position. Held back: "
            f"{STAR.name} (worth more); {MID.name} (never-drop); {WING.name} (never-drop); {SPARE.name} "
            "(never-drop). A drop_first note on a player the user calls droppable opens the streams"
        )
    ]


def test_an_exhausted_pool_says_why_each_player_is_held_back(make):
    # a keep note, a never-drop and a player kept for his minutes: each named with its reason
    espn = FakeEspn(mpg=lambda athlete: 28.0 if athlete == f"id-{SPARE.name}" else 5.0)
    rig = make(config=Config(never_drop=[WING.name], projections="bbm"), espn=espn)
    rig.advisor.add_note("keep", MID.name, A)
    (fact,) = _exhausted_facts(rig)
    held = f"Held back: {STAR.name} (worth more); {MID.name} (keep note); {WING.name} (never-drop); {SPARE.name} (minutes)."
    assert held in fact


def test_an_exhausted_pool_names_out_and_il_return_players(make):
    # Big Center returns from IL on the 28th and Bench Wing is dropped for him then; Spare Guard is out
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O", SPARE.name: "O"},
        day_games={(BIG.name, date(2026, 11, 25)): 0.0, (BIG.name, date(2026, 11, 26)): 0.0},
    )
    (fact,) = _exhausted_facts(make(world, config=Config(never_drop=[MID.name], projections="bbm")))
    assert f"{BIG.name} (back from IL)" in fact
    assert f"{WING.name} (makes room for {BIG.name} from IL)" in fact
    assert f"{SPARE.name} (out)" in fact


def test_an_exhausted_pool_says_a_parked_release_moves_to_il_not_dropped(make):
    # Big Center returns on the 28th. Spare Guard is Q, IL-eligible in this league, and plays until
    # then: he takes Big Center's IL slot on the 28th (a park, no drop) and stays on the roster
    # before it, so he is held back. His reason must not read "makes room for", glossed as dropped.
    world = _mid_week_return()
    world.yahoo_status[SPARE.name] = "Q"
    world.settings[A] = settings(A, "Hoops League", il_statuses=("Q", "O", "INJ"))
    rig = make(world, config=Config(never_drop=[MID.name, WING.name], projections="bbm"))
    with rig.advisor._calling() as call:
        (move,) = rig.advisor._week(call, A, "rest_of_week", False).il_moves
    assert (move.released.name, move.parked, move.on) == (SPARE.name, True, date(2026, 11, 28))
    (fact,) = _exhausted_facts(rig)
    assert f"{SPARE.name} (moves to IL for {BIG.name})" in fact
    assert "makes room for" not in fact


def test_an_exhausted_pool_leaves_out_a_player_who_stays_in_il(make):
    # Big Center (O) has no game left: he stays in his IL slot, no stream's price
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O"},
        day_games={(BIG.name, d): 0.0 for d in _OUT_ALL_WEEK},
    )
    rig = make(world, config=Config(never_drop=[MID.name, WING.name, SPARE.name], projections="bbm"))
    (fact,) = _exhausted_facts(rig)
    assert fact.startswith(f"Only {STAR.name} can be dropped,")
    assert BIG.name not in fact


def _exhausted_facts(rig) -> list[str]:
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    return [f for f in league["facts"] if f.startswith("Only ")]


def test_brief_names_no_exhausted_pool_with_a_throwaway(make):
    assert _exhausted_facts(make()) == []


def test_a_drop_first_pick_above_replacement_is_no_exhausted_pool(make):
    # the user named Big Center (worth more than any free agent) as the drop: their decision
    rig = make(config=Config(never_drop=[WING.name, SPARE.name, MID.name], projections="bbm"))
    rig.advisor.add_note("drop_first", BIG.name, A)
    assert _exhausted_facts(rig) == []


def test_an_il_park_is_no_exhausted_pool(make):
    # Big Center (Q, IL-eligible here, one IL slot open) is a park, not a drop
    world = World(yahoo_status={BIG.name: "Q"})
    world.settings[A] = settings(A, "Hoops League", il_statuses=("Q", "O", "INJ"))
    rig = make(world, config=Config(never_drop=[WING.name, SPARE.name, MID.name], projections="bbm"))
    with rig.advisor._calling() as call:
        assert [e.player.name for e in rig.advisor._week(call, A, "rest_of_week", False).parks] == [BIG.name]
    assert _exhausted_facts(rig) == []


def _parked_big_with_stream_slots(make):
    # stream_slots=2: the pool is Big Center (Q, a park here) and Star Guard, both above their lines
    world = World(yahoo_status={BIG.name: "Q"})
    world.settings[A] = settings(A, "Hoops League", il_statuses=("Q", "O", "INJ"))
    config = Config(
        never_drop=[WING.name, SPARE.name, MID.name], leagues={A: LeagueConfig(stream_slots=2)}, projections="bbm"
    )
    return make(world, config=config)


def test_an_exhausted_pool_names_only_its_drops_not_its_parks(make):
    (fact,) = _exhausted_facts(_parked_big_with_stream_slots(make))
    assert fact.startswith(f"Only {STAR.name} can be dropped,")
    assert f"{BIG.name} (IL park)" in fact


def test_a_parked_drop_first_pick_is_no_exhausted_pool(make):
    rig = _parked_big_with_stream_slots(make)
    rig.advisor.add_note("drop_first", BIG.name, A)
    assert _exhausted_facts(rig) == []


def test_rank_streamers_without_never_drop_may_drop_lowest(make):
    env = make().advisor.rank_streamers(A, "rest_of_week")
    assert any(o.drop.key == WING.key for o in env.data["options"])


def test_rank_streamers_reports_waiver_claims(make):
    env = make().advisor.rank_streamers(B, "rest_of_week")
    options = env.data["options"]
    adds = {o.add.key for o in options} | {o.follow_up.add.key for o in options if o.follow_up}
    claims = env.data["claims"]
    assert set(claims) == adds & {WAIVER.key}
    for claim in claims.values():
        assert claim == {"waiver_clear": "2026-11-27", "faab": True}


def test_daily_brief_says_when_a_claim_only_the_plan_picks_clears(make):
    brief = next(iter(make().advisor.daily_brief([B]).data["leagues"].values()))
    assert any(m.add.key == WAIVER.key and m.claim for m in brief["potential"].moves)
    assert WAIVER.key not in {o.add.key for o in brief["streamers"]}
    assert brief["claims"] == {WAIVER.key: {"waiver_clear": "2026-11-27", "faab": True}}


def test_history_cached_permanently_fetches_only_new_weeks(make):
    world = World()
    world.matchups[A] = matchup(A, week=5)
    rig = make(world)
    for week in (1, 2, 3):
        rig.cache.put(
            f"history:{A}:{week}",
            matchup(A, week=week, moves_used=0),
            now=NOW - timedelta(days=60),
        )
    env = rig.advisor.history(A)
    assert rig.world.history_calls == [(A, [4])]
    assert [h["week"] for h in env.data] == [1, 2, 3, 4]
    assert all(set(h["results"]) == set(NINE_CAT) for h in env.data)
    rig.clock.advance(days=30)
    rig.advisor.history(A)
    assert rig.world.history_calls == [(A, [4])]


def test_build_uses_pinned_config(make):
    config = Config(leagues={A: LeagueConfig(build={"punt": ["TO"], "strong": ["PTS"]})}, projections="bbm")
    build = make(config=config).advisor.build(A).data
    assert build.source == "pinned" and build.punt == frozenset({Category.TO})


def test_daily_brief_one_session_all_leagues(make):
    world = World(errors={("matchup", B): ParseError("matchup", "no stat table")})
    rig = make(world)
    env = rig.advisor.daily_brief()
    assert rig.factory.calls == 1
    a, b = env.data["leagues"][A], env.data["leagues"][B]
    assert a["analysis"] is not None and len(a["streamers"]) <= 3
    assert isinstance(a["facts"], list) and a["facts"]
    assert b["analysis"] is None
    assert any("matchup" in n and "no stat table" in n for n in env.notices)
    # one day-page load per date, shared by both leagues
    for d in sorted(SCHEDULE):
        assert rig.world.count(f"b/day/{d.isoformat()}") <= 1
    assert rig.world.count("b/ros") == 1


def test_daily_brief_reports_progress_after_each_league(make):
    seen = []
    env = make().advisor.daily_brief("all", progress=lambda done, total, league: seen.append((done, total, league)))
    assert set(env.data["leagues"]) == {A, B}
    assert seen == [(1, 2, A), (2, 2, B)]


def test_daily_brief_does_not_turn_the_real_home_refusal_into_a_notice(make, monkeypatch, tmp_path):
    """A league's exception becomes a notice; the refusal of the real home (#125) must fail the test instead."""
    rig = make()
    monkeypatch.delenv("H2H_ADVISOR_HOME")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))  # were the guard ever broken, nothing reaches the real home
    with pytest.raises(paths.RealHomeInTests):
        rig.advisor.daily_brief()


def test_daily_brief_shares_day_pages_when_a_league_fails_after_them(make):
    world = World(errors={("league_view", "1002"): RuntimeError("boom"), **no_taken(B)})
    rig = make(world)
    env = rig.advisor.daily_brief()
    assert rig.factory.calls == 1
    assert env.data["leagues"][A]["analysis"] is not None
    assert env.data["leagues"][B] is None
    assert f"{B}: boom" in env.notices
    # both leagues analysed the whole week; each date's page loaded once
    assert [rig.world.count(f"b/day/{d.isoformat()}") for d in sorted(SCHEDULE)] == [1] * 5
    assert rig.world.count("b/league/1002") == 1


def test_daily_brief_today_horizon_still_analyses_the_week_from_day_pages(make):
    world = World(day_games={(BIG.name, date(2026, 11, 28)): 0.0})
    rig = make(world)
    brief = rig.advisor.daily_brief([A], horizon="today").data["leagues"][A]
    assert rig.world.count("b/day/2026-11-28") == 1
    week = make(World(day_games=dict(world.day_games))).advisor.analyze_week(A).data
    assert brief["analysis"]["analysis"].my_proj == week["analysis"].my_proj


def test_daily_brief_facts_are_deterministic(make):
    first = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    second = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert first == second
    assert any(f.startswith("Light days left") for f in first)
    assert any(f.startswith("Usable games left") for f in first)
    week = make().advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert 1 <= len(week["streamers"]) <= 3


def test_projections_and_schedule(make):
    rig = make()
    day = rig.advisor.projections("day").data
    assert day.game_date == date(2026, 11, 25)
    assert rig.advisor.projections("ros").data.rows
    with pytest.raises(ValueError):
        rig.advisor.projections("week")
    sched = rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 26)).data
    assert sched == {
        date(2026, 11, 25): sorted(SCHEDULE[date(2026, 11, 25)]),
        date(2026, 11, 26): sorted(SCHEDULE[date(2026, 11, 26)]),
    }


def test_todays_games_table_missing_started_games_is_completed_from_player_rows(make):
    today = date(2026, 11, 25)
    world = World(omitted_games={today: ("LAL", "BOS")})
    env = make(world).advisor.schedule(today, today)
    assert env.data == {today: sorted(SCHEDULE[today])}  # nothing lost
    notice = next(n for n in env.notices if "may omit games already started" in n)
    assert "LAL" in notice and "BOS" in notice


def test_future_games_table_missing_games_of_playing_teams_is_unreadable(make):
    tomorrow = date(2026, 11, 26)
    world = World(omitted_games={tomorrow: ("LAL",)})
    env = make(world).advisor.schedule(date(2026, 11, 25), tomorrow)
    assert list(env.data) == [date(2026, 11, 25)]  # strict: no schedule invented
    assert any("games table lacks games for" in n and "LAL" in n for n in env.notices)


def test_zero_game_day_is_not_light_but_has_its_own_fact(make, monkeypatch):
    schedule = {**SCHEDULE, date(2026, 11, 26): frozenset()}
    monkeypatch.setattr(f"{__name__}.SCHEDULE", schedule)
    facts = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    light = next(f for f in facts if f.startswith("Light days left"))
    assert "2026-11-26" not in light and "(0 games)" not in light
    assert "No NBA games: 2026-11-26" in facts


def test_no_game_days_are_comma_separated_and_absent_days_unreported(make, monkeypatch):
    schedule = {**SCHEDULE, date(2026, 11, 26): frozenset(),
                date(2026, 11, 28): frozenset()}  # fmt: skip
    monkeypatch.setattr(f"{__name__}.SCHEDULE", schedule)
    world = World(errors={("day", "2026-11-29"): ParseError("bbm", "no table")})
    facts = make(world).advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert "No NBA games: 2026-11-26, 2026-11-28" in facts
    assert not any("2026-11-29" in f for f in facts if f.startswith(("No NBA", "Light")))


def test_one_game_light_day_says_game_not_games(make, monkeypatch):
    schedule = {**SCHEDULE, date(2026, 11, 26): frozenset({"LAL", "MIA"})}
    monkeypatch.setattr(f"{__name__}.SCHEDULE", schedule)
    facts = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert any("2026-11-26 (1 game)" in f for f in facts if f.startswith("Light"))
    assert not any("(1 games)" in f for f in facts)


def test_no_game_fact_absent_when_every_day_has_games(make):
    facts = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert not any(f.startswith("No NBA games") for f in facts)


def test_day_without_a_page_is_not_reported_as_a_light_day(make):
    healthy = make().advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert any("2026-11-26 (2 games)" in f for f in healthy if f.startswith("Light"))
    world = World(errors={("day", "2026-11-26"): ParseError("bbm", "no table")})
    env = make(world).advisor.daily_brief([A])
    facts = env.data["leagues"][A]["facts"]
    assert not any("2026-11-26" in f for f in facts if f.startswith("Light"))
    assert any("2026-11-26" in n and "unavailable" in n for n in env.notices)


def test_day_page_cached_before_games_were_parsed_is_not_reused(make):
    rig = make()
    day = date(2026, 11, 25)
    old = {
        "rows": [],
        "game_date": day.isoformat(),
        "filter_value": "All",
        "league_value": None,
        "league_options": {},
    }  # no "games": the old layout
    rig.cache.put("bbm:day:2026-11-25", old, now=rig.clock())
    env = rig.advisor.schedule(day, day)
    assert env.data == {day: sorted(SCHEDULE[day])}
    assert rig.world.count("b/day/2026-11-25") == 1


def test_schedule_range_is_capped_at_fourteen_days(make):
    rig = make()
    start = date(2026, 11, 25)
    with pytest.raises(ValueError, match="14"):
        rig.advisor.schedule(start, start + timedelta(days=14))  # 15 days
    assert rig.world.loads == []
    env = rig.advisor.schedule(start, start + timedelta(days=13))  # 14 days
    assert len(env.data) == 14


def test_schedule_end_before_start_is_a_value_error(make):
    with pytest.raises(ValueError, match="before"):
        make().advisor.schedule(date(2026, 11, 26), date(2026, 11, 25))


def test_schedule_skips_days_without_a_page_and_says_so(make):
    world = World(errors={("day", "2026-11-26"): ParseError("bbm", "no table")})
    env = make(world).advisor.schedule(date(2026, 11, 25), date(2026, 11, 26))
    assert list(env.data) == [date(2026, 11, 25)]
    assert any("2026-11-26" in n for n in env.notices)


def test_schedule_with_no_page_at_all_is_none(make):
    world = World(errors={("day", "2026-11-25"): ParseError("bbm", "no table")})
    assert make(world).advisor.schedule(date(2026, 11, 25), date(2026, 11, 25)).data is None


# -- fix round 1 -----------------------------------------------------------------------


def test_free_agent_projected_idle_every_day_is_not_recommended(make):
    world = World(day_games={(HOT.name, d): 0.0 for d in SCHEDULE})
    env = make(world).advisor.rank_streamers(A, "rest_of_week")
    adds = {o.add.key for o in env.data["options"] or []}
    assert HOT.key not in adds


def test_free_agent_out_per_bbm_status_is_not_recommended(make):
    world = World(bbm_status={HOT.name: "OUT"})
    rig = make(world)
    fas = rig.advisor.free_agents(A).data["free_agents"]
    assert next(f for f in fas if f.player.key == HOT.key).player.status == "O"
    assert HOT.key not in {o.add.key for o in rig.advisor.rank_streamers(A).data["options"]}
    assert HOT.key not in {u.add.key for u in rig.advisor.long_term_upgrades(A).data}


def test_long_term_upgrades_skip_players_with_no_ros_games(make):
    upgrades = make().advisor.long_term_upgrades(A).data
    hot = next(u for u in upgrades if u.add.key == HOT.key)
    assert hot.ros_games == 40
    world = World(ros_games={HOT.name: 0})
    assert HOT.key not in {u.add.key for u in make(world).advisor.long_term_upgrades(A).data}


def test_yahoo_waivers_override_bbm_free_agent_status(make):
    world = World()
    world.yahoo_waivers.append(FreeAgent(HOT.player(), on_waivers=True, waiver_clear=date(2026, 11, 28)))
    rig = make(world)
    fas = {f.player.key: f for f in rig.advisor.free_agents(A).data["free_agents"]}
    assert fas[HOT.key].on_waivers and fas[HOT.key].waiver_clear == date(2026, 11, 28)
    assert rig.world.count(f"y/players/{A}?status=W") == 1


def test_yahoo_waivers_load_even_when_bbm_shows_none(make):
    rig = make()
    rig.advisor.free_agents(A)
    assert rig.world.count(f"y/players/{A}?status=W") == 1


def test_auto_match_success_adds_notice(make):
    env = make(World(errors=no_taken(B))).advisor.free_agents("Big Men")
    assert "matched Big Men League ↔ BBM _2. Big Men Le… (Yahoo!)" in env.notices


@pytest.mark.parametrize(
    ("names", "options", "expected"),
    [
        ({"1": "Hoops Legends"}, {"9": "_1. Hoops (Yahoo!)"}, {}),  # not truncated
        ({"1": "Dynasty A", "2": "Dynasty B"}, {"9": "_1. Dynasty… (Yahoo!)"}, {}),
        ({"1": "Dynasty A", "2": "Dynasty B"}, {"8": "_1. Dynasty A", "9": "_2. Dynasty B"},
         {"1": "8", "2": "9"}),
        ({"1": "St. Louis"}, {"9": "_1. St. Louis (Yahoo!)"}, {"1": "9"}),
        ({"1": "Big  Men League"}, {"9": "_2. big men le... (Yahoo!)"}, {"1": "9"}),
        # BBM may spell a name differently ("I Liga" for Yahoo's "1 Liga"): no guess.
        ({"1": "1 Liga Hoops"}, {"9": "_2. I Liga Hoops (Yahoo!)"}, {}),
    ],
)  # fmt: skip
def test_match_bbm_leagues_is_exact_or_truncated_and_one_to_one(names, options, expected):
    assert match_bbm_leagues(names, options) == expected


def test_match_bbm_leagues_on_the_real_fixture_names():
    bbm = parse_page((BBM_FIXTURES / "ros.html").read_text("utf-8"), "ros")
    yahoo = {r.league_id: r.name for r in parse_league_list((FIXTURES / "home.html").read_text("utf-8"))}
    assert match_bbm_leagues(yahoo, bbm.league_options) == {
        "52201": "703", "55501": "30101", "58801": "21106", "220201": "21103",
        "250501": "21108",
    }  # fmt: skip


def test_week_and_matchup_mismatch_refetches_week_info_once(make):
    world = World()
    world.matchups[A] = matchup(A, week=7)
    world.week_seq = [6]  # first week answer is stale, the forced one agrees
    rig = make(world)
    env = rig.advisor.analyze_week(A)
    assert env.data is not None
    assert not any("disagree" in n for n in env.notices)


def test_week_and_matchup_still_mismatched_gives_no_analysis(make):
    world = World()
    world.matchups[A] = matchup(A, week=7)
    world.week_seq = [6, 6]
    env = make(world).advisor.analyze_week(A)
    assert env.data is None
    assert any("disagree" in n for n in env.notices)


def test_history_failed_week_is_negatively_cached_for_a_day(make):
    world = World(errors={("history", A): ParseError("matchup", "no stat table")})
    world.matchups[A] = matchup(A, week=3)
    rig = make(world)
    rig.cache.put(f"history:{A}:1", matchup(A, week=1, moves_used=0), now=NOW)
    env = rig.advisor.history(A)
    assert [h["week"] for h in env.data] == [1]
    assert ages(env)[f"yahoo:history:{A}"].stale is True
    assert any("week 2 history unavailable" in n for n in env.notices)
    assert rig.world.history_calls == [(A, [2])]
    rig.clock.advance(hours=1)
    rig.advisor.history(A)
    assert rig.world.history_calls == [(A, [2])]  # not retried within 24 h
    rig.clock.advance(hours=24)
    del world.errors[("history", A)]
    env = rig.advisor.history(A)
    assert rig.world.history_calls == [(A, [2]), (A, [2])]
    assert [h["week"] for h in env.data] == [1, 2]
    assert ages(env)[f"yahoo:history:{A}"].stale is False


def test_today_horizon_keeps_schedule_days_for_a_player_resting_today(make):
    world = World(day_games={(BIG.name, date(2026, 11, 25)): 0.0})
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "today", False)
    # every day's page is loaded for the schedule, but only today's rows are used
    assert rig.world.count("b/day/2026-11-26") == 1
    # not today (g = 0); later days are left to the schedule
    assert week.ctx.active_days[BIG.key] == {date(2026, 11, d) for d in (26, 27, 28, 29)}
    full = make(world)
    with full.advisor._calling() as call:
        whole = full.advisor._week(call, A, "rest_of_week", False)
    assert whole.ctx.active_days[BIG.key] == {date(2026, 11, 26), date(2026, 11, 28)}


def test_yahoo_out_player_plays_the_days_bbm_projects_him_back(make):
    # Yahoo's O covers his next game; BBM's day pages have him back on the 26th and 28th
    world = World(yahoo_status={BIG.name: "O"}, day_games={(BIG.name, date(2026, 11, 25)): 0.0})
    out = make(world).advisor.analyze_week(A).data["analysis"]
    healthy = make().advisor.analyze_week(A).data["analysis"]
    assert healthy.my_proj.pts - out.my_proj.pts == pytest.approx(BIG.pts)


def test_yahoo_out_player_counts_only_loaded_days_bbm_lists_him_playing(make):
    # horizon "today": only today's rows are loaded. Not playing today, nothing says he
    # is back on the later days the schedule alone would give a healthy player.
    world = World(yahoo_status={BIG.name: "O"}, day_games={(BIG.name, date(2026, 11, 25)): 0.0})
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "today", False)
    assert week.ctx.active_days[BIG.key] == set()
    rig = make(World(yahoo_status={BIG.name: "O"}))
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "today", False)
    assert week.ctx.active_days[BIG.key] == {date(2026, 11, 25)}


def test_yahoo_out_player_never_counts_the_locked_day_before_the_effective_start(make):
    # tomorrow lineups: today (25th) is locked and never loaded, and Yahoo's O is that game
    world = World(yahoo_status={BIG.name: "O"})
    world.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert week.ctx.active_days[BIG.key] == {date(2026, 11, 26), date(2026, 11, 28)}


def _il_facts(rig):
    facts = rig.advisor.daily_brief([A]).data["leagues"][A]["facts"]
    return [f for f in facts if "IL" in f]


def _spare_out() -> World:
    """Big Center in IL; Spare Guard out today, and BBM has him out all week."""
    days = (date(2026, 11, 25), date(2026, 11, 27), date(2026, 11, 29))
    return World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={SPARE.name: "O"},
        day_games={(SPARE.name, d): 0.0 for d in days},
    )


def test_il_return_parks_a_teammate_out_today_instead_of_a_drop(make):
    # Big Center comes back from IL; Spare Guard is out: he takes the IL slot
    rig = make(_spare_out())
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [(m.activated.name, m.released.name, m.parked) for m in week.il_moves] == [(BIG.name, SPARE.name, True)]
    assert WING.key in {e.player.key for e in week.ctx.my_roster}  # nobody dropped
    assert week.parks == [] and week.il_open == ()  # the freed slot holds Spare Guard
    (fact,) = _il_facts(make(_spare_out()))
    assert f"Assumes {BIG.name} (healthy) is moved out of IL and {SPARE.name} (O) moved to IL" in fact
    assert "no drop" in fact


def test_il_return_drops_when_a_park_costs_more_or_nobody_is_il_eligible(make):
    # nobody IL-eligible: a drop
    rig = make(World(my_slots=["G", "F", "IL", "Util", "BN"]))
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [(m.released.name, m.parked) for m in week.il_moves] == [(WING.name, False)]
    (fact,) = _il_facts(make(World(my_slots=["G", "F", "IL", "Util", "BN"])))
    assert "dropped (weakest ROS)" in fact
    # Spare Guard is O, but BBM has him playing: parking him costs games, the bench drop none
    rig = make(World(my_slots=["G", "F", "IL", "Util", "BN"], yahoo_status={SPARE.name: "O"}))
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [(m.released.name, m.parked) for m in week.il_moves] == [(WING.name, False)]


def test_a_player_back_from_il_is_never_offered_a_park(make):
    # Big Center (O) returns on BBM's days and Bench Wing is dropped: the freed IL slot is
    # open for Spare Guard (O), never for Big Center himself
    world = World(my_slots=["G", "F", "IL", "Util", "BN"], yahoo_status={BIG.name: "O", SPARE.name: "O"})
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [(m.activated.name, m.parked) for m in week.il_moves] == [(BIG.name, False)]
    assert [e.player.name for e in week.parks] == [SPARE.name] and len(week.il_open) == 1
    facts = _il_facts(make(World(my_slots=world.my_slots, yahoo_status=world.yahoo_status)))
    assert f"Open IL slot: {SPARE.name} (O) IL-eligible today - move him there" in facts[-1]


def test_two_players_il_eligible_read_one_of_them(make):
    world = World(yahoo_status={SPARE.name: "O", WING.name: "O"})
    facts = _il_facts(make(world))
    assert f"Open IL slot: {WING.name} (O), {SPARE.name} (O) IL-eligible today - move one of them there" in facts[-1]


def test_an_open_il_slot_offers_a_park_to_the_plan_and_the_brief(make):
    # nobody in IL (one IL slot): Spare Guard, out today, can be moved there for an add. The
    # opponent is passive: an active one would add Hot Pickup, the add the park makes room for.
    def spare_out() -> World:
        return passive(World(yahoo_status={SPARE.name: "O"}))

    rig = make(spare_out())
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [e.player.name for e in week.parks] == [SPARE.name] and len(week.il_open) == 1
    (fact,) = _il_facts(make(spare_out()))
    assert fact.startswith(f"Open IL slot: {SPARE.name} (O) IL-eligible today")
    plan = make(spare_out()).advisor.plan_adds(A).data["plan"]
    assert [m.drop.name for m in plan.moves if m.park] == [SPARE.name]
    # the brief's plan and its streamers carry the park too
    brief = make(spare_out()).advisor.daily_brief([A]).data["leagues"][A]
    assert [m.drop.name for m in brief["potential"].moves if m.park] == [SPARE.name]
    ranked = make(spare_out()).advisor.rank_streamers(A, "rest_of_week")
    assert any(o.park and o.drop.name == SPARE.name for o in ranked.data["options"])
    # a league that does not take O in IL: no park
    world = World(yahoo_status={SPARE.name: "O"})
    world.settings[A] = settings(A, "Hoops League", il_statuses=("INJ",))
    rig = make(world)
    with rig.advisor._calling() as call:
        assert rig.advisor._week(call, A, "rest_of_week", False).parks == []


_OUT_ALL_WEEK = (date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 28))  # Big Center's games


def test_a_full_il_offers_no_park(make):
    # Big Center stays in IL all week (BBM has him out): the one slot is taken
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O", SPARE.name: "O"},
        day_games={(BIG.name, d): 0.0 for d in _OUT_ALL_WEEK},
    )
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert week.il_moves == [] and week.il_open == () and week.parks == []


def test_a_slot_freed_by_a_mid_week_return_opens_on_his_return_day(make):
    # Big Center (O) holds the IL slot until BBM has him back on the 28th; Bench Wing is
    # dropped for him then, so the slot is free from the 28th, not today
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O", SPARE.name: "O"},
        day_games={(BIG.name, date(2026, 11, 25)): 0.0, (BIG.name, date(2026, 11, 26)): 0.0},
    )
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
        pool = rig.advisor._pool(A, week, rig.advisor._free_agents(call, A, week.settings, False))
    assert [(m.activated.name, m.parked, m.on) for m in week.il_moves] == [(BIG.name, False, date(2026, 11, 28))]
    assert week.il_open == (date(2026, 11, 28),)
    # the player the return drops plays until then, but is no stream's price: he is gone
    released = week.il_moves[0].released.key
    assert released in {e.player.key for e in week.ctx.my_roster}
    assert released not in {e.player.key for e in pool}
    facts = _il_facts(make(World(my_slots=world.my_slots, yahoo_status=world.yahoo_status, day_games=world.day_games)))
    assert facts[-1].startswith(f"Open IL slot from 2026-11-28: {SPARE.name} (O)")
    # where a move counts from tomorrow, the park is made the day before the slot frees
    tomorrow = World(my_slots=world.my_slots, yahoo_status=world.yahoo_status, day_games=world.day_games)
    tomorrow.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    facts = _il_facts(make(tomorrow))
    assert facts[-1].startswith(f"Open IL slot from 2026-11-28 (make the move on Fri): {SPARE.name} (O)")
    plan = make(
        World(my_slots=world.my_slots, yahoo_status=world.yahoo_status, day_games=world.day_games)
    ).advisor.plan_adds(A)
    assert all(m.on >= date(2026, 11, 28) for m in plan.data["plan"].moves if m.park)


def _mid_week_return(park: bool = False, lineup_effective: str = "today") -> World:
    """Big Center (O) is back from IL on the 28th only; with `park`, Spare Guard is out (O) all week."""
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O"} | ({SPARE.name: "O"} if park else {}),
        day_games={(BIG.name, date(2026, 11, 25)): 0.0, (BIG.name, date(2026, 11, 26)): 0.0}
        | ({(SPARE.name, date(2026, 11, d)): 0.0 for d in (25, 27, 29)} if park else {}),
    )
    world.settings[A] = settings(A, "Hoops League", lineup_effective=lineup_effective)
    return world


def _il_fact(make, world: World) -> str:
    (fact,) = [f for f in _il_facts(make(world)) if f.startswith("Assumes")]
    return fact


def test_a_mid_week_il_return_is_dated_and_its_drop_is_no_projected_rest(make):
    # Big Center is back on the 28th: the room is made then, so the drop plays until then.
    # The fact names that day (made today, the drop loses his games before it), and the
    # drop's games after it are the plan's, not a rest Basketball Monster projects.
    rig = make(_mid_week_return())
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    (move,) = week.il_moves
    assert (move.activated.name, move.parked, move.on) == (BIG.name, False, date(2026, 11, 28))
    facts = make(_mid_week_return()).advisor.daily_brief([A]).data["leagues"][A]["facts"]
    (il_fact,) = [f for f in facts if f.startswith("Assumes")]
    assert il_fact.startswith(
        f"Assumes {BIG.name} (O) is moved out of IL on Sat 2026-11-28, his first game back, and "
        f"{WING.name} dropped then (weakest ROS; he plays until then): "
    )
    assert not [f for f in facts if f.startswith("Projected to sit") and move.released.name in f]


def test_a_mid_week_il_return_parks_then(make):
    # Spare Guard (O, out all week) takes the IL slot on the return day: no drop
    assert _il_fact(make, _mid_week_return(park=True)).startswith(
        f"Assumes {BIG.name} (O) is moved out of IL on Sat 2026-11-28, his first game back, and "
        f"{SPARE.name} (O) moved to IL in his place then (IL-eligible today): no drop: "
    )


def test_a_mid_week_il_return_in_a_tomorrow_league_is_made_the_day_before(make):
    # moves count from the next day: made on Saturday, Big Center misses Saturday's game
    assert _il_fact(make, _mid_week_return(lineup_effective="tomorrow")).startswith(
        f"Assumes {BIG.name} (O) is moved out of IL for Sat 2026-11-28, his first game back "
        f"(make the move on Fri), and {WING.name} dropped then (weakest ROS; he plays until then): "
    )


def test_two_open_il_slots_and_a_parked_player_never_offered_again(make):
    # two IL slots: Big Center's return parks Spare Guard in his; the other stays open,
    # and Spare Guard is not offered for it
    world = _spare_out()
    world.settings[A] = settings(A, "Hoops League", roster_slots=SLOTS | {"IL": 2})
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [m.parked for m in week.il_moves] == [True]
    assert len(week.il_open) == 1 and week.parks == []
    # nobody in IL, two slots: the fact counts them
    world = World(yahoo_status={SPARE.name: "O"})
    world.settings[A] = settings(A, "Hoops League", roster_slots=SLOTS | {"IL": 2})
    assert _il_facts(make(world))[-1].startswith(f"Open 2 IL slots: {SPARE.name} (O)")


def test_a_parked_player_who_plays_before_the_return_is_never_offered_again(make):
    # two IL slots: Big Center (back 11-28) in one, the other empty. Spare Guard (O) plays
    # 11-25 only, so the return parks him, and he keeps his active slot until 11-28: the
    # open slot must not offer him again
    world = World(
        my_slots=["G", "F", "IL", "Util", "BN"],
        yahoo_status={BIG.name: "O", SPARE.name: "O"},
        day_games={
            (BIG.name, date(2026, 11, 25)): 0.0,
            (BIG.name, date(2026, 11, 26)): 0.0,
            (SPARE.name, date(2026, 11, 27)): 0.0,
            (SPARE.name, date(2026, 11, 29)): 0.0,
        },
    )
    world.settings[A] = settings(A, "Hoops League", roster_slots=SLOTS | {"IL": 2})
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert [(m.released.name, m.parked) for m in week.il_moves] == [(SPARE.name, True)]
    assert SPARE.key in {e.player.key for e in week.ctx.my_roster}
    assert len(week.il_open) == 1 and SPARE.name not in [e.player.name for e in week.parks]


def test_long_term_upgrades_keep_the_position_blind_pool(make, monkeypatch):
    # #49 judged streaming drops by position; upgrades kept their pool as it was
    seen = []
    real = service_module.drop_pool

    def spy(*args, **kwargs):
        seen.append(kwargs.get("positional", True))
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "drop_pool", spy)
    make().advisor.long_term_upgrades(A)
    assert seen == [False]
    seen.clear()
    make().advisor.rank_streamers(A, "rest_of_week")
    assert seen == [True]


def test_a_skipped_il_return_names_the_park_or_the_drop_it_would_take(make):
    rig = make(_spare_out())
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
        skipped = [
            IlMove(BIG.player(), replace(SPARE.player(), status="O"), parked=True),
            IlMove(BIG.player(), WING.player()),
        ]
        week = replace(week, il_moves=[], il_skipped=skipped)
        facts = rig.advisor._facts(call, A, week, analyze_week_ctx(week.ctx))
    kept = [f for f in facts if "could leave IL" in f]
    tail = "costs more this week than he adds: kept in IL, not counted"
    assert kept == [
        f"{BIG.name} (healthy) could leave IL, but moving {SPARE.name} (O) to IL {tail}",
        f"{BIG.name} (healthy) could leave IL, but dropping {WING.name} {tail}",
    ]


def test_unknown_il_statuses_are_a_notice(make):
    world = World()
    world.settings[A] = settings(A, "Hoops League", il_statuses=("O",), il_unknown=("Tired",))
    env = make(world).advisor.analyze_week(A)
    assert any("IL-eligible statuses not understood: Tired" in n for n in env.notices)


def test_player_idle_on_every_loaded_day_keeps_the_locked_days_before_effective_start(
    make,
):
    # Tomorrow lineup: today (25th) is locked, so its page gives the schedule but no
    # projections. DEN and BOS play today.
    world = World(
        day_games={
            (BIG.name, date(2026, 11, 26)): 0.0,
            (BIG.name, date(2026, 11, 28)): 0.0,
            (OPP[1].name, date(2026, 11, 27)): 0.0,
            (OPP[1].name, date(2026, 11, 28)): 0.0,
        }
    )
    world.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    rig = make(world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    today = {date(2026, 11, 25)}
    assert week.ctx.active_days[BIG.key] == today
    assert week.ctx.active_days[OPP[1].key] == today
    analysis = rig.advisor.analyze_week(A).data["analysis"]
    healthy = World()
    healthy.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    full = make(healthy).advisor.analyze_week(A).data["analysis"]
    # Big Center keeps today's game and loses only the 26th and 28th
    assert full.my_proj.pts - analysis.my_proj.pts == pytest.approx(2 * BIG.pts)


def test_stale_cached_matchup_from_last_week_is_corrected_in_one_call(make):
    rig = make()
    rig.advisor.analyze_week(A)  # caches week 6 matchup and week info
    rig.clock.advance(minutes=10)  # both still within the matchup TTL
    rig.world.matchups[A] = matchup(A, week=7)  # Sunday boundary passed on Yahoo
    rig.cache.put(f"week:{A}", (7, WEEK_START, WEEK_END), now=rig.clock())
    calls_before = rig.factory.calls
    env = rig.advisor.analyze_week(A)
    assert env.data is not None
    assert not any("disagree" in n for n in env.notices)
    assert rig.advisor.matchup(A).data.week == 7  # corrected in the cache too
    assert rig.factory.calls == calls_before + 1


# -- recent minutes (ESPN) -------------------------------------------------------


class FakeEspn:
    def __init__(self, mpg=None, fail=False, season=None):
        self.mpg, self.fail, self.calls = mpg, fail, 0
        self.season = season  # season minutes per game (None: unknown)

    def athlete_id(self, name, team):
        self.calls += 1
        if self.fail:
            raise EspnError("boom")
        return "id-" + name

    def recent_minutes(self, athlete_id):
        self.calls += 1
        if self.fail:
            raise EspnError("boom")
        mpg = self.mpg(athlete_id) if callable(self.mpg) else self.mpg
        return RecentMinutes(5, mpg, [mpg] * 5, date(2026, 11, 24), self.season)


def test_rotation_players_are_kept_off_the_drop_list(make):
    espn = FakeEspn(mpg=28.0)
    rig = make(espn=espn)
    brief = rig.advisor.daily_brief([A], horizon="rest_of_week")
    league = brief.data["leagues"][A]
    kept = next(f for f in league["facts"] if f.startswith("Kept off the drop list"))
    assert "28 mpg" in kept and "plays " in kept  # the reason: minutes and the days he plays
    assert league["streamers"] == [] and league["streamer_reason"] == "drop pool is empty"
    assert "espn:minutes" in ages(brief)


def test_minutes_in_line_with_the_projection_do_not_protect(make):
    world = World(proj_minutes={p.name: 27.0 for p in EVERYONE})  # BBM already expects 27
    league = make(world, espn=FakeEspn(mpg=28.0)).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert not any(f.startswith("Kept off the drop list") for f in league["facts"])


def test_minutes_above_the_projection_protect(make):
    world = World(proj_minutes={p.name: 21.0 for p in EVERYONE})  # 28 vs 21: a role BBM missed
    league = make(world, espn=FakeEspn(mpg=28.0)).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert any(f.startswith("Kept off the drop list") for f in league["facts"])


def test_low_minutes_do_not_protect_anyone(make):
    rig = make(espn=FakeEspn(mpg=12.0))
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert not any(f.startswith("Kept off the drop list") for f in league["facts"])
    assert league["streamer_reason"] != "drop pool is empty"


def test_espn_failure_is_a_notice_not_an_error(make):
    rig = make(espn=FakeEspn(fail=True))
    brief = rig.advisor.daily_brief([A], horizon="rest_of_week")
    assert any("ESPN game logs unavailable" in n for n in brief.notices)
    assert brief.data["leagues"][A]["analysis"] is not None


def test_recent_minutes_are_cached_per_player(make):
    espn = FakeEspn(mpg=28.0)
    rig = make(espn=espn)
    rig.advisor.daily_brief([A], horizon="rest_of_week")
    first = espn.calls
    assert first > 0
    rig.clock.advance(minutes=30)
    rig.advisor.daily_brief([A], horizon="rest_of_week")
    assert espn.calls == first  # within the 6 h TTL: no new requests


def test_without_an_espn_source_nothing_changes(make):
    league = make().advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert not any(f.startswith("Kept off the drop list") for f in league["facts"])


# -- notes: the user's short-lived guidance ------------------------------------------


def test_keep_note_protects_like_never_drop(make, monkeypatch):
    monkeypatch.setattr("h2h_advisor.analysis.streamers.MIN_GAIN", 1e-9)
    rig = make()
    env = rig.advisor.add_note("keep", WING.name, "Hoops", "more minutes with the starter out")
    assert env.data["note"].league == A  # a name part resolves to the league id
    options = rig.advisor.rank_streamers(A, "rest_of_week").data["options"]
    assert options
    assert all(o.drop.key != WING.key for o in options)
    # ...in that league only
    other = rig.advisor.rank_streamers(B, "rest_of_week").data["options"]
    assert any(o.drop.key == WING.key for o in other)


def test_drop_first_note_beats_the_rotation_check(make, monkeypatch):
    # Everyone plays 28 mpg: the pool is empty until the user names his drop.
    monkeypatch.setattr("h2h_advisor.analysis.streamers.MIN_GAIN", 1e-9)  # Spare's swaps are small
    rig = make(espn=FakeEspn(mpg=28.0))
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert league["streamer_reason"] == "drop pool is empty"
    rig.advisor.add_note("drop_first", SPARE.name, A, "useless")
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert league["streamer_reason"] != "drop pool is empty"
    assert {o.drop.key for o in league["streamers"]} == {SPARE.key}, league["streamer_reason"]
    noted = next(f for f in league["facts"] if f.startswith("Your notes"))
    assert "drop first Spare Guard" in noted and "useless" in noted


def test_drop_first_player_scores_nothing_for_the_rest_of_the_week(make):
    # "Useless, even with his Saturday game": the user will not start him, so his
    # remaining games neither count as is nor are lost when an add replaces him.
    rig = make()
    before = rig.advisor.analyze_week(A).data["analysis"]
    rig.advisor.add_note("drop_first", SPARE.name, A, "useless")
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert week.ctx.active_days[SPARE.key] == set()
    after = rig.advisor.analyze_week(A).data["analysis"]
    assert after.my_proj.pts < before.my_proj.pts
    # ...in that league only
    with rig.advisor._calling() as call:
        other = rig.advisor._week(call, B, "rest_of_week", False)
    assert other.ctx.active_days[SPARE.key]


def test_a_drop_first_player_is_no_projected_rest(make):
    # the note empties his days, but the source still has him playing: no rest to report
    rig = make()
    rig.advisor.add_note("drop_first", SPARE.name, A, "useless")
    facts = rig.advisor.daily_brief([A]).data["leagues"][A]["facts"]
    assert not [f for f in facts if f.startswith("Projected to sit") and SPARE.name in f]


def test_drop_first_wins_over_keep_and_never_drop(make, monkeypatch):
    monkeypatch.setattr("h2h_advisor.analysis.streamers.MIN_GAIN", 1e-9)
    rig = make(config=Config(never_drop=[SPARE.name], projections="bbm"), espn=FakeEspn(mpg=28.0))
    rig.advisor.add_note("drop_first", SPARE.name, A)
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert {o.drop.key for o in league["streamers"]} == {SPARE.key}, league["streamer_reason"]


def test_notes_expire_and_can_be_removed(make):
    rig = make()
    keep = rig.advisor.add_note("keep", WING.name, "all", until=date(2026, 11, 29)).data["note"]
    drop = rig.advisor.add_note("drop_first", SPARE.name, A).data["note"]
    assert {n.id for n in rig.advisor.list_notes().data["active"]} == {keep.id, drop.id}
    assert {n.id for n in rig.advisor.list_notes(B).data["active"]} == {keep.id}  # "all" applies
    rig.advisor.remove_note(drop.id)
    assert [n.id for n in rig.advisor.list_notes().data["active"]] == [keep.id]
    rig.clock.advance(days=5)  # past Sun 29 Nov
    assert rig.advisor.list_notes().data["active"] == []
    with pytest.raises(ValueError, match="no note"):
        rig.advisor.remove_note(drop.id)


def test_unreadable_notes_are_a_notice_not_a_failed_brief(make, tmp_path):
    from h2h_advisor import paths

    paths.notes_file().parent.mkdir(parents=True, exist_ok=True)
    paths.notes_file().write_text("{broken", encoding="utf-8")
    brief = make().advisor.daily_brief([A], horizon="rest_of_week")
    assert brief.data["leagues"][A]["analysis"] is not None
    assert any(n.startswith("notes ignored") for n in brief.notices)


# -- week builds: one matchup's punts -----------------------------------------------


def test_week_build_lasts_the_matchup_and_overrides_the_season_build(make):
    rig = make(
        config=Config(leagues={A: LeagueConfig(build={"strong": ["TO", "BLK"], "punt": ["PTS"]})}, projections="bbm")
    )
    assert rig.advisor.analyze_week(A).data["build"].source == "pinned"
    env = rig.advisor.set_week_build("Hoops", punt=["to"], strong=["AST", "PTS"], reason="odd opponent")
    wb = env.data["week_build"]
    assert wb.league == A and wb.until == WEEK_END  # the matchup's last day
    assert wb.punt == ("TO",) and wb.strong == ("AST", "PTS")  # names are normalised
    build = rig.advisor.analyze_week(A).data["build"]
    assert build.source == "week"
    assert build.punt == {Category.TO} and build.strong == {Category.AST, Category.PTS}
    # ...in that league only
    assert rig.advisor.analyze_week(B).data["build"].source != "week"
    rig.clock.advance(days=5)  # past Sun 29 Nov: the season build is back
    assert rig.advisor.analyze_week(A).data["build"].source == "pinned"


def test_week_build_is_listed_removed_and_named_in_the_brief(make):
    rig = make()
    wb = rig.advisor.set_week_build(A, punt=["TO"], strong=["AST"], until=date(2026, 11, 28)).data["week_build"]
    listed = rig.advisor.list_notes(A).data
    assert listed["week_builds"] == [wb] and listed["active"] == []
    assert rig.advisor.list_notes(B).data["week_builds"] == []
    noted = next(
        f for f in rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]["facts"]
        if f.startswith("Your notes")
    )  # fmt: skip
    assert f"#{wb.id} week build: punt TO; strong AST (until 2026-11-28)" in noted
    removed = rig.advisor.remove_note(wb.id).data
    assert removed["removed"] == wb and removed["week_builds"] == []


def test_week_build_ending_today_says_so(make):
    rig = make()
    rig.advisor.set_week_build(A, punt=["TO"], strong=[], until=date(2026, 11, 25))
    facts = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]["facts"]
    assert any("week build: punt TO (ends today)" in f for f in facts)


def test_week_build_refuses_a_category_the_league_does_not_score(make):
    rig = make()
    with pytest.raises(ValueError, match=r"FG%.*FG_PCT"):
        rig.advisor.set_week_build(A, punt=["FG%"], strong=[])
    # an eight-category league without TO: TO is a real category, but not this league's
    world = World()
    eight = tuple(c for c in NINE_CAT if c is not Category.TO)
    world.settings[B] = settings(B, "Big Men League", faab=True, categories=eight)
    with pytest.raises(ValueError, match="unknown categories TO"):
        make(world).advisor.set_week_build(B, punt=["TO"], strong=[])


def test_week_build_leaves_season_long_values_to_the_season_build(make):
    # drop ranking, long-term upgrades and trades outlast the matchup
    config = Config(leagues={A: LeagueConfig(build={"punt": ["PTS", "AST"]})}, projections="bbm")
    rig = make(config=config)
    with rig.advisor._calling() as call:
        before = rig.advisor._week(call, A, "rest_of_week", False).ctx.ros_values
    upgrades = rig.advisor.long_term_upgrades(A).data
    brief_upgrades = rig.advisor.daily_brief([A]).data["leagues"][A]["upgrades"]
    rig.advisor.set_week_build(A, punt=["TO"], strong=["PTS", "AST"])
    assert rig.advisor.daily_brief([A]).data["leagues"][A]["upgrades"] == brief_upgrades
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
        assert week.ctx.ros_values == before
        assert rig.advisor._build_for(call, A, week, season_only=True).source == "pinned"
    assert rig.advisor.long_term_upgrades(A).data == upgrades
    assert rig.advisor.analyze_week(A).data["build"].source == "week"


def test_unreadable_notes_leave_the_season_build_with_a_notice(make):
    from h2h_advisor import paths

    paths.notes_file().parent.mkdir(parents=True, exist_ok=True)
    paths.notes_file().write_text("{broken", encoding="utf-8")
    env = make().advisor.analyze_week(A)
    assert env.data["build"].source != "week"
    assert any(n.startswith("notes ignored") for n in env.notices)


def test_a_week_builds_target_ranks_every_plan_of_the_matchup_until_it_ends(make):
    rig = make()
    plain = rig.advisor.plan_adds(A).data["plan"]
    assert plain.objective != "target" and plain.target_cats is None
    until = date(2026, 11, 26)  # a day before the matchup ends, so the plan still has days after it
    wb = rig.advisor.set_week_build(A, punt=[], strong=[], reason="5-4", until=until, target_cats=5).data["week_build"]
    assert wb.target_cats == 5 and wb.punt == wb.strong == ()
    plan = rig.advisor.plan_adds(A).data["plan"]
    assert plan.objective == "target" and plan.target_cats == 5
    assert plan.base_target_prob is not None and plan.target_prob is not None
    brief = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert brief["potential"].objective == "target" and brief["potential"].target_cats == 5
    assert brief["potential"].target_prob == plan.target_prob
    noted = next(f for f in brief["facts"] if f.startswith("Your notes"))
    assert f"#{wb.id} week build: plans ranked by the chance of 5+ categories (until " in noted
    # an explicit target wins; another league is untouched
    assert rig.advisor.plan_adds(A, target_cats=6).data["plan"].target_cats == 6
    assert rig.advisor.plan_adds(B).data["plan"].target_cats is None
    # the cockpit's view is the brief's, so its plan follows the target too
    cockpit = next(lg for lg in rig.advisor.cockpit().data["leagues"] if lg["league_id"] == A)
    assert cockpit["brief"]["potential"].target_cats == 5
    rig.clock.advance(days=2)  # past its until: the league's own objective is back
    assert rig.advisor.plan_adds(A).data["plan"].target_cats is None


def test_plan_adds_after_the_matchup_has_ended_returns_an_empty_plan(make):
    # the default world has a waiver free agent; past the matchup's last day the plan is empty
    rig = make()
    rig.clock.advance(days=7)
    plan = rig.advisor.plan_adds(A).data["plan"]
    assert plan.moves == [] and plan.reason == "no days left in the matchup"


def test_a_week_build_target_must_be_one_of_the_leagues_category_counts(make):
    rig = make()
    for bad in (-1, 10):
        with pytest.raises(
            ValueError, match=r"target_cats must be from 1 to 9, the categories this league scores \(0 clears it\)"
        ):
            rig.advisor.set_week_build(A, punt=[], strong=[], target_cats=bad)
    assert rig.advisor.set_week_build(A, punt=[], strong=[], target_cats=9).data["week_build"].target_cats == 9
    assert rig.advisor.set_week_build(A, punt=[], strong=[], target_cats=1).data["week_build"].target_cats == 1


def test_restoring_a_week_build_keeps_its_target_until_it_is_cleared(make):
    rig = make()
    rig.advisor.set_week_build(A, punt=[], strong=[], reason="5-4", target_cats=5)
    # a later punt, given without a target, keeps the one stored
    kept = rig.advisor.set_week_build(A, punt=["TO"], strong=["AST"], reason="punt TO").data["week_build"]
    assert kept.punt == ("TO",) and kept.strong == ("AST",) and kept.target_cats == 5
    assert rig.advisor.plan_adds(A).data["plan"].target_cats == 5
    # another league's target is not borrowed
    assert rig.advisor.set_week_build(B, punt=["TO"], strong=[]).data["week_build"].target_cats is None
    # a new target replaces it
    assert rig.advisor.set_week_build(A, punt=["TO"], strong=[], target_cats=6).data["week_build"].target_cats == 6
    # 0 clears it and keeps the punt
    cleared = rig.advisor.set_week_build(A, punt=["TO"], strong=[], target_cats=0).data["week_build"]
    assert cleared.target_cats is None and cleared.punt == ("TO",)
    assert rig.advisor.plan_adds(A).data["plan"].target_cats is None
    # clearing the only thing a build holds leaves nothing to store
    with pytest.raises(ValueError, match="a week build needs"):
        rig.advisor.set_week_build(A, punt=[], strong=[], target_cats=0)
    # a target that has run out is not carried into a new build
    rig.advisor.set_week_build(A, punt=[], strong=[], until=date(2026, 11, 26), target_cats=5)
    rig.clock.advance(days=2)
    assert rig.advisor.set_week_build(A, punt=["TO"], strong=[]).data["week_build"].target_cats is None


def test_week_build_without_settings_needs_an_until(make):
    rig = make(World(errors={("settings", A): ParseError("yahoo", "no table")}))
    with pytest.raises(ValueError, match="give until"):
        rig.advisor.set_week_build(A, punt=["TO"], strong=[])
    wb = rig.advisor.set_week_build(A, punt=["TO"], strong=[], until=date(2026, 11, 29)).data["week_build"]
    assert wb.until == date(2026, 11, 29)


def _crowded_util(scoring_type: str = "categories") -> World:
    """Wed 25 Nov: five of mine play and four slots start, so Spare Guard and Bench Wing
    contest Util. BLK is won outright (my total far ahead); STL is a swing category. Spare
    Guard's season value sits all in BLK, Bench Wing's in STL and REB, and Bench Wing
    steals more per game."""
    world = World()
    world.settings[A] = settings(A, "Hoops League", scoring_type=scoring_type)
    world.matchups[A] = replace(matchup(A), my_totals=replace(line(300, 120, 70, 30), blk=200.0))
    world.lines = {WING.name: replace(line(WING.pts), stl=3.0)}
    world.ros_edit = {
        SPARE.name: {"cats": {Category.BLK: 9.0}},
        WING.name: {"cats": {Category.STL: 2.0, Category.REB: 1.0}},
    }
    return world


def _week_of(rig) -> _Week:
    with rig.advisor._calling() as call:
        return rig.advisor._week(call, A, "rest_of_week", False)


def test_categories_league_starts_the_player_whose_categories_can_still_move(make):
    week = _week_of(make(_crowded_util()))
    ctx = week.ctx
    day = date(2026, 11, 25)
    started = lineup_by_day(
        ctx.my_roster, ctx.per_game, ctx.my_lineup_values, ctx.schedule, [day], SLOTS, ctx.active_days
    )[day]
    plain = lineup_by_day(ctx.my_roster, ctx.per_game, ctx.values, ctx.schedule, [day], SLOTS, ctx.active_days)[day]
    # a won BLK no longer decides the Util slot: the STL swing does
    assert WING.key in started and SPARE.key not in started
    assert SPARE.key in plain and WING.key not in plain
    assert analyze_week_ctx(ctx).expected_cats_won >= analyze_week_ctx(replace(ctx, my_values=None)).expected_cats_won


def test_a_punt_you_are_winning_counts_in_the_lineup_in_both_league_types(make):
    # REB is punted but projected won (59%): both league types count it in the lineup, since a
    # one-win league's targets take a won punt like any other category (#139)
    punt_reb = Config(leagues={A: LeagueConfig(build={"punt": ["REB"]})}, projections="bbm")
    values = {}
    for scoring in ("categories", "one_win"):
        world = _crowded_util(scoring)
        world.ros_edit = {WING.name: {"cats": {Category.REB: 2.0}}}
        ctx = _week_of(make(world, config=punt_reb)).ctx
        reb = next(o for o in analyze_week_ctx(ctx).categories if o.category is Category.REB)
        assert reb.win_prob > 0.5
        values[scoring] = ctx.my_lineup_values[WING.key]
    assert values["categories"] > 0.0
    assert values["one_win"] > 0.0


def test_one_win_league_lineup_values_only_the_targeted_categories(make):
    # a player whose only category is outside the one-win targets (and not punted) is worth
    # nothing in a one-win lineup, while a categories league counts him
    from h2h_advisor.analysis.build import Build, one_win_targets

    def off_target(ctx):
        targets = set(one_win_targets(Build(), analyze_week_ctx(ctx).categories))
        return [c for c in NINE_CAT if c not in targets]

    off = off_target(_week_of(make(_crowded_util("one_win"))).ctx)
    assert off
    values = {}
    for scoring in ("categories", "one_win"):
        world = _crowded_util(scoring)
        world.ros_edit = {WING.name: {"cats": {off[0]: 2.0}}}
        ctx = _week_of(make(world)).ctx
        if scoring == "one_win":
            assert off[0] in off_target(ctx)
        values[scoring] = ctx.my_lineup_values[WING.key]
    assert values["categories"] > 0.0
    assert values["one_win"] == 0.0


def test_build_ros_leaves_punted_categories_out():
    from h2h_advisor.service import _build_ros

    blocker = {Category.BLK: 3.0, Category.REB: 1.5, Category.STL: 1.5, Category.PTS: -2.0,
               Category.AST: -2.0, Category.FT_PCT: -2.0, Category.TPM: 0.0,
               Category.FG_PCT: 0.0, Category.TO: 0.0}  # fmt: skip
    values = {"blocker": sum(blocker.values()) / 9, "nocats": 0.4}
    punt = frozenset({Category.PTS, Category.AST, Category.FT_PCT})
    out = _build_ros(values, {"blocker": blocker}, punt)
    assert values["blocker"] == pytest.approx(0.0)  # BBM's Value: a throwaway
    assert out["blocker"] == pytest.approx(1.0)  # for a punt-PTS/AST/FT build: a keeper
    assert out["nocats"] == 0.4
    assert _build_ros(values, {"blocker": blocker}, frozenset())["blocker"] == pytest.approx(0.0)


# -- trades -------------------------------------------------------------------------

# Mine (Nickeil Alexander-Walker, #4) is all PTS, theirs (Opp Three, #5) all STL, at the
# same 0.3 value; everyone else is far out of their band. Nine players are rostered, so
# both are above waiver level.
TRADE_EDIT = {
    MID.name: {"rank": 4, "value": 0.3, "cats": {Category.PTS: 2.7}},
    OPP[2].name: {
        "rank": 5,
        "value": 0.3,
        "cats": {Category.STL: 2.7},
        "tags": (AnalystTag("Josh", "Buy Low", "Shooting will come back (1.0d)"),),
    },
}
PUNT_PTS = Config(leagues={A: LeagueConfig(build={"punt": ["PTS"]})}, projections="bbm")


def test_find_trades_follows_the_season_build_under_a_week_build(make):
    rig = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS)
    before = rig.advisor.find_trades("hoops").data
    rig.advisor.set_week_build(A, punt=["TO"], strong=["PTS"])
    after = rig.advisor.find_trades("hoops").data
    assert after["build"] == {"punt": ["PTS"], "source": "pinned"}
    assert after["proposals"] == before["proposals"]


def test_find_trades_proposes_a_band_trade_for_my_build_with_bbm_tags(make):
    env = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS).advisor.find_trades("hoops")
    data = env.data
    assert (data["name"], data["my_team"]) == ("Hoops League", "My Team")
    assert data["build"] == {"punt": ["PTS"], "source": "pinned"}
    assert data["reason"] is None
    (p,) = data["proposals"]
    assert (p.give.player.name, p.get.player.name, p.team_id, p.team_name) == (MID.name, "Opp Three", "4", "Rivals")
    assert (p.give.rank, p.get.rank) == (4, 5)
    # Free: Hot Pickup (SF/PF, 2/9 a category), Waiver Guy (PG, 4/9), Meh Center (C, -2/9),
    # so over the eight unpunted the C wire is at -2/9 and the SF/PF one at 2/9 (the last of
    # fewer than three); nobody free plays SG, so it gets the worst, -2/9.
    assert data["replacement"] == {"PG": 0.44, "SG": -0.22, "SF": 0.22, "PF": 0.22, "C": -0.22, "any": -0.22}
    # STL over the eight unpunted, plus the center being harder to replace than an SF/PF.
    assert p.replacement_gap == pytest.approx(round(-4 / 9, 3))
    assert p.my_gain == pytest.approx(round(2.7 / 8 + 4 / 9, 3))
    assert p.tag_reasons == ("buys low on Opp Three (BBM: Buy Low)",)
    assert p.get.tags[0].note == "Shooting will come back (1.0d)"
    assert {f"yahoo:taken:{A}", "bbm:ros"} <= set(ages(env))


def test_find_trades_leaves_free_agents_without_category_values_out_of_replacement(make):
    edit = {**TRADE_EDIT, MEH.name: {"value": -2.0, "cats": {}}}  # the only free center
    data = make(World(ros_edit=edit), config=PUNT_PTS).advisor.find_trades(A).data
    # Nobody free with numbers plays C: the worst free agent left (Hot Pickup, 2/9), not 0.
    assert data["replacement"]["C"] == 0.22


def test_find_trades_leaves_free_agents_out_for_the_season_out_of_replacement(make):
    gone = P("Gone Center", "POR", ("C",), 9.0, 20)  # 1.0 a category, but no games left
    world = World(ros_edit=TRADE_EDIT, bbm_extra_fas=[gone], ros_games={gone.name: 0})
    data = make(world, config=PUNT_PTS).advisor.find_trades(A).data
    # Counted, he would make the 3rd best overall Hot Pickup (2/9) instead of Meh Center.
    assert data["replacement"]["any"] == -0.22
    (p,) = data["proposals"]
    assert p.my_gain == pytest.approx(round(2.7 / 8 + 4 / 9, 3))


def test_find_trades_replacement_map_is_in_my_build(make):
    # Waiver Guy, the only free PG, is all points: worth 0.4 to anyone, -0.001 to a punt-PTS
    # build (shown 0.0, never -0.0).
    edit = {**TRADE_EDIT, WAIVER.name: {"value": 0.4, "cats": {Category.PTS: 3.608, Category.STL: -0.008}}}
    data = make(World(ros_edit=edit), config=PUNT_PTS).advisor.find_trades(A).data
    assert data["replacement"]["PG"] == 0.0
    assert str(data["replacement"]["PG"]) == "0.0"  # never -0.0


def test_find_trades_without_free_agents_gives_raw_gains_and_says_so(make):
    world = World(ros_edit=TRADE_EDIT, yahoo_taken=[HOT, WAIVER, MEH])  # everyone rostered
    env = make(world, config=PUNT_PTS).advisor.find_trades(A, team="rivals")
    assert env.data["replacement"] == {}
    (p,) = env.data["proposals"]
    assert p.my_gain == pytest.approx(round(2.7 / 8, 3)) and p.replacement_gap == 0
    assert "Hoops League: no free agents with BBM numbers, so trade gains are raw build value" in " ".join(env.notices)


def test_find_trades_ranks_by_value_where_bbm_shows_no_rank(make):
    edit = {k: {key: v for key, v in e.items() if key != "rank"} for k, e in TRADE_EDIT.items()}
    (p,) = make(World(ros_edit=edit), config=PUNT_PTS).advisor.find_trades(A).data["proposals"]
    assert p.give.rank == p.get.rank - 1  # the two 0.3s, next to each other by value


def test_find_trades_give_and_team_filters(make):
    advisor = make(World(ros_edit=TRADE_EDIT, yahoo_taken=[HOT]), config=PUNT_PTS).advisor
    assert len(advisor.find_trades(A, give="alexander").data["proposals"]) == 1
    assert len(advisor.find_trades(A, team="rival").data["proposals"]) == 1
    assert len(advisor.find_trades(A, team="4").data["proposals"]) == 1
    third = advisor.find_trades(A, give="Alexander", team="third")
    assert third.data["proposals"] == []
    assert third.data["reason"].startswith("none qualify for that player with that team")
    with pytest.raises(ValueError, match="matches none of your players"):
        advisor.find_trades(A, give="nobody")
    with pytest.raises(ValueError, match="matches several of your players"):
        advisor.find_trades(A, give="e")
    with pytest.raises(ValueError, match="matches no other team"):
        advisor.find_trades(A, team="nobody")
    with pytest.raises(ValueError, match="matches several teams"):
        advisor.find_trades(A, team="r")


def test_find_trades_never_offers_a_kept_player(make):
    rig = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS)
    rig.advisor.add_note("keep", MID.name, A)
    data = rig.advisor.find_trades(A).data
    assert data["proposals"] == []
    assert data["reason"].startswith("none qualify:")
    assert "no protected player of yours (never_drop or a keep note) sent" in data["reason"]


def test_the_none_qualify_reason_names_every_rule():
    reason = _no_trades_reason(False, False, None)
    for rule in (
        "the same BBM band (rank, value and games left)",
        "a gain for your build of at least 0.03 per game",
        "neither player at waiver level",
        "no protected player of yours (never_drop or a keep note) sent",
        "no Buy Low or Must Add player of yours sent",
        "no Sell High or Droppable player received",
        "no player received with no games left",
    ):
        assert rule in reason


def test_find_trades_names_rostered_players_bbm_does_not_project(make):
    ghosts = [P(f"Ghost {i}", "SAC", ("C",), 0.0, 5) for i in range(7)]
    env = make(World(ros_edit=TRADE_EDIT, yahoo_taken=ghosts), config=PUNT_PTS).advisor.find_trades(A)
    assert "Hoops League: no BBM projection for 7 rostered players, left out: " in " ".join(env.notices)
    assert any(n.endswith("Ghost 4 and 2 more") for n in env.notices)
    assert len(env.data["proposals"]) == 1


def test_find_trades_without_yahoos_rosters_is_no_data(make):
    env = make(World(errors=no_taken(A))).advisor.find_trades(A)
    assert env.data is None
    assert env.notices


def test_find_trades_without_the_league_list_is_no_data(make):
    env = make(World(errors={("leagues", ""): ParseError("home", "no table")})).advisor.find_trades(A)
    assert env.data is None
    assert f"my team in league {A} is unknown: the league list is unavailable" in env.notices


def test_find_trades_reads_note_only_badges_bbm_injuries_and_skips_rows_without_categories(make):
    note_only = AnalystTag("Josh", None, "Big game, not chasing it (2.1d)")
    edit = {
        **TRADE_EDIT,
        MID.name: {**TRADE_EDIT[MID.name], "tags": (note_only,)},
        OPP[3].name: {"rank": 7, "value": 2.0, "cats": {}},  # a value but no category values
    }
    world = World(ros_edit=edit, bbm_status={OPP[2].name: "INJ"})
    env = make(world, config=PUNT_PTS).advisor.find_trades(A)
    (p,) = env.data["proposals"]
    assert p.give.tags == (note_only,)  # carried through, and no crash on its missing tag
    assert p.get.status == "INJ"  # Yahoo shows none: BBM's Inj column is the fallback
    assert p.flags == ("Opp Three: injury status INJ",)
    assert "no BBM projection for 1 rostered players, left out: Opp Four" in " ".join(env.notices)


def test_find_trades_cuts_at_the_leagues_rostered_count(make):
    # Nine players are rostered: #10 for #11 is waiver level on both sides.
    edit = {MID.name: {**TRADE_EDIT[MID.name], "rank": 10}, OPP[2].name: {**TRADE_EDIT[OPP[2].name], "rank": 11}}
    data = make(World(ros_edit=edit), config=PUNT_PTS).advisor.find_trades(A, give="alexander").data
    assert data["proposals"] == []
    assert data["reason"] == (
        f"none qualify: {MID.name} is ranked #10, waiver level in a league with 9 rostered players: "
        "nobody trades for him, stream instead"
    )


def test_find_trades_names_why_the_given_player_is_never_offered(make):
    rig = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS)
    rig.advisor.add_note("keep", MID.name, A)
    assert rig.advisor.find_trades(A, give="alexander").data["reason"] == (
        f"none qualify: {MID.name} is protected (never_drop in config or a keep note)"
    )


def test_find_trades_names_a_bbm_tag_that_keeps_the_given_player(make):
    rising = {**TRADE_EDIT, MID.name: {**TRADE_EDIT[MID.name], "tags": (AnalystTag("Josh", "Must Add"),)}}
    assert (
        make(World(ros_edit=rising), config=PUNT_PTS).advisor.find_trades(A, give="alexander").data["reason"]
        == f"none qualify: Basketball Monster tags {MID.name} Must Add: hold him rather than sell"
    )


def test_find_trades_with_never_drop_in_config(make):
    config = Config(never_drop=[MID.name], leagues=PUNT_PTS.leagues, projections="bbm")
    assert make(World(ros_edit=TRADE_EDIT), config=config).advisor.find_trades(A).data["proposals"] == []


def test_find_trades_never_decodes_entries_cached_in_the_old_shapes(make):
    """Before the trade advisor, the taken list was cached as plain players and the ROS
    page without ranks or tags; both keys moved, so neither is read as the new shape."""
    rig = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS)
    rig.cache.put(f"taken:{A}", [MID.player()], now=rig.clock())
    rig.cache.put("bbm:ros", BbmPage([], None, "All", None, {}), now=rig.clock())
    (p,) = rig.advisor.find_trades(A).data["proposals"]
    assert p.get.tags  # the fresh ROS page, not the cached empty one
    assert rig.advisor.free_agents(A).data is not None  # the taken list decodes too


def test_yahoo_player_lists_are_cached_under_keys_naming_their_projection_shape(make):
    """The rostered, waivers and free-agent lists gained Yahoo's projection: a list cached
    before has none, so the keys moved and an old entry is never read as the new shape."""
    rig = make()
    rig.world.raise_on["bbm"] = FetchFailed("bbm", 500)  # free agents fall back to Yahoo's list
    for old in (f"rostered:{A}", f"waivers:{A}", f"free_agents:{A}"):
        rig.cache.put(old, [], now=rig.clock())
    assert {f.player.key for f in rig.advisor.free_agents(A).data["free_agents"]} >= {HOT.key, WAIVER.key}
    for new in (f"rostered_proj:{A}", f"waivers_proj:{A}", f"free_agents_proj:{A}"):
        assert rig.cache.get(new) is not None, new


def test_a_player_on_a_roster_is_never_a_free_agent_however_stale_the_taken_list(make):
    # Yahoo's cached list of rostered players predates an add (mine) and a pickup (theirs):
    # the fresher roster pages win, so neither is offered as an add, and a notice says why
    stale = (SPARE.name, OPP[1].name)
    env = make(World(stale_taken=stale)).advisor.rank_streamers(A, "rest_of_week", max_results=50)
    adds = {o.add.name for o in env.data["options"]}
    assert adds and not adds & set(stale)
    (notice,) = [n for n in env.notices if "cached free agent(s) now on a roster" in n]
    assert f"2 cached free agent(s) now on a roster left out ({OPP[1].name}, {SPARE.name})" in notice
    plan = make(World(stale_taken=stale)).advisor.plan_adds(A).data["plan"]
    assert not {m.add.name for m in plan.moves} & set(stale)
    brief = make(World(stale_taken=stale)).advisor.daily_brief([A])
    assert any("cached free agent(s) now on a roster" in n for n in brief.notices)
    ups = make(World(stale_taken=stale)).advisor.long_term_upgrades(A).data
    assert not {u.add.name for u in ups} & set(stale)
    # an up-to-date list: no notice
    fresh = make().advisor.rank_streamers(A, "rest_of_week")
    assert not [n for n in fresh.notices if "now on a roster" in n]
    # no list at all (Yahoo and BBM both fail): nothing to leave out, no streamers
    lost = {
        ("league_view", "1002"): ParseError("league", "no table"),
        ("free_agents", B): ParseError("players", "no table"),
    }
    none = make(World(errors=lost | no_taken(B)))
    assert none.advisor.rank_streamers(B, "rest_of_week").data is None


def test_a_stale_free_agent_is_matched_to_the_roster_by_a_short_yahoo_name_too(make):
    # Yahoo shortens my player's name; the free agent from BBM carries BBM's key
    world = World(stale_taken=(MID.name,), yahoo_names={MID.name: "N. Alexander-Walker"})
    env = make(world).advisor.rank_streamers(A, "rest_of_week", max_results=50)
    assert MID.name not in {o.add.name for o in env.data["options"]}
    assert any(f"now on a roster left out ({MID.name})" in n for n in env.notices)


def test_the_player_the_il_plan_drops_is_still_on_the_roster_not_a_free_agent(make):
    # BIG returns from IL and the IL plan drops my weakest (WING), whom the stale list misses
    world = World(my_slots=["G", "F", "IL", "Util", "BN"], stale_taken=(WING.name,))
    env = make(world).advisor.rank_streamers(A, "rest_of_week", max_results=50)
    assert WING.name not in {o.add.name for o in env.data["options"]}
    assert any(f"now on a roster left out ({WING.name})" in n for n in env.notices)
    assert WING.name not in {m.add.name for m in make(world).advisor.plan_adds(A).data["plan"].moves}
    assert WING.name not in {u.add.name for u in make(world).advisor.long_term_upgrades(A).data}


def test_find_trades_takes_my_team_from_my_roster_page_not_the_stale_list(make):
    # an add made since the cached list: mine to trade, not a free agent setting replacement
    fresh = make(World(ros_edit=TRADE_EDIT), config=PUNT_PTS).advisor.find_trades(A).data
    rig = make(World(ros_edit=TRADE_EDIT, stale_taken=(MID.name,)), config=PUNT_PTS)
    stale = rig.advisor.find_trades(A).data
    assert stale["replacement"] == fresh["replacement"]
    assert stale["proposals"] == fresh["proposals"]
    assert len(rig.advisor.find_trades(A, give="alexander").data["proposals"]) == 1


def test_find_trades_counts_a_player_traded_to_me_since_on_my_team_alone(make, monkeypatch):
    # the cached list still has him on his old team; my roster page has him
    from h2h_advisor import service as service_module

    seen: list[tuple[str, str]] = []
    real = service_module.find_trades_ctx

    def spy(players, *args, **kwargs):
        seen.extend((p.player.name, p.team_id) for p in players)
        return real(players, *args, **kwargs)

    monkeypatch.setattr(service_module, "find_trades_ctx", spy)
    make(World(ros_edit=TRADE_EDIT, yahoo_taken=[MID]), config=PUNT_PTS).advisor.find_trades(A)
    mine = {t for name, t in seen if name == STAR.name}
    assert [t for name, t in seen if name == MID.name] == list(mine)


# -- Yahoo mode: Yahoo's projections and ESPN's schedule, never BBM --------------------


class FakeScoreboard(FakeEspn):
    """ESPN with the scoreboard: SCHEDULE's teams per day; no athlete found unless mpg."""

    def __init__(self, mpg=None, fail_days=(), season=None, schedule=None):
        super().__init__(mpg, season=season)
        self.days: list[date] = []
        self.fail_days = set(fail_days)
        self.schedule = SCHEDULE if schedule is None else schedule

    def athlete_id(self, name, team):
        return None if self.mpg is None else super().athlete_id(name, team)

    def teams_playing(self, day):
        self.days.append(day)
        if day in self.fail_days:
            raise EspnError("scoreboard down")
        return self.schedule.get(day, frozenset())


def no_bbm(calls: list):
    def factory(session, index):
        calls.append("bbm")
        raise AssertionError("Yahoo mode must never build a BBM source")

    return factory


YAHOO = Config(projections="yahoo")
ROSTERED = [*MINE, *OPP]


def yahoo_rig(make, world: World | None = None, config: Config = YAHOO, espn=None):
    """A Yahoo-mode rig; ``rig.bbm_calls`` records any attempt to build the BBM source."""
    world = world or World()
    world.projected = True
    calls: list = []
    rig = make(world, config, espn or FakeScoreboard(), bbm_source=no_bbm(calls))
    rig.bbm_calls = calls
    return rig


def pool_values(rostered=ROSTERED, others: dict | None = None):
    """The values the service must give: z-scores over the rostered players' lines, the
    free agents (default HOT, MEH, WAIVER at their lines) scored against them."""
    if others is None:
        others = {p.key: line(p.pts) for p in (HOT, MEH, WAIVER)}
    return z_values({p.key: line(p.pts) for p in rostered}, NINE_CAT, others)


def test_yahoo_mode_answers_every_week_tool_without_building_a_bbm_source(make):
    rig = yahoo_rig(make)
    week = rig.advisor.analyze_week(A)
    streamers = rig.advisor.rank_streamers(A, horizon="rest_of_week")
    trades = rig.advisor.find_trades(A)
    brief = rig.advisor.daily_brief([A, B], horizon="rest_of_week")
    plan = rig.advisor.plan_adds(A)
    upgrades = rig.advisor.long_term_upgrades(A)
    fas = rig.advisor.free_agents(A)

    assert week.data["analysis"].categories
    assert streamers.data["options"] is not None and streamers.data["build"] is not None
    assert trades.data["proposals"] is not None and trades.data["my_team"] == "My Team"
    assert set(brief.data["leagues"]) == {A, B}
    assert all(league["analysis"] is not None for league in brief.data["leagues"].values())
    assert plan.data["plan"] is not None and upgrades.data is not None
    assert {f.player.name for f in fas.data["free_agents"]} == {HOT.name, MEH.name, WAIVER.name}
    assert rig.bbm_calls == []
    assert not any(url.startswith("b/") for url in rig.world.attempts)
    for env in (week, streamers, trades, brief, plan, upgrades, fas):
        assert not any("bbm" in n.casefold() or "basketball monster" in n.casefold() for n in env.notices)
        assert not any(a.source.startswith("bbm") for a in env.ages)
        assert all(a.fetched_at is not None and not a.stale for a in env.ages)
    assert {f"yahoo:taken:{A}", f"yahoo:free_agents:{A}", "espn:schedule"} <= set(ages(week))


def test_yahoo_mode_rows_are_valued_over_the_rostered_players_and_ranked_by_value(make):
    rows = yahoo_rig(make).advisor.projections("ros", league=A).data.rows
    expected = pool_values()

    assert {r.projection.player_key for r in rows} == {p.key for p in EVERYONE}
    for row in rows:
        want = expected[row.projection.player_key]
        assert row.projection.value == pytest.approx(want.value)
        assert row.projection.cat_values == pytest.approx(want.cat_values)
        assert row.projection.per_game == line(next(p.pts for p in EVERYONE if p.key == row.projection.player_key))
        assert row.games == 40.0 and row.projection.minutes is None
        assert row.rank is None and row.tags == ()
        assert row.bbm_id == f"y-{row.projection.name}"
    assert {r.projection.name: r.positions for r in rows}[HOT.name] == HOT.positions
    # the free agents are scored against the rostered pool, never part of it
    joined = z_values({p.key: line(p.pts) for p in [*ROSTERED, HOT]}, NINE_CAT)
    assert expected[STAR.key].value != pytest.approx(joined[STAR.key].value)
    values = [r.projection.value for r in rows]
    assert values == sorted(values, reverse=True)
    own = {r.projection.name: r.own for r in rows}
    assert own[HOT.name] == "free_agent" and own[WAIVER.name] == "waivers" and own[STAR.name] is None


def test_yahoo_mode_week_uses_the_ros_line_on_every_scheduled_day(make):
    rig = yahoo_rig(make, World(yahoo_status={BIG.name: "O"}))
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert {r.projection.name: r.status for r in rig.advisor.projections("ros", league=A).data.rows}[BIG.name] == "O"
    assert week.ctx.per_game[STAR.key] == line(STAR.pts)
    assert week.ctx.schedule == SCHEDULE  # ESPN's, which decides on which days he plays
    assert week.ctx.active_days[STAR.key] == set(SCHEDULE)
    assert week.ctx.active_days[BIG.key] == set()  # ruled out: no day
    assert week.ros_games[STAR.key] == 40.0
    assert week.proj_minutes == {}
    assert week.ctx.values[STAR.key] == pytest.approx(pool_values()[STAR.key].value)


def test_a_player_yahoo_projects_no_games_is_valued_as_a_zero_line_and_gets_no_days(make):
    rig = yahoo_rig(make, World(yahoo_games={WING.name: 0.0}))
    env = rig.advisor.analyze_week(A)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    rows = {r.projection.name: r for r in rig.advisor.projections("ros", league=A).data.rows}

    rostered = [p for p in ROSTERED if p is not WING]
    others = {WING.key: StatLine(), **{p.key: line(p.pts) for p in (HOT, MEH, WAIVER)}}
    want = pool_values(rostered, others)
    assert rows[WING.name].games == 0.0 and rows[WING.name].projection.per_game == StatLine()
    assert rows[WING.name].projection.value == pytest.approx(want[WING.key].value)  # scored, not in the pool
    assert rows[STAR.name].projection.value == pytest.approx(want[STAR.key].value)
    assert week.ctx.active_days[WING.key] == set()  # lineups take effect today: no locked day
    assert not any("no Yahoo projection" in n for n in env.notices)
    sitting = next(f for f in rig.advisor.daily_brief([A]).data["leagues"][A]["facts"] if "Projected to sit" in f)
    assert sitting.startswith(f"Projected to sit though their team plays (Yahoo), me: {WING.name}")


def test_a_zero_game_player_keeps_the_locked_days_before_the_effective_start(make):
    world = World(yahoo_games={WING.name: 0.0})
    world.settings[A] = settings(A, "Hoops League", lineup_effective="tomorrow")
    rig = yahoo_rig(make, world)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert week.ctx.active_days[WING.key] == {date(2026, 11, 25)}  # today, already locked in


def test_players_whose_yahoo_projections_could_not_be_read_are_left_out_of_the_pool(make):
    # the taken list's second page (the opponent's players here) has its GP* header renamed
    rig = yahoo_rig(make, World(unread={p.name for p in OPP}))
    env = rig.advisor.projections("ros", league=A)
    rows = {r.projection.player_key: r for r in env.data.rows}

    names = ", ".join(p.name for p in OPP)
    assert f"Hoops League: could not read Yahoo's projections for 4 player(s), left out: {names}" in env.notices
    # no row at all, where a player Yahoo projects no games has a row with 0 games left
    assert not set(rows) & {p.key for p in OPP}
    assert rows[STAR.key].projection.value == pytest.approx(pool_values(MINE)[STAR.key].value)
    assert rows[STAR.key].projection.value != pytest.approx(pool_values(ROSTERED)[STAR.key].value)
    week = rig.advisor.analyze_week(A)
    assert f"Hoops League: no Yahoo projection for {names}" in week.notices
    trades = rig.advisor.find_trades(A)
    assert f"Hoops League: no Yahoo projection for 4 rostered players, left out: {names}" in trades.notices


def test_a_player_on_the_taken_and_the_cached_available_list_is_a_rostered_one(make):
    rows = yahoo_rig(make, World(yahoo_taken=[HOT])).advisor.projections("ros", league=A).data.rows
    hot = next(r for r in rows if r.projection.name == HOT.name)
    assert hot.own is None
    others = {p.key: line(p.pts) for p in (MEH, WAIVER)}
    assert hot.projection.value == pytest.approx(pool_values([*ROSTERED, HOT], others)[HOT.key].value)


def test_the_unread_projection_notice_names_five_players_and_counts_the_rest(make):
    env = yahoo_rig(make, World(unread={p.name for p in ROSTERED})).advisor.projections("ros", league=A)
    shown = ", ".join(p.name for p in ROSTERED[:5])
    assert f"could not read Yahoo's projections for 9 player(s), left out: {shown} and 4 more" in " ".join(env.notices)


def test_yahoo_mode_without_the_taken_list_has_no_rows_and_no_week(make):
    world = World(errors=no_taken(A))
    rig = yahoo_rig(make, world)
    assert rig.advisor.projections("ros", league=A).data is None
    assert rig.advisor.analyze_week(A).data is None
    assert rig.bbm_calls == []


def test_yahoo_mode_rows_without_the_available_list_are_the_rostered_players(make):
    rig = yahoo_rig(make, World(errors={("free_agents", A): ParseError("players", "no table")}))
    rows = rig.advisor.projections("ros", league=A).data.rows
    assert {r.projection.player_key for r in rows} == {p.key for p in ROSTERED}


def test_yahoo_mode_schedule_is_read_once_per_day_per_call_and_cached_for_its_ttl(make):
    espn = FakeScoreboard()
    rig = yahoo_rig(make, espn=espn)
    brief = rig.advisor.daily_brief([A, B], horizon="rest_of_week")
    assert sorted(espn.days) == sorted(SCHEDULE)  # both leagues, one GET per day
    assert ages(brief)["espn:schedule"].fetched_at == NOW
    assert rig.cache.get("espn_schedule:2026-11-27").value == sorted(SCHEDULE[date(2026, 11, 27)])

    rig.clock.advance(hours=11)
    env = rig.advisor.analyze_week(A)
    assert len(espn.days) == 5  # cached
    assert ages(env)["espn:schedule"] == service_module.SourceAge("espn:schedule", NOW, False)

    rig.clock.advance(hours=2)  # past the 12 h TTL, and Thursday in New York
    rig.advisor.analyze_week(A)
    assert espn.days[5:] == [date(2026, 11, d) for d in (26, 27, 28, 29)]


def test_yahoo_mode_refresh_reloads_the_schedule_past_the_refresh_floor(make):
    espn = FakeScoreboard()
    rig = yahoo_rig(make, espn=espn)
    rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 26))
    rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 26), refresh=True)
    assert len(espn.days) == 2  # within REFRESH_FLOOR_S
    rig.clock.advance(minutes=5)
    rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 26), refresh=True)
    assert len(espn.days) == 4


def test_a_day_espn_cannot_give_is_left_out_with_a_notice(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(fail_days={date(2026, 11, 27)}))
    env = rig.advisor.schedule(date(2026, 11, 26), date(2026, 11, 28))
    assert set(env.data) == {date(2026, 11, 26), date(2026, 11, 28)}
    assert "ESPN schedule for 2026-11-27 unavailable (scoreboard down): no games known for that day" in env.notices
    assert ages(env)["espn:schedule"].stale is True
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert date(2026, 11, 27) not in week.ctx.schedule
    assert rig.bbm_calls == []


def test_a_day_espn_cannot_give_falls_back_to_its_cached_teams_marked_stale(make):
    espn = FakeScoreboard()
    rig = yahoo_rig(make, espn=espn)
    day = date(2026, 11, 27)
    rig.advisor.schedule(day, day)
    rig.clock.advance(hours=13)
    espn.fail_days.add(day)
    env = rig.advisor.schedule(day, day)
    assert env.data == {day: sorted(SCHEDULE[day])}
    assert "ESPN schedule for 2026-11-27 unavailable (scoreboard down); showing cached data" in env.notices
    assert ages(env)["espn:schedule"] == service_module.SourceAge("espn:schedule", NOW, True)


def test_yahoo_mode_week_without_any_schedule_is_unavailable(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(fail_days=set(SCHEDULE)))
    env = rig.advisor.analyze_week(A)
    assert env.data is None
    assert f"league {A}: no ESPN schedule available; week analysis unavailable" in env.notices
    assert ages(env)["espn:schedule"] == service_module.SourceAge("espn:schedule", None, True)


def test_yahoo_mode_without_espn_has_no_schedule(make):
    world = World(projected=True)
    rig = make(world, YAHOO, None, bbm_source=no_bbm([]))
    env = rig.advisor.analyze_week(A)
    assert env.data is None
    assert "ESPN is not available here: the NBA schedule is unknown" in env.notices


def test_yahoo_mode_schedule_range_cap_names_espn(make):
    rig = yahoo_rig(make)
    with pytest.raises(ValueError, match="one ESPN request per day"):
        rig.advisor.schedule(date(2026, 11, 25), date(2026, 12, 9))


def test_yahoo_mode_day_projections_list_the_ros_lines_of_teams_playing_that_day(make):
    world = World(yahoo_games={WING.name: 0.0})
    rig = yahoo_rig(make, world)
    day = date(2026, 11, 26)  # LAL, MIA, DEN, GSW
    env = rig.advisor.projections("day", day)  # default: the first league
    assert env.data.game_date == day
    assert {r.projection.name for r in env.data.rows} == {STAR.name, BIG.name, HOT.name, OPP[2].name}
    assert WING.name not in {r.projection.name for r in env.data.rows}  # MIA plays, but no games left by Yahoo
    assert f"yahoo:taken:{A}" in ages(env) and "espn:schedule" in ages(env)
    other = rig.advisor.projections("day", day, league="Big Men")
    assert f"yahoo:taken:{B}" in ages(other)
    assert rig.bbm_calls == []


def test_yahoo_mode_day_projections_of_a_day_espn_cannot_give_are_none(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(fail_days={date(2026, 11, 26)}))
    env = rig.advisor.projections("day", date(2026, 11, 26), league=A)
    assert env.data is None
    assert any("ESPN schedule for 2026-11-26 unavailable" in n for n in env.notices)


def test_yahoo_mode_projections_without_the_league_list_are_none(make):
    world = World(errors={("leagues", ""): ParseError("home", "no leagues")})
    env = yahoo_rig(make, world).advisor.projections("ros")
    assert env.data is None


def test_bbm_mode_projections_ignore_the_league(make):
    rig = make()
    assert rig.advisor.projections("ros", league=B).data == rig.advisor.projections("ros").data
    assert f"yahoo:taken:{B}" not in ages(rig.advisor.projections("ros", league=B))


def test_status_reports_bbm_as_not_used_in_yahoo_mode(make):
    rig = yahoo_rig(make)
    rig.advisor.analyze_week(A)
    status = rig.advisor.status().data
    assert status["projections"] == "yahoo"
    assert status["sites"]["bbm"] == {
        "used": False,
        "reason": 'projections = "yahoo": Basketball Monster is never read',
    }
    assert status["sites"]["yahoo"]["used"] is True and status["sites"]["yahoo"]["logged_in"] is True
    bbm = make().advisor.status().data
    assert bbm["projections"] == "bbm" and bbm["sites"]["bbm"]["used"] is True
    assert bbm["sites"]["bbm"]["daily_cap"] == 80


def test_status_reports_the_presentation_and_its_theme_file(make, home):
    console = make().advisor.status().data["presentation"]
    assert console == {"format": "console", "theme": None, "theme_file": None}
    deck = Config(projections="bbm", presentation=Presentation(format="deck", theme="Chicago Bulls"))
    shown = make(config=deck).advisor.status().data["presentation"]
    assert (shown["format"], shown["theme"]) == ("deck", "Chicago Bulls")
    assert shown["theme_file"] == str(paths.theme_file("Chicago Bulls"))


def test_yahoo_mode_trade_texts_name_yahoo(make):
    rig = yahoo_rig(make)
    with pytest.raises(ValueError, match="your players with Yahoo numbers"):
        rig.advisor.find_trades(A, give="nobody")
    assert "the same Yahoo band" in _no_trades_reason(False, False, None, "Yahoo")
    world = World(errors={("free_agents", A): ParseError("players", "no table")}, yahoo_waivers=[])
    trades = yahoo_rig(make, world).advisor.find_trades(A)
    assert "Hoops League: no free agents with Yahoo numbers" in " ".join(trades.notices)


def test_yahoo_mode_rotation_fact_compares_recent_with_season_minutes(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(mpg=28.0, season=18.0))
    league = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    kept = next(f for f in league["facts"] if f.startswith("Kept off the drop list"))
    assert kept.startswith(
        "Kept off the drop list, playing more minutes in their last games than over the season (ESPN, last games): "
    )
    assert "28 mpg vs 18 this season" in kept


def _yahoo_week(rig, lid=A):
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, lid, "rest_of_week", False)
        fas = rig.advisor._week_free_agents(call, lid, week, False)
        return week, fas


@pytest.mark.parametrize(("recent", "season", "kept"), [(26.0, 25.0, False), (26.0, 18.0, True)])
def test_yahoo_mode_rotation_player_is_one_playing_well_above_his_season_minutes(make, recent, season, kept):
    rig = yahoo_rig(make, espn=FakeScoreboard(mpg=recent, season=season))
    week, _ = _yahoo_week(rig)
    weakest = {e.player.key for e in week.ctx.my_roster if e.slot not in ("IL", "IL+")}
    assert (set(week.rotation) == weakest) is kept
    assert bool(week.rotation) is kept


def test_yahoo_mode_drop_pool_stands_when_the_weakest_play_steady_minutes(make):
    # every weakest player plays 28 mpg, as he has all season: no role change
    steady = yahoo_rig(make, espn=FakeScoreboard(mpg=28.0, season=27.0))
    without = yahoo_rig(make, espn=FakeScoreboard())  # no minutes known: nobody kept
    jumped = yahoo_rig(make, espn=FakeScoreboard(mpg=28.0, season=18.0))
    pools = {}
    for name, rig in (("steady", steady), ("without", without), ("jumped", jumped)):
        week, fas = _yahoo_week(rig)
        pools[name] = {e.player.key for e in rig.advisor._pool(A, week, fas, positional=False)}
    assert pools["steady"] == pools["without"] and len(pools["steady"]) > 1
    assert len(pools["jumped"]) < len(pools["steady"])  # a real role change keeps players off it


def test_yahoo_mode_minutes_without_a_season_mean_decide_alone(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(mpg=28.0))  # season unknown
    week, _ = _yahoo_week(rig)
    assert week.rotation  # the cautious way: kept on recent minutes alone


def test_minutes_cached_before_the_season_mean_are_never_reused(make):
    # an entry of the old shape (no season mean) would keep every steady player
    espn = FakeScoreboard(mpg=28.0, season=27.0)
    rig = yahoo_rig(make, espn=espn)
    for p in MINE:
        rig.cache.put(f"espn_min:{p.key}", RecentMinutes(5, 28.0, [28.0] * 5, date(2026, 11, 24)), now=NOW)
    week, _ = _yahoo_week(rig)
    assert week.rotation == {}  # loaded again, with the season mean: no role change
    assert espn.calls > 0


def test_minutes_past_their_ttl_stand_in_when_espn_fails(make):
    espn = FakeScoreboard(mpg=28.0, season=18.0)
    rig = yahoo_rig(make, espn=espn)
    first, _ = _yahoo_week(rig)
    assert first.rotation
    rig.clock.advance(hours=7)  # past the 6 h espn_minutes TTL
    espn.fail = True
    env = rig.advisor.analyze_week(A)
    week, _ = _yahoo_week(rig)
    assert set(week.rotation) == set(first.rotation)  # stale beats nothing
    assert ages(env)["espn:minutes"] == service_module.SourceAge("espn:minutes", NOW, True)
    assert any(n.startswith("ESPN game logs unavailable for ") for n in env.notices)


def test_bbm_mode_rotation_ignores_the_season_minutes(make):
    rig = make(espn=FakeEspn(mpg=28.0, season=27.0))
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert week.rotation  # no BBM projected minutes: recent minutes alone, as before


def test_a_ruled_out_player_keeps_his_games_after_the_first_week_of_a_two_week_matchup(make):
    days = [date(2026, 11, 25) + timedelta(days=i) for i in range(14)]  # Wed 25 Nov - Tue 8 Dec
    schedule = {d: frozenset({"DEN", "LAL"}) if i % 2 == 0 else frozenset({"BOS", "MIA"}) for i, d in enumerate(days)}
    world = World(yahoo_status={BIG.name: "O"})
    for lid, name in ((A, "Hoops League"), (B, "Big Men League")):
        world.settings[lid] = settings(lid, name, week_start=days[0], week_end=days[-1])
    rig = yahoo_rig(make, world, espn=FakeScoreboard(schedule=schedule))
    week, _ = _yahoo_week(rig)
    second = set(days[7:])  # Wed 2 Dec on: past the effective start's week
    assert week.ctx.active_days[BIG.key] == second
    assert week.ctx.active_days[STAR.key] == set(days)
    plays = {d for d in week.ctx.active_days[BIG.key] if "DEN" in schedule[d]}
    assert plays == {days[8], days[10], days[12]}


def test_a_ruled_out_player_has_no_locked_day_before_a_tomorrow_effective_start(make):
    days = [date(2026, 11, 25) + timedelta(days=i) for i in range(14)]  # Wed 25 Nov - Tue 8 Dec
    world = World(yahoo_status={BIG.name: "O"})
    for lid, name in ((A, "Hoops League"), (B, "Big Men League")):
        world.settings[lid] = settings(lid, name, week_start=days[0], week_end=days[-1], lineup_effective="tomorrow")
    rig = yahoo_rig(make, world, espn=FakeScoreboard(schedule=dict.fromkeys(days, frozenset({"DEN", "LAL"}))))
    week, _ = _yahoo_week(rig)
    # today's lineup is locked, and today's game is the one his status rules him out of;
    # out from Thu 26 Nov (the effective start) through Wed 2 Dec, back from Thu 3 Dec
    assert days[0] not in week.ctx.active_days[BIG.key]
    assert week.ctx.active_days[BIG.key] == set(days[8:])
    assert days[0] in week.ctx.active_days[STAR.key]


def test_a_cached_yahoo_list_without_the_read_flag_counts_as_unread_not_as_no_games(make):
    rig = yahoo_rig(make)
    rig.advisor.projections("ros", league=A)
    for key in (f"rostered_proj:{A}", f"free_agents_proj:{A}"):
        item = rig.cache.get(key)
        rig.cache.put(
            key, [{k: v for k, v in e.items() if k != "projection_read"} for e in item.value], now=item.fetched_at
        )
    rig.clock.advance(minutes=5)
    env = rig.advisor.projections("ros", league=A)
    assert env.data.rows == []
    names = [p.name for p in ROSTERED[:5]]
    assert (
        f"Hoops League: could not read Yahoo's projections for 12 player(s), left out: {', '.join(names)} and 7 more"
        in env.notices
    )


def test_yahoo_mode_values_are_scored_in_the_leagues_categories_only(make):
    world = World()
    cats = (Category.PTS, Category.REB, Category.TO)
    world.settings[A] = settings(A, "Hoops League", categories=cats)
    rows = yahoo_rig(make, world).advisor.projections("ros", league=A).data.rows
    others = {p.key: line(p.pts) for p in (HOT, MEH, WAIVER)}
    want = z_values({p.key: line(p.pts) for p in ROSTERED}, cats, others)
    for row in rows:
        assert set(row.projection.cat_values) == set(cats)
        assert row.projection.value == pytest.approx(want[row.projection.player_key].value)


def test_yahoo_mode_without_the_league_settings_has_no_rows(make):
    world = World(errors={("settings", A): ParseError("settings", "no table")})
    assert yahoo_rig(make, world).advisor.projections("ros", league=A).data is None


def test_yahoo_mode_never_pairs_a_roster_player_with_another_yahoo_players_row(make):
    # Yahoo shows him as N. Alexander-Walker, who the cached taken list misses; the
    # third team's Nate Alexander-Walker is someone else, however close the names
    nate = P("Nate Alexander-Walker", "BOS", ("SG",), 1.0, 9)
    world = World(yahoo_names={MID.name: "N. Alexander-Walker"}, stale_taken=(MID.name,), yahoo_taken=[nate])
    rig = yahoo_rig(make, world)
    env = rig.advisor.analyze_week(A)
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
    assert player_key("N. Alexander-Walker", "BOS") not in week.ctx.per_game
    assert "Hoops League: no Yahoo projection for N. Alexander-Walker" in env.notices


def test_the_unread_projection_notice_names_exactly_five_players_without_a_count(make):
    world = World(unread={p.name for p in MINE})
    env = yahoo_rig(make, world).advisor.projections("ros", league=A)
    names = ", ".join(p.name for p in MINE)
    assert f"Hoops League: could not read Yahoo's projections for 5 player(s), left out: {names}" in env.notices


def test_the_schedule_age_is_its_oldest_day(make):
    rig = yahoo_rig(make)
    rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 25))
    rig.clock.advance(hours=1)
    env = rig.advisor.schedule(date(2026, 11, 25), date(2026, 11, 26))
    assert ages(env)["espn:schedule"] == service_module.SourceAge("espn:schedule", NOW, False)


def test_a_schedule_of_no_days_has_no_age(make):
    rig = yahoo_rig(make)
    with rig.advisor._calling() as call:
        assert rig.advisor._espn_schedule(call, [], False) == {}
        assert "espn:schedule" not in call.ages


def test_yahoo_mode_no_trades_reason_names_yahoo(make):
    trades = yahoo_rig(make).advisor.find_trades(A, team="Rivals", give="Spare")
    assert trades.data["proposals"] == []
    assert "Yahoo" in trades.data["reason"]


def test_yahoo_mode_build_reads_the_leagues_yahoo_rows(make):
    config = replace(YAHOO, leagues={A: LeagueConfig(build={"punt": ["TO"]})})
    rig = yahoo_rig(make, config=config)
    env = rig.advisor.build(A)
    assert env.data.source == "pinned" and env.data.punt == frozenset({Category.TO})
    assert f"yahoo:taken:{A}" in ages(env)
    assert rig.bbm_calls == []


def test_a_day_espn_cannot_give_is_asked_for_once_per_call(make):
    espn = FakeScoreboard(fail_days={date(2026, 11, 27)})
    rig = yahoo_rig(make, espn=espn)
    rig.advisor.daily_brief([A, B], horizon="rest_of_week")
    assert espn.days.count(date(2026, 11, 27)) == 1  # not again for the second league


def test_yahoo_mode_free_agents_without_the_taken_list_are_yahoos_never_bbms(make):
    rig = yahoo_rig(make, World(errors=no_taken(A)))
    env = rig.advisor.free_agents(A)
    assert {f.player.name for f in env.data["free_agents"]} == {HOT.name, MEH.name, WAIVER.name}
    assert all(f.projection_read for f in env.data["free_agents"])
    assert not any("bbm" in n.casefold() or "basketball monster" in n.casefold() for n in env.notices)
    assert rig.bbm_calls == []


# -- the opponent's activity -------------------------------------------------------


def opponent_activity(rig, league=A, refresh=False):
    with rig.advisor._calling() as call:
        s = rig.advisor._settings(call, league, refresh)
        m = rig.advisor._matchup(call, league, None, refresh)
        return rig.advisor._opponent_activity(call, s, m, refresh), call.notices


def test_opponent_activity_reads_moves_and_this_weeks_adds(make):
    rig = make()
    activity, notices = opponent_activity(rig)
    assert activity == ManagerActivity("4", "Rivals", 40, 1, True)
    assert notices == []
    assert f"y/league/{A}" in rig.world.loads and f"y/adds/{A}/4" in rig.world.loads


def test_opponent_activity_caches_moves_for_a_day_and_adds_for_two_hours(make):
    rig = make()
    opponent_activity(rig)
    rig.clock.advance(minutes=90)
    rig.world.loads.clear()
    opponent_activity(rig)
    assert not any(u.startswith(("y/league", "y/adds")) for u in rig.world.loads)
    rig.clock.advance(minutes=60)
    rig.world.loads.clear()
    opponent_activity(rig)
    assert f"y/adds/{A}/4" in rig.world.loads and f"y/league/{A}" not in rig.world.loads
    rig.clock.advance(hours=21, minutes=30)  # 23h50m after the first read
    rig.world.loads.clear()
    opponent_activity(rig)
    assert f"y/league/{A}" not in rig.world.loads
    rig.clock.advance(minutes=20)
    rig.world.loads.clear()
    opponent_activity(rig)
    assert f"y/league/{A}" in rig.world.loads


def test_opponent_activity_reads_the_adds_again_when_the_week_turns(make):
    rig = make()
    opponent_activity(rig)
    s = rig.world.settings[A]
    rig.world.settings[A] = replace(
        s, week_start=s.week_end + timedelta(days=1), week_end=s.week_end + timedelta(days=7)
    )
    rig.clock.advance(minutes=30)  # past the week's TTL, well within the adds'
    rig.world.loads.clear()
    opponent_activity(rig)
    assert f"y/adds/{A}/4" in rig.world.loads


def test_opponent_activity_is_none_with_a_notice_when_the_opponent_has_no_moves_row(make):
    world = World()
    world.moves = [TeamMoves("9", "My Team", 20)]
    rig = make(world)
    activity, notices = opponent_activity(rig)
    assert activity is None
    assert any("opponent's moves are unknown" in n for n in notices)


def test_opponent_activity_without_the_adds_page_leaves_adds_unknown(make):
    world = World()
    world.errors[("adds", A)] = ParseError("transactions", "the layout changed")
    rig = make(world)
    activity, _ = opponent_activity(rig)
    assert activity == ManagerActivity("4", "Rivals", 40, None, True)


def test_opponent_activity_with_no_season_moves_reads_no_adds_page(make):
    world = World()
    world.moves = [TeamMoves("9", "My Team", 20), TeamMoves("4", "Rivals", 0)]
    rig = make(world)
    activity, notices = opponent_activity(rig)
    assert activity == ManagerActivity("4", "Rivals", 0, 0, True)
    assert notices == []
    assert f"y/adds/{A}/4" not in rig.world.attempts


# -- the opponent's expected adds in the week ------------------------------------------


def active_opponent() -> World:
    """40 moves, k = 3. Opp Four (CHI, 14 points a game, three games left) is their lowest value:
    Hot Pickup (GSW, 22 points, three games) for him cuts our odds."""
    return World()


def passive(world: World, moves: int = 3) -> World:
    world.moves = [TeamMoves("9", "My Team", 20), TeamMoves("4", "Rivals", moves)]
    return world


def test_analyze_week_runs_against_the_opponents_expected_adds(make):
    env = make(active_opponent()).advisor.analyze_week(A)
    activity = env.data["opponent_activity"]
    # 40 moves over 5 weeks and 2 of Wednesday's 7 days: 40 ÷ 5.286 = 7.57 a week;
    # × 5 open days of 7 = 5.4, but 4 − 1 used leaves 3
    assert activity.moves == 40 and activity.adds_per_week == pytest.approx(40 / (5 + 2 / 7))
    assert (activity.adds_used, activity.adds_left, activity.adds_complete) == (1, 3, True)
    assert activity.expected_adds == 3
    # the second add would drop Opp Three (16 points, three games) for Meh Center (5 points, two
    # games): that raises our odds, so one add
    assert [(a.add.name, a.drop.name, a.games) for a in activity.adds] == [
        (HOT.name, OPP[3].name, [date(2026, 11, 26), date(2026, 11, 27), date(2026, 11, 29)])
    ]
    # the opponent got stronger: the headline odds are below the as-rostered ones
    assert env.data["matchup_win_prob"] < activity.matchup_win_prob_as_rostered
    assert {f"yahoo:moves:{A}", f"yahoo:adds:{A}:4"} <= set(ages(env))


def test_the_as_rostered_odds_are_the_odds_against_a_passive_opponent(make):
    active = make(active_opponent()).advisor.analyze_week(A).data
    still = make(passive(active_opponent())).advisor.analyze_week(A).data
    assert still["opponent_activity"].expected_adds == 0
    assert active["opponent_activity"].matchup_win_prob_as_rostered == still["matchup_win_prob"]


def test_the_as_rostered_odds_are_the_old_ones_when_their_add_swings_a_contested_category(make):
    # one-win league, Spare Guard and Bench Wing contest my Util; Hot Pickup steals 5 a game,
    # so their add of him moves STL, and with it who I start. Bench Wing's second category is
    # TO, outside the targets: REB, a won punt, is now a target (#139) and would make the two
    # league types start the same player.
    def world() -> World:
        w = _crowded_util("one_win")
        w.ros_edit = {**w.ros_edit, WING.name: {"cats": {Category.STL: 2.0, Category.TO: 1.0}}}
        w.lines = {**w.lines, HOT.name: replace(line(HOT.pts), stl=5.0)}
        w.matchups[A] = replace(matchup(A), my_totals=replace(line(300, 120, 70, 30), blk=200.0, stl=25.0))
        return w

    active = make(world()).advisor.analyze_week(A).data
    still = make(passive(world())).advisor.analyze_week(A).data
    assert [a.add.name for a in active["opponent_activity"].adds] == [HOT.name]
    assert active["opponent_activity"].matchup_win_prob_as_rostered == still["matchup_win_prob"]


def test_no_expected_add_reads_no_free_agents_and_leaves_the_odds_as_rostered(make):
    rig = make(passive(active_opponent()))
    data = rig.advisor.analyze_week(A).data
    activity = data["opponent_activity"]
    assert activity.expected_adds == 0 and activity.adds == []
    assert data["matchup_win_prob"] == activity.matchup_win_prob_as_rostered
    assert not any(u.startswith(f"y/players/{A}") for u in rig.world.loads)


def test_adds_used_read_as_a_lower_bound_say_so(make):
    world = active_opponent()
    world.adds = (2, False)
    activity = make(world).advisor.analyze_week(A).data["opponent_activity"]
    assert (activity.adds_used, activity.adds_left, activity.adds_complete) == (2, 2, False)


def test_the_as_rostered_odds_pick_my_lineup_as_the_headline_odds_do(make):
    # Spare Guard and Bench Wing contest Util: the build's lineup values start Bench Wing.
    # A passive opponent makes no add, so the two odds are the same week.
    data = make(passive(_crowded_util())).advisor.analyze_week(A).data
    assert data["opponent_activity"].adds == []
    assert data["matchup_win_prob"] == data["opponent_activity"].matchup_win_prob_as_rostered


def test_the_week_every_tool_builds_on_has_the_opponents_adds(make):
    rig = make(active_opponent())
    with rig.advisor._calling() as call:
        week = rig.advisor._week(call, A, "rest_of_week", False)
        fas = rig.advisor._week_free_agents(call, A, week, False)
    assert HOT.key in {e.player.key for e in week.ctx.opp_roster}
    # a modelled add is on no roster page: he is still a free agent for us
    assert HOT.key in {f.player.key for f in fas}


def test_my_swap_of_the_opponents_modelled_add_rewrites_his_days_for_both(make):
    # our add of Hot Pickup undoes theirs: he leaves their roster, Opp Four gets his days back,
    # and he plays for us only, on the days our add gives him
    from h2h_advisor.analysis.streamers import _swap

    ctx = _week_of(make(active_opponent())).ctx
    as_rostered = _week_of(make(passive(active_opponent()))).ctx
    days = sorted(SCHEDULE)

    def starts(c, roster, values):
        lineups = lineup_by_day(roster, c.per_game, values, c.schedule, days, SLOTS, c.active_days)
        return [d for d in days if HOT.key in lineups[d]]

    sunday = date(2026, 11, 29)
    drop = next(e for e in ctx.my_roster if e.player.name == MID.name)
    swapped = _swap(ctx, drop, HOT.player(), {sunday}, sunday)
    assert starts(ctx, ctx.opp_roster, ctx.values) == [date(2026, 11, 26), date(2026, 11, 27), sunday]
    assert HOT.key not in {e.player.key for e in swapped.opp_roster}
    assert starts(swapped, swapped.opp_roster, swapped.values) == []
    assert starts(swapped, swapped.my_roster, swapped.my_lineup_values) == [sunday]
    four = OPP[3].key
    assert swapped.active_days[four] == as_rostered.active_days[four]
    assert swapped.opp_modelled == ()


def test_the_opponents_model_never_drops_the_player_their_il_return_releases(make):
    # Opp Three (GSW, in IL) is back Thursday; their IL plan makes room with Opp Two (now their
    # lowest value), who keeps Wednesday's game. The modelled add drops Opp Four instead.
    world = active_opponent()
    world.opp_slots = ["G", "F", "IL", "Util"]
    world.ros_edit = {OPP[1].name: {"value": 1.0}}
    week = _week_of(make(world))
    assert sorted(week.ctx.active_days[OPP[1].key]) == [date(2026, 11, 25)]
    assert [(a.add.name, a.drop.name) for a in week.opponent_activity.adds] == [(HOT.name, OPP[3].name)]


def test_the_plan_adds_the_opponents_modelled_add_first_and_counts_denying_him(make):
    plan = make(active_opponent()).advisor.plan_adds(A).data["plan"]
    assert [(m.add.name, m.on) for m in plan.moves if m.add.name == HOT.name] == [(HOT.name, date(2026, 11, 25))]
    brief = make(active_opponent()).advisor.daily_brief([A]).data["leagues"][A]
    assert [m.on for m in brief["potential"].moves if m.add.name == HOT.name] == [date(2026, 11, 25)]


def test_the_streamers_count_denying_the_opponent_their_modelled_add(make):
    def hot_pts(world):
        options = make(world).advisor.rank_streamers(A, "rest_of_week").data["options"]
        return {o.drop.name: o.per_cat_delta[Category.PTS] for o in options if o.add.name == HOT.name}

    active, still = hot_pts(active_opponent()), hot_pts(passive(active_opponent()))
    assert active and set(active) == set(still)
    # taking him from them is worth his points to them too
    assert all(active[name] > still[name] for name in active)


def test_the_opponents_adds_leave_out_cached_free_agents_now_on_a_roster(make):
    world = active_opponent()
    world.stale_taken = (OPP[0].name,)
    env = make(world).advisor.analyze_week(A)
    assert any(f"1 cached free agent(s) now on a roster left out ({OPP[0].name})" in n for n in env.notices)
    assert [a.add.name for a in env.data["opponent_activity"].adds] == [HOT.name]


def test_without_the_opponents_moves_the_week_is_as_rostered_with_a_notice(make):
    world = active_opponent()
    world.moves = [TeamMoves("9", "My Team", 20)]
    env = make(world).advisor.analyze_week(A)
    still = make(passive(active_opponent())).advisor.analyze_week(A).data
    assert env.data["opponent_activity"] is None
    assert any("opponent's moves are unknown" in n for n in env.notices)
    assert env.data["matchup_win_prob"] == pytest.approx(still["matchup_win_prob"])


def test_without_free_agents_the_opponents_adds_are_not_modelled_with_a_notice(make, monkeypatch):
    rig = make(active_opponent())
    monkeypatch.setattr(rig.advisor, "_free_agents", lambda *args: None)
    env = rig.advisor.analyze_week(A)
    activity = env.data["opponent_activity"]
    assert activity.expected_adds == 3 and activity.adds == []
    assert env.data["matchup_win_prob"] == activity.matchup_win_prob_as_rostered
    assert any("no free agents read, so the opponent's adds are not modelled" in n for n in env.notices)


def test_daily_brief_carries_each_leagues_opponent_activity(make):
    env = make(active_opponent()).advisor.daily_brief([A])
    activity = env.data["leagues"][A]["opponent_activity"]
    assert [a.add.name for a in activity.adds] == [HOT.name]


# -- contested adds ----------------------------------------------------------------------


def test_the_plans_add_of_the_opponents_modelled_add_is_contested(make):
    plan = make(active_opponent()).advisor.plan_adds(A).data["plan"]
    assert [(m.add.name, m.contested) for m in plan.moves] == [
        (HOT.name, True),
        (WAIVER.name, False),
        (MEH.name, False),
    ]


def test_a_streamer_option_adding_the_opponents_modelled_add_is_contested(make):
    options = make(active_opponent()).advisor.rank_streamers(A, "rest_of_week").data["options"]
    assert {(o.add.name, o.contested) for o in options} == {(HOT.name, True), (WAIVER.name, False)}


def test_against_a_passive_opponent_nothing_is_contested_and_no_claim_is_warned_of(make):
    brief = make(passive(active_opponent())).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert HOT.name in {m.add.name for m in brief["potential"].moves}
    assert not any(m.contested for m in brief["potential"].moves)
    assert not any(o.contested for o in brief["streamers"])
    assert not any("Contested" in f or "may claim him too" in f for f in brief["facts"])


def test_the_brief_says_to_make_the_contested_add_first_today(make):
    brief = make(active_opponent()).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert [m.add.name for m in brief["potential"].moves if m.contested] == [HOT.name]
    assert [o.contested for o in brief["streamers"] if o.add.name == HOT.name] == [True]
    assert (
        "Contested: Rivals is modelled to add Hot Pickup too. Make that add first, today, before they can "
        "(it counts from Wed 2026-11-25); if they get him first, re-read the plan"
    ) in brief["facts"]
    assert "Waiver Guy is on waivers: Rivals, with 3 add(s) left this week, may claim him too" in brief["facts"]


def test_a_waiver_add_says_the_opponent_may_claim_him_whether_a_claim_or_an_add_if_free(make):
    from h2h_advisor.service import _contest_facts

    rig = make(active_opponent())
    week = _week_of(rig)
    plan = rig.advisor.plan_adds(A).data["plan"]
    claim = next(m for m in plan.moves if m.add.name == WAIVER.name)
    warned = ["Waiver Guy is on waivers: Rivals, with 3 add(s) left this week, may claim him too"]
    assert _contest_facts(week, replace(plan, moves=[claim])) == warned
    assert _contest_facts(week, replace(plan, moves=[replace(claim, claim=False, if_free=True)])) == warned
    assert _contest_facts(week, replace(plan, moves=[replace(claim, claim=False)])) == []
    assert _contest_facts(replace(week, opponent_activity=None), replace(plan, moves=[claim])) == []


def test_the_waiver_line_says_up_to_the_cap_when_their_adds_this_week_were_not_read(make):
    world = active_opponent()
    world.errors[("adds", A)] = ParseError("transactions", "the layout changed")
    brief = make(world).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert brief["opponent_activity"].adds_used is None
    assert [f for f in brief["facts"] if "may claim him too" in f] == [
        "Waiver Guy is on waivers: Rivals, with up to 4 add(s) left this week, may claim him too"
    ]


def test_the_waiver_line_says_at_most_when_their_adds_this_week_are_a_lower_bound(make):
    world = active_opponent()
    world.adds = (2, False)
    brief = make(world).advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    assert [f for f in brief["facts"] if "may claim him too" in f] == [
        "Waiver Guy is on waivers: Rivals, with at most 2 add(s) left this week, may claim him too"
    ]


LONG_HAUL = P("Long Haul", "ATL", ("C",), 6.0, 1)  # a season upgrade who scores nothing this week


def _with_a_second_upgrade(world: World) -> World:
    """Long Haul: an upgrade on season value, but no add the opponent model makes (he'd cost them points)."""
    world.bbm_extra_fas = [LONG_HAUL]
    return world


def test_a_long_term_upgrade_adding_the_opponents_modelled_add_is_contested(make):
    rig = make(_with_a_second_upgrade(active_opponent()))
    with rig.advisor._calling() as call:
        modelled = {m.key for m in rig.advisor._week(call, A, "rest_of_week", False).ctx.opp_modelled}
    assert HOT.key in modelled and LONG_HAUL.key not in modelled
    brief = rig.advisor.daily_brief([A], horizon="rest_of_week").data["leagues"][A]
    upgrades = rig.advisor.long_term_upgrades(A).data
    for listed in (brief["upgrades"], upgrades):
        flags = {u.add.name: u.contested for u in listed}
        assert flags.get(HOT.name) is True and flags.get(LONG_HAUL.name) is False, flags
    still = make(passive(_with_a_second_upgrade(active_opponent()))).advisor.long_term_upgrades(A).data
    assert HOT.name in {u.add.name for u in still}
    assert not any(u.contested for u in still)


# -- the cockpit: every league from the cache, on a cache-only Advisor ------------------


def cache_only(rig: Rig, config: Config) -> Advisor:
    """A cache-only Advisor over the rig's cache (filled by the rig's own tools); its
    session factory is the rig's, so any session it asked for would be counted."""
    world = rig.world
    return Advisor(
        config,
        rig.cache,
        rig.factory,
        rig.clock,
        yahoo_source=lambda session, index, today: FakeYahoo(session, world),
        bbm_source=lambda session, index: FakeBbm(session, world),
        cache_only=True,
    )


def test_the_cockpit_shows_every_league_as_the_brief_and_trades_give_it_from_the_cache(make):
    rig = yahoo_rig(make, espn=FakeScoreboard(mpg=28.0))
    brief = rig.advisor.daily_brief("all", horizon="rest_of_week")
    trades = {lid: rig.advisor.find_trades(lid).data for lid in (A, B)}
    calls, attempts = rig.factory.calls, len(rig.world.attempts)

    env = Advisor.cached(YAHOO, rig.cache, rig.clock).cockpit()

    assert [league["league_id"] for league in env.data["leagues"]] == [A, B]
    assert [league["name"] for league in env.data["leagues"]] == ["Hoops League", "Big Men League"]
    for league in env.data["leagues"]:
        lid = league["league_id"]
        assert league["brief"] == brief.data["leagues"][lid]  # the brief's plan, sits and adds left
        assert league["trades"] == trades[lid]
        assert league["matchup"] == rig.world.matchups[lid] and league["settings"].current_week == 6
        assert league["team"] == {A: "My Team", B: "My Other Team"}[lid]
        assert {f"yahoo:matchup:{lid}", f"yahoo:taken:{lid}", "espn:schedule", "espn:minutes"} <= {
            a.source for a in league["ages"]
        }
        assert all(a.fetched_at == NOW and not a.stale for a in league["ages"])
        assert league["notices"] == []
        assert league["todo"] == service_module.cockpit_todo(lid, league["name"], league["brief"], NOW.date())
    assert env.data["today"] == date(2026, 11, 25) and env.data["projections"] == "yahoo"
    assert env.data["sites"]["yahoo"]["logged_in"] is True
    assert [a.source for a in env.ages] == ["yahoo:leagues"] and env.notices == []
    assert (rig.factory.calls, len(rig.world.attempts)) == (calls, attempts)


def test_the_cache_only_advisor_never_calls_its_session_factory_even_when_everything_is_stale(make):
    config = Config(projections="yahoo", ttl_s=dict.fromkeys(Config().ttl_s, 60))
    rig = yahoo_rig(make, config=config, espn=FakeScoreboard(mpg=28.0, fail_days={date(2026, 11, 29)}))
    rig.advisor.daily_brief("all", horizon="rest_of_week")
    rig.clock.advance(minutes=10)
    calls, attempts = rig.factory.calls, len(rig.world.attempts)

    env = cache_only(rig, config).cockpit()

    assert (rig.factory.calls, len(rig.world.attempts)) == (calls, attempts)
    assert env.ages[0].stale is True
    assert env.notices == [service_module.CACHE_ONLY_NOTICE]
    assert "h2h-advisor refresh" in service_module.CACHE_ONLY_NOTICE
    for league in env.data["leagues"]:
        assert league["brief"]["analysis"] is not None
        # past weeks never change, so history is cached for good; every other source is past its TTL
        fresh = [a.source for a in league["ages"] if not a.stale]
        assert len(league["ages"]) > 10 and fresh == [f"yahoo:history:{league['league_id']}"]
        assert service_module.CACHE_ONLY_NOTICE in league["notices"]
        assert service_module.BUSY_NOTICE not in league["notices"]
    with pytest.raises(service_module.CacheOnly):
        Advisor.cached(config, rig.cache, rig.clock)._session_factory()


def test_the_cockpit_keeps_espn_data_past_its_ttl_as_stale_and_says_why(make):
    ttl = {**Config().ttl_s, "espn_schedule": 60, "espn_minutes": 60}  # only ESPN's data goes stale
    config = Config(projections="yahoo", ttl_s=ttl)
    rig = yahoo_rig(make, config=config, espn=FakeScoreboard(mpg=28.0))
    brief = rig.advisor.daily_brief("all", horizon="rest_of_week")
    rig.clock.advance(minutes=10)

    env = cache_only(rig, config).cockpit()

    for league in env.data["leagues"]:
        assert league["brief"] == brief.data["leagues"][league["league_id"]]  # the old minutes still count
        stale = {a.source for a in league["ages"] if a.stale}
        assert stale == {"espn:schedule", "espn:minutes"}
        assert league["notices"] == [service_module.CACHE_ONLY_NOTICE]


def test_the_cockpit_says_why_when_only_espn_minutes_are_past_their_ttl(make):
    ttl = {**Config().ttl_s, "espn_minutes": 60}  # nothing else goes stale to add the notice
    config = Config(projections="yahoo", ttl_s=ttl)
    rig = yahoo_rig(make, config=config, espn=FakeScoreboard(mpg=28.0))
    rig.advisor.daily_brief("all", horizon="rest_of_week")
    rig.clock.advance(minutes=10)

    env = cache_only(rig, config).cockpit()

    for league in env.data["leagues"]:
        assert {a.source for a in league["ages"] if a.stale} == {"espn:minutes"}
        assert league["notices"] == [service_module.CACHE_ONLY_NOTICE]


def test_the_cockpit_has_no_trade_ideas_when_a_page_they_need_was_never_cached(make):
    world = World(errors={("taken", A): ParseError("players", "the layout changed")})
    rig = make(world)
    rig.advisor.daily_brief([A], horizon="rest_of_week")

    league = cache_only(rig, Config(projections="bbm")).cockpit().data["leagues"][0]

    assert league["brief"]["analysis"] is not None
    assert league["trades"] is None
    assert f"no cached data for yahoo:taken:{A}" in league["notices"]


def test_the_cockpit_of_an_empty_cache_has_no_league_and_names_the_refresh(make):
    rig = make()
    env = cache_only(rig, Config(projections="bbm")).cockpit()
    assert env.data["leagues"] == [] and env.data["todo"] == []
    assert env.notices == [service_module.CACHE_ONLY_NOTICE, "no cached data for yahoo:leagues"]
    assert rig.factory.calls == 0


def test_a_league_that_fails_in_the_cockpit_is_a_notice_of_its_own(make, monkeypatch):
    rig = make()
    rig.advisor.daily_brief("all", horizon="rest_of_week")
    advisor = cache_only(rig, Config(projections="bbm"))
    brief = advisor._brief

    def failing(call, lid, horizon, refresh):
        if lid == B:
            raise RuntimeError("odd cache")
        return brief(call, lid, horizon, refresh)

    monkeypatch.setattr(advisor, "_brief", failing)
    first, second = advisor.cockpit().data["leagues"]
    assert first["brief"] is not None and first["notices"] == []
    assert (second["brief"], second["todo"]) == (None, [])
    assert second["trades"]["proposals"]  # built apart: a failed brief keeps the trade ideas
    assert (second["settings"], second["matchup"]) == (None, None)
    assert second["notices"] == ["Big Men League: odd cache"]


def test_failing_trade_ideas_in_the_cockpit_keep_the_leagues_brief(make, monkeypatch):
    rig = make()
    rig.advisor.daily_brief("all", horizon="rest_of_week")
    advisor = cache_only(rig, Config(projections="bbm"))

    def failing(call, lid, *args):
        raise RuntimeError("odd taken list")

    monkeypatch.setattr(advisor, "_trades", failing)
    for league in advisor.cockpit().data["leagues"]:
        assert league["brief"]["analysis"] is not None and league["matchup"] is not None
        assert league["trades"] is None
        assert league["notices"] == [f"{league['name']}: trade ideas: odd taken list"]


def test_the_cockpit_shows_a_note_and_a_week_build_only_in_the_league_they_apply_to(make):
    rig = make()
    rig.advisor.daily_brief("all", horizon="rest_of_week")
    note = rig.advisor.add_note("keep", WING.name, A, "starter out").data["note"]
    everywhere = rig.advisor.add_note("drop_first", SPARE.name, "all").data["note"]
    build = rig.advisor.set_week_build(A, punt=["TO"], strong=["AST"]).data["week_build"]

    first, second = cache_only(rig, Config(projections="bbm")).cockpit().data["leagues"]

    assert (first["league_id"], second["league_id"]) == (A, B)
    assert first["notes"] == [note, everywhere] and first["week_builds"] == [build]
    assert second["notes"] == [everywhere] and second["week_builds"] == []


def test_the_cockpit_to_do_list_puts_todays_moves_first_and_names_each_league(make, monkeypatch):
    today, fri, sat = date(2026, 11, 25), date(2026, 11, 27), date(2026, 11, 28)
    hot, wing, waiver = HOT.player(), WING.player(), WAIVER.player()
    hurt = replace(SPARE.player(), status="O")

    def move(on, add, drop, **kw):
        return PlannedMove(on, add, drop, [on], {on: "Util"}, [on], 0.1, 1, **kw)

    def plan(*moves):
        return AddPlan(0.4, 4.5, 0.5, 4.8, 2, 1, list(moves))

    sits = SitPlan(
        [Sit(sat, STAR.player(), "G", 0.02, {}, make_on=fri)],
        {sat: [SPARE.player()]},
        "categories", 4.5, 4.6, 0.4, 0.45,
    )  # fmt: skip
    briefs = {
        A: {"potential": plan(move(sat, hot, wing, contested=True)), "sits": sits, "claims": {}},
        B: {
            "potential": plan(
                move(fri, waiver, wing, claim=True, make_on=fri),
                move(sat, hot, hurt, park=True),
                move(today, MEH.player(), wing, if_free=True),
            ),
            "sits": None,
            "claims": {waiver.key: {"waiver_clear": "2026-11-27", "faab": True}},
        },
    }
    rig = make()
    rig.advisor.list_leagues()
    advisor = cache_only(rig, Config(projections="bbm"))
    monkeypatch.setattr(advisor, "_brief", lambda call, lid, horizon, refresh: briefs[lid])
    monkeypatch.setattr(advisor, "_trades", lambda *args: None)

    env = advisor.cockpit()
    todo = env.data["todo"]

    assert [(t.day, t.league, t.kind) for t in todo] == [
        (today, "Big Men League", "claim"),
        (today, "Big Men League", "if_free"),
        (fri, "Hoops League", "sit"),
        (sat, "Hoops League", "add"),
        (sat, "Big Men League", "park"),
    ]
    assert [t.text for t in todo] == [
        "Place a FAB bid for Waiver Guy, dropping Bench Wing when he clears (counts from Fri 2026-11-27)",
        "Add Meh Center if he is still free, dropping Bench Wing (counts from Wed 2026-11-25)",
        "Move Star Guard to the bench before his Sat 2026-11-28 game, and start Spare Guard in the open slot",
        "Add Hot Pickup, dropping Bench Wing (counts from Sat 2026-11-28)",
        "Move Spare Guard (O) to IL and add Hot Pickup, no drop (counts from Sat 2026-11-28)",
    ]
    assert [t.contested for t in todo] == [False, False, False, True, False]
    # a league's own list is by day too: the sit to make Friday before the add made Saturday
    assert [t.kind for t in env.data["leagues"][0]["todo"]] == ["sit", "add"]
    assert {t.league_id for t in todo if t.league == "Hoops League"} == {A}
    plain = service_module.cockpit_todo(A, "Hoops", {"potential": plan(move(fri, waiver, wing, claim=True))}, today)
    assert plain[0].text.startswith("Place a waiver claim for Waiver Guy")
