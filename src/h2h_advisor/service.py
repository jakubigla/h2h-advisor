"""Advisor service: fetch-or-cache over Yahoo and BBM, then analyse.

Every public method returns an ``Envelope`` (data, per-source ages, notices); the MCP
tools wrap them one-to-one. One public call is one "call": it opens at most one
browser session, lazily, the first time something stale must be fetched, and loads
each Yahoo URL at most once (pages are memoised for the call). Failures degrade to
cached data plus a notice; nothing is retried within a call.

``config.projections`` picks where the rest-of-season projections and the schedule
come from, for every call: Yahoo's players pages (taken, available and waivers, in
the Remaining Games view) with the schedule from ESPN's scoreboard, the default, or
Basketball Monster (its ROS and day pages). In Yahoo mode no BBM page is ever loaded: the
Yahoo players are turned into the rows the analysis reads (``_yahoo_ros``).
"""

from __future__ import annotations

import dataclasses
import re
import threading
import types
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Literal, Union, get_args, get_origin, get_type_hints
from zoneinfo import ZoneInfo

from h2h_advisor import notes as notes_store
from h2h_advisor import paths
from h2h_advisor.analysis.build import (
    Build,
    at_risk_strong,
    build_from_config,
    infer_build,
    lineup_weights,
    matchup_result,
    one_win_targets,
    resolve_build,
    with_week_build,
)
from h2h_advisor.analysis.opponent import OpponentAdd, adds_left, adds_per_week, expected_adds, opponent_adds
from h2h_advisor.analysis.outlook import (
    WeekAnalysis,
    WeekContext,
    remaining_days,
)
from h2h_advisor.analysis.outlook import analyze_week as analyze_week_ctx
from h2h_advisor.analysis.projection import (
    INACTIVE_SLOTS,
    OUT_STATUSES,
    lineup_by_day,
    projected_rest,
)
from h2h_advisor.analysis.sits import SitPlan, plan_sits
from h2h_advisor.analysis.streamers import (
    AddPlan,
    IlMove,
    LongTermUpgrade,
    StreamerOption,
    activate_il,
    drop_pool,
    effective_start,
    first_play_day,
    il_slots,
    make_on,
    park_candidates,
    pool_exhausted,
)
from h2h_advisor.analysis.streamers import long_term_upgrades as long_term_upgrades_ctx
from h2h_advisor.analysis.streamers import plan_adds as plan_adds_ctx
from h2h_advisor.analysis.streamers import rank_streamers as rank_streamers_ctx
from h2h_advisor.analysis.trades import MIN_GAIN as MIN_TRADE_GAIN
from h2h_advisor.analysis.trades import Available, Candidate, replacement_levels, send_block
from h2h_advisor.analysis.trades import find_trades as find_trades_ctx
from h2h_advisor.analysis.value import z_values
from h2h_advisor.browser.ratelimit import DailyCapReached
from h2h_advisor.browser.session import (
    BrowserBusy,
    BrowserSession,
    FetchFailed,
    NeedsLogin,
)
from h2h_advisor.cache import Cache
from h2h_advisor.config import Config
from h2h_advisor.identity import PlayerIndex, normalize_name, reconcile_keys
from h2h_advisor.models import (
    NINE_CAT,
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
)
from h2h_advisor.sources.bbm.parsers import BbmPage, BbmRow, OwnStatus
from h2h_advisor.sources.bbm.source import BbmSource, BbmStateError
from h2h_advisor.sources.errors import ParseError
from h2h_advisor.sources.espn import EspnError, EspnSource, RecentMinutes
from h2h_advisor.sources.schedule import Schedule
from h2h_advisor.sources.yahoo.parsers import LeagueRef, TeamMoves
from h2h_advisor.sources.yahoo.source import WAIVERS_LIMIT, YahooSource

# Fantasy days follow the NBA calendar (US Eastern), like BBM's day pages.
NBA_TZ = ZoneInfo("America/New_York")
REFRESH_FLOOR_S = 120
BUSY_NOTICE = "browser busy in another session; showing cached data"
# A cache-only Advisor (the cockpit's) loads no page: what is not fresh is shown as cached.
CACHE_ONLY_NOTICE = (
    "the cockpit shows cached data and loads no pages: for fresher data run /h2h-advisor:refresh in "
    "Claude Code or h2h-advisor refresh in a terminal, or ask Claude for the brief"
)
COCKPIT_TRADES = 10  # trade ideas per league in the cockpit, as find_trades gives by default
# The server cannot know where the plugin is installed, so the path stays a placeholder.
LOGIN_HINT = (
    "run /h2h-advisor:login (or /h2h-advisor:setup), or in a terminal: "
    "uv run --directory <path to the h2h-advisor plugin> h2h-advisor login"
)
BROWSER_SITES = frozenset({"yahoo", "bbm"})
MAX_SCHEDULE_DAYS = 14  # a schedule query loads one BBM day page (or one ESPN scoreboard) per day
# How notices name the projection source of each mode.
SOURCE_NAME = {"bbm": "BBM", "yahoo": "Yahoo"}
SHOWN_UNREAD = 5  # players named in the "could not read Yahoo's projections" notice
# Yahoo mode: a ruled-out player misses the effective start and the 6 days after it.
OUT_WEEK = timedelta(days=6)
BRIEF_STREAMERS = 3
ROTATION_CHECKED = 8  # weakest players looked up for recent minutes
ROTATION_MIN_GAMES = 3  # games a minutes sample needs to count
CLOSE_CATEGORY = 0.1  # |win_prob - 0.5| below this is "within a hair"
# Spec 7.4 "back off and stop": a 403, 429 or 5xx (after the session's one retry)
# stops the site for the rest of the call and, for this long, for later calls.
BACKOFF_COOLDOWN_S = 15 * 60
HISTORY_RETRY_S = 24 * 3600  # a past week that failed is not retried sooner
# BBM injury labels that mean "not playing", as the Yahoo codes the engine knows.
_BBM_STATUS = {"OUT": "O", "INJ": "INJ"}

Horizon = Literal["today", "rest_of_week"]
Outcome = Literal["ok", "parse", "failed", "blocked"]


@dataclass
class SourceAge:
    source: str
    fetched_at: datetime | None
    stale: bool


@dataclass
class Envelope:
    data: Any
    ages: list[SourceAge]
    notices: list[str]


# -- cached JSON -> models ---------------------------------------------------------


def _decode(tp: Any, value: Any) -> Any:
    """Rebuild a value of type ``tp`` from the JSON the cache stored for it."""
    if value is None:
        return None
    origin, args = get_origin(tp), get_args(tp)
    if origin in (Union, types.UnionType):
        return _decode(next(a for a in args if a is not type(None)), value)
    if origin is Literal:
        return value
    if origin is list:
        return [_decode(args[0], v) for v in value]
    if origin is tuple:
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(args[0], v) for v in value)
        return tuple(_decode(a, v) for a, v in zip(args, value, strict=True))
    if origin in (set, frozenset):
        return frozenset(_decode(args[0], v) for v in value)
    if origin is dict:
        return {_decode(args[0], k): _decode(args[1], v) for k, v in value.items()}
    if tp is datetime:
        return datetime.fromisoformat(value)
    if tp is date:
        return date.fromisoformat(value)
    if isinstance(tp, type) and issubclass(tp, Enum):
        return tp(value)
    if dataclasses.is_dataclass(tp):
        hints = get_type_hints(tp)
        return tp(**{f.name: _decode(hints[f.name], value[f.name]) for f in dataclasses.fields(tp) if f.name in value})
    if tp is float:
        return float(value)
    return value


def _as(tp: Any) -> Callable[[Any], Any]:
    return lambda value: _decode(tp, value)


# -- one call ----------------------------------------------------------------------


class _CallSession:
    """What the sources see: opens the browser lazily, memoises Yahoo pages by URL.

    BBM pages are not memoised by URL: the projections pages are stateful
    (postbacks change league, filter and date on the same URL); their parsed
    results are memoised per cache key instead.
    """

    def __init__(
        self,
        open_session: Callable[[], BrowserSession],
        current: Callable[[], BrowserSession | None],
    ) -> None:
        self._open = open_session
        self._current = current
        self._pages: dict[str, Any] = {}

    @property
    def page(self) -> Any:
        """The browser's current page (None before the session opens)."""
        return getattr(self._current(), "page", None)

    def fetch(self, site: str, url: str) -> Any:
        if site == "yahoo" and url in self._pages:
            return self._pages[url]
        result = self._open().fetch(site, url)
        if site == "yahoo":
            self._pages[url] = result
        return result

    def postback(
        self,
        site: str,
        url: str,
        event_target: str,
        select: dict[str, str] | None = None,
    ) -> Any:
        return self._open().postback(site=site, url=url, event_target=event_target, select=select)


@dataclass
class _Call:
    stack: ExitStack
    proxy: _CallSession | None = None
    session: Any = None
    yahoo: Any = None
    bbm: Any = None
    busy: bool = False
    needs_login: dict[str, str] = field(default_factory=dict)  # site -> reason
    capped: set[str] = field(default_factory=set)
    backed_off: set[str] = field(default_factory=set)
    ok_sites: set[str] = field(default_factory=set)
    values: dict[str, Any] = field(default_factory=dict)
    ages: dict[str, SourceAge] = field(default_factory=dict)
    notices: list[str] = field(default_factory=list)

    def notice(self, text: str) -> None:
        if text not in self.notices:
            self.notices.append(text)

    def keep(self, key: str, value: Any, age: SourceAge) -> Any:
        self.values[key] = value
        self.ages[age.source] = age
        return value

    def blocked(self, site: str) -> bool:
        if site in BROWSER_SITES and self.busy:
            return True
        return site in self.needs_login or site in self.capped or site in self.backed_off


@dataclass(frozen=True)
class _Week:
    settings: LeagueSettings
    matchup: Matchup
    ctx: WeekContext
    ros_cats: dict[str, dict[Category, float]]
    ros_games: dict[str, float]  # ROS games remaining (BBM's g, Yahoo's GP*)
    il_moves: list[IlMove] = field(default_factory=list)  # my IL returns and who makes room
    il_skipped: list[IlMove] = field(default_factory=list)  # not worth the drop (or park)
    rotation: dict[str, RecentMinutes] = field(default_factory=dict)  # rotation players by ESPN minutes
    proj_minutes: dict[str, float] = field(default_factory=dict)  # BBM projected minutes per game (none by Yahoo)
    parks: list[RosterEntry] = field(default_factory=list)  # IL-eligible today, for an open IL slot
    il_open: tuple[date, ...] = ()  # the day each open IL slot is free (today, or a return day)
    on_rosters: tuple[Player, ...] = ()  # my and the opponent's roster pages as loaded (before any IL plan)
    # the source's day projections before any IL plan: a drop the plan makes is no projected rest
    projected_days: dict[str, set[date]] | None = None
    # the opponent's activity and modelled adds (`_opponent_model`); None: their moves are unknown
    opponent_activity: OpponentActivity | None = None


@dataclass(frozen=True)
class OpponentActivity:
    """The opponent's profile and the adds the week's analysis assumes they make."""

    moves: int  # season moves
    adds_per_week: float
    adds_used: int | None  # this week; None: not read
    adds_left: int
    adds_complete: bool  # False: adds_used is a lower bound
    expected_adds: int  # k, a ceiling: an add that does not lower our result is not modelled
    adds: list[OpponentAdd]
    # the odds before the model: their roster as it stands (after IL returns), my lineup on that outlook
    matchup_win_prob_as_rostered: float


class Advisor:
    def __init__(
        self,
        config: Config,
        cache: Cache,
        session_factory: Callable[[], AbstractContextManager[BrowserSession]],
        clock: Callable[[], datetime],
        *,
        yahoo_source: Callable[..., YahooSource] = YahooSource,
        bbm_source: Callable[..., BbmSource] = BbmSource,
        espn_source: EspnSource | None = None,
        notes_file: Path | None = None,
        cache_only: bool = False,
    ) -> None:
        """``cache_only``: never load a page nor call ``session_factory`` or ESPN; every
        source is served from the cache, stale when past its TTL (``Advisor.cached``)."""
        self._config = config
        self._notes_file = notes_file  # None: paths.notes_file(), resolved per call
        self._cache = cache
        self._session_factory = session_factory
        self._clock = clock
        self._yahoo_factory = yahoo_source
        self._bbm_factory = bbm_source
        self._espn = espn_source  # None: recent minutes are not checked (but cached ones, cache-only)
        self._cache_only = cache_only
        self._index = PlayerIndex(config.aliases)
        self._lock = threading.RLock()
        self._call: _Call | None = None

    @classmethod
    def cached(
        cls,
        config: Config,
        cache: Cache,
        clock: Callable[[], datetime],
        *,
        notes_file: Path | None = None,
    ) -> Advisor:
        """The cockpit's Advisor: it reads only the cache, the notes and the config. Its
        session factory refuses to open a browser and it has no ESPN source, so nothing it
        does loads a page from any site; what is not fresh is shown stale, with
        ``CACHE_ONLY_NOTICE``."""
        return cls(config, cache, _no_browser, clock, notes_file=notes_file, cache_only=True)

    # -- public: plain data ----------------------------------------------------------

    def list_leagues(self, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            return self._envelope(call, self._leagues(call, refresh))

    def league_settings(self, league: str, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            return self._envelope(call, self._settings(call, lid, refresh))

    def matchup(self, league: str, week: int | None = None, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            return self._envelope(call, self._matchup(call, lid, week, refresh))

    def roster(self, league: str, team: str = "me", refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            return self._envelope(call, self._roster(call, lid, team, refresh))

    def free_agents(
        self,
        league: str,
        limit: int = 50,
        position: str | None = None,
        refresh: bool = False,
    ) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            settings = self._settings(call, lid, refresh)
            fas = None if settings is None else self._free_agents(call, lid, settings, refresh)
            if settings is None or fas is None:
                return self._envelope(call, None)
            if position is not None:
                fas = [f for f in fas if position == "Util" or position in _eligible(f.player)]
            fas = fas[:limit]
            data = {
                "free_agents": fas,
                "claims": _claims(fas, [f.player.key for f in fas], settings),
                "faab": settings.faab,
            }
            return self._envelope(call, data)

    def projections(
        self,
        scope: str,
        day: date | None = None,
        refresh: bool = False,
        league: str | None = None,
    ) -> Envelope:
        """BBM's ROS or day page; in Yahoo mode, one league's Yahoo ROS lines (``league``,
        default the first league), for ``day`` those of players whose team plays then."""
        if scope not in ("day", "ros"):
            raise ValueError(f"scope must be 'day' or 'ros', got {scope!r}")
        with self._calling() as call:
            if not self._yahoo_mode():
                if scope == "ros":
                    return self._envelope(call, self._ros(call, "", refresh))
                return self._envelope(call, self._day(call, day or self._today(), refresh))
            if league is not None:
                lid = self._resolve(call, league)
            else:
                refs = self._leagues(call, refresh)
                if not refs:
                    return self._envelope(call, None)
                lid = refs[0].league_id
            ros = self._ros(call, lid, refresh)
            if ros is None or scope == "ros":
                return self._envelope(call, ros)
            wanted = day or self._today()
            teams = self._espn_schedule(call, [wanted], refresh).get(wanted)
            if teams is None:
                return self._envelope(call, None)
            rows = [r for r in ros.rows if r.games > 0 and r.projection.nba_team in teams]
            return self._envelope(call, replace(ros, rows=rows, game_date=wanted))

    def schedule(self, start: date, end: date, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            span = (end - start).days + 1
            if span < 1:
                raise ValueError(f"end {end.isoformat()} is before start {start.isoformat()}")
            if span > MAX_SCHEDULE_DAYS:
                raise ValueError(
                    f"schedule range is capped at {MAX_SCHEDULE_DAYS} days "
                    f"(one {'ESPN request' if self._yahoo_mode() else 'BBM page load'} per day); asked for {span}"
                )
            days = [start + timedelta(days=i) for i in range(span)]
            schedule = self._schedule(call, days, refresh)
            data = {d: sorted(schedule[d]) for d in days if d in schedule} or None
            return self._envelope(call, data)

    def history(self, league: str) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            current = self._matchup(call, lid, None, False)
            if current is None:
                return self._envelope(call, None)
            settings = self._settings(call, lid, False)
            cats = settings.categories if settings is not None else NINE_CAT
            data = [
                {
                    "week": m.week,
                    "opponent_team_id": m.opponent_team_id,
                    "opponent_name": m.opponent_name,
                    "results": matchup_result(m, cats),
                    "matchup": m,
                }
                for m in self._history(call, lid, current.week)
            ]
            return self._envelope(call, data)

    def _presentation(self) -> dict[str, Any]:
        p = self._config.presentation
        return {
            "format": p.format,
            "theme": p.theme,
            "theme_file": None if p.theme is None else str(paths.theme_file(p.theme)),
        }

    def status(self) -> Envelope:
        limits = self._config.limits
        today = self._clock().astimezone().date()  # the limiter counts local days
        sites: dict[str, dict[str, Any]] = {}
        for site, cap in (
            ("yahoo", limits.yahoo_daily_pages),
            ("bbm", limits.bbm_daily_pages),
        ):
            if site == "bbm" and self._yahoo_mode():
                # nothing here asks for a BBM login, nor counts against BBM's cap
                sites[site] = {"used": False, "reason": 'projections = "yahoo": Basketball Monster is never read'}
                continue
            item = self._cache.get(f"login:{site}")
            sites[site] = {
                "used": True,
                "logged_in": None if item is None else not item.value["needs_login"],
                "login_reason": None if item is None else item.value["reason"],
                "login_checked_at": None if item is None else item.fetched_at,
                "loads_today": self._cache.page_loads(site, today),
                "daily_cap": cap,
                "backed_off_until": self._backoff_until(site),
            }
        by_type: dict[str, dict[str, Any]] = {}
        for key, fetched_at in self._cache.item_ages():
            kind = _item_type(key)
            if kind in ("login", "backoff"):
                continue
            entry = by_type.setdefault(kind, {"items": 0, "newest": fetched_at, "oldest": fetched_at})
            entry["items"] += 1
            entry["newest"] = max(entry["newest"], fetched_at)
            entry["oldest"] = min(entry["oldest"], fetched_at)
        data = {
            "projections": self._config.projections,
            "presentation": self._presentation(),
            "sites": sites,
            "cache": by_type,
            "recent_blocked": self._cache.recent_blocked(10),
        }
        return Envelope(data, [], [])

    # -- public: notes ----------------------------------------------------------------

    def add_note(
        self,
        kind: str,
        player: str,
        league: str = notes_store.ALL_LEAGUES,
        reason: str = "",
        until: date | None = None,
    ) -> Envelope:
        """Remember the user's guidance on a player until `until` (default two weeks)."""
        with self._calling() as call:
            lid = (
                notes_store.ALL_LEAGUES
                if league.strip().casefold() == notes_store.ALL_LEAGUES
                else self._resolve(call, league)
            )
            note = notes_store.add(self._notes_path(), kind, player, lid, reason, self._today(), until)
            return self._envelope(call, {"note": note, "active": self._notes(None)})

    def list_notes(self, league: str | None = None) -> Envelope:
        """Notes that count today, for one league (plus the all-leagues ones) or all."""
        with self._calling() as call:
            lid = None if league is None else self._resolve(call, league)
            return self._envelope(call, {"active": self._notes(lid), "week_builds": self._week_builds(lid)})

    def remove_note(self, note_id: int) -> Envelope:
        """Forget one note or week build by id."""
        with self._calling() as call:
            gone = notes_store.remove(self._notes_path(), note_id)
            if gone is None:
                raise ValueError(f"no note with id {note_id}")
            data = {"removed": gone, "active": self._notes(None), "week_builds": self._week_builds(None)}
            return self._envelope(call, data)

    def set_week_build(
        self,
        league: str,
        punt: list[str],
        strong: list[str],
        reason: str = "",
        until: date | None = None,
        target_cats: int | None = None,
    ) -> Envelope:
        """One matchup's punt and strong categories over the season build, and its target
        (plans ranked by P(at least `target_cats` categories)), until `until`.

        Default `until`: the current matchup's last day (a two-week matchup included).
        Names are checked against the league's scoring categories, the target against
        their number. `target_cats` None keeps the league's active target, so a later
        punt never drops it silently; 0 clears it.
        """
        with self._calling() as call:
            lid = self._resolve(call, league)
            settings = self._settings(call, lid, False)
            last_day = until or (settings.week_end if settings else None)
            if last_day is None:
                raise ValueError("the league's matchup end is unknown right now: give until (YYYY-MM-DD)")
            scored = {c.value for c in (settings.categories if settings else NINE_CAT)}
            names = {key: [n.strip().upper() for n in given] for key, given in (("punt", punt), ("strong", strong))}
            unknown = sorted({n for given in names.values() for n in given} - scored)
            if unknown:
                raise ValueError(
                    f"unknown categories {', '.join(unknown)}; this league scores {', '.join(sorted(scored))}"
                )
            if target_cats is not None and not 0 <= target_cats <= len(scored):
                raise ValueError(
                    f"target_cats must be from 1 to {len(scored)}, the categories this league scores (0 clears it)"
                )
            target = self._week_target(lid) if target_cats is None else (target_cats or None)
            stored = notes_store.set_week_build(
                self._notes_path(),
                lid,
                names["punt"],
                names["strong"],
                reason,
                self._today(),
                last_day,
                target,
            )
            return self._envelope(call, {"week_build": stored, "week_builds": self._week_builds(None)})

    # -- public: analysis -------------------------------------------------------------

    def analyze_week(self, league: str, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            week = self._week(call, lid, "rest_of_week", refresh)
            if week is None:
                return self._envelope(call, None)
            build = self._build_for(call, lid, week)
            sits, sit_reason = plan_sits(week.ctx, build)
            data = {
                **_analysis_data(analyze_week_ctx(week.ctx), build),
                "sits": sits,
                "sit_reason": sit_reason,
                "opponent_activity": week.opponent_activity,
            }
            return self._envelope(call, data)

    def rank_streamers(
        self,
        league: str,
        horizon: Horizon = "rest_of_week",
        max_results: int = 10,
        refresh: bool = False,
    ) -> Envelope:
        _check_horizon(horizon)
        with self._calling() as call:
            lid = self._resolve(call, league)
            week = self._week(call, lid, horizon, refresh)
            fas = None if week is None else self._week_free_agents(call, lid, week, refresh)
            if week is None or fas is None:
                return self._envelope(call, None)
            build = self._build_for(call, lid, week)
            options, reason = self._streamers(lid, week, fas, horizon, build, max_results)
            return self._envelope(call, _streamer_data(options, reason, fas, week.settings, build))

    def plan_adds(self, league: str, refresh: bool = False, target_cats: int | None = None) -> Envelope:
        """Dated add/drop plan for the rest of the week (moves dated today are "do now").

        Without `target_cats`, the league's active week build's target, if it has one.
        """
        with self._calling() as call:
            lid = self._resolve(call, league)
            target_cats = target_cats if target_cats is not None else self._week_target(lid)
            week = self._week(call, lid, "rest_of_week", refresh)
            fas = None if week is None else self._week_free_agents(call, lid, week, refresh)
            if week is None or fas is None:
                return self._envelope(call, None)
            plan = plan_adds_ctx(
                week.ctx,
                fas,
                self._pool(lid, week, fas),
                self._config.drop_margin,
                target_cats=target_cats,
                build=self._build_for(call, lid, week),
                drop_first=self._drop_first(lid, week.ctx.my_roster),
                parks=week.parks,
                il_open=week.il_open,
            )
            plan = _mark_contested(plan, week.ctx)
            claims = _claims(fas, [m.add.key for m in plan.moves], week.settings)
            return self._envelope(call, {"plan": plan, "claims": claims})

    def build(self, league: str, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            settings = self._settings(call, lid, refresh)
            matchup = self._matchup(call, lid, None, refresh)
            mine = self._roster(call, lid, "me", refresh)
            ros = self._ros(call, lid, refresh)
            if settings is None or matchup is None or mine is None or ros is None:
                return self._envelope(call, None)
            ros_cats = _ros_cats(ros, self._to_yahoo((e.player.key for e in mine), ros.rows))
            return self._envelope(call, self._build(call, lid, settings, matchup, mine, ros_cats))

    def long_term_upgrades(self, league: str, max_results: int = 5, refresh: bool = False) -> Envelope:
        with self._calling() as call:
            lid = self._resolve(call, league)
            week = self._week(call, lid, "rest_of_week", refresh)
            fas = None if week is None else self._week_free_agents(call, lid, week, refresh)
            if week is None or fas is None:
                return self._envelope(call, None)
            build = self._build_for(call, lid, week, season_only=True)  # season-long: no week build
            return self._envelope(call, self._upgrades(lid, week, fas, build, max_results))

    def find_trades(
        self,
        league: str,
        give: str | None = None,
        team: str | None = None,
        max_results: int = 10,
        refresh: bool = False,
    ) -> Envelope:
        """1-for-1 trade proposals with the league's other managers (analysis.trades).

        ``give`` is one of my players (a unique part of his name), ``team`` another
        team (its id or a unique part of its name).
        """
        with self._calling() as call:
            lid = self._resolve(call, league)
            return self._envelope(call, self._trades(call, lid, give, team, max_results, refresh))

    def daily_brief(
        self,
        leagues: list[str] | Literal["all"] = "all",
        horizon: Horizon = "today",
        refresh: bool = False,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> Envelope:
        """One browser session for every league, processed one after another.

        ``progress(done, total, league)`` is called after each league.
        """
        _check_horizon(horizon)
        with self._calling() as call:
            if leagues == "all":
                refs = self._leagues(call, refresh)
                if refs is None:
                    return self._envelope(call, None)
                wanted = [r.league_id for r in refs]
            else:
                wanted = list(leagues)
            out: dict[str, Any] = {}
            for done, league in enumerate(wanted, start=1):
                try:
                    lid = self._resolve(call, league)
                    out[lid] = self._brief(call, lid, horizon, refresh)
                except Exception as exc:  # noqa: BLE001 - one league must not sink the brief
                    call.notice(f"{league}: {exc}")
                    out[league] = None
                if progress is not None:
                    progress(done, len(wanted), league)
            return self._envelope(call, {"leagues": out})

    def cockpit(self) -> Envelope:
        """Every league's view for the cockpit, in one call.

        Each league (the league list's order) is one call of its own, so its ages and
        notices are its own: the rest-of-week brief (``daily_brief``'s), the trade ideas
        (``find_trades``' defaults; None when a page they need is missing), the notes and
        week builds that count today, and its to-do list (``cockpit_todo``). ``todo`` is
        every league's, by the day to make each move. The envelope's ages and notices are
        the league list's. Meant for a cache-only Advisor (``Advisor.cached``); on another
        it loads what is stale, as the tools do.
        """
        with self._calling() as call:
            refs = self._leagues(call) or []
            listed = self._envelope(call, None)
        today = self._today()
        leagues = [self._cockpit_league(ref, today) for ref in refs]
        data = {
            "today": today,
            "projections": self._config.projections,
            "sites": self.status().data["sites"],
            "leagues": leagues,
            "todo": sorted((t for league in leagues for t in league["todo"]), key=lambda t: t.day),
        }
        return Envelope(data, listed.ages, listed.notices)

    def _cockpit_league(self, ref: LeagueRef, today: date) -> dict[str, Any]:
        lid = ref.league_id
        with self._calling() as call:
            try:
                brief: dict[str, Any] | None = self._brief(call, lid, "rest_of_week", False)
                # the week and the opponent as the brief read them (memoised in the call)
                settings, matchup = self._settings(call, lid, False), self._matchup(call, lid, None, False)
            except Exception as exc:  # noqa: BLE001 - one league must not sink the cockpit
                call.notice(f"{ref.name}: {exc}")
                brief, settings, matchup = None, None, None
            try:  # apart, so trade ideas that fail keep the brief
                trades = self._trades(call, lid, None, None, COCKPIT_TRADES, False)
            except Exception as exc:  # noqa: BLE001
                call.notice(f"{ref.name}: trade ideas: {exc}")
                trades = None
            return {
                "league_id": lid,
                "name": ref.name,
                "team": ref.team_name,
                "settings": settings,
                "matchup": matchup,
                "brief": brief,
                "trades": trades,
                "notes": self._notes(lid),
                "week_builds": self._week_builds(lid),
                "todo": cockpit_todo(lid, ref.name, brief, today) if brief else [],
                "ages": list(call.ages.values()),
                "notices": list(call.notices),
            }

    # -- call plumbing ---------------------------------------------------------------

    @contextmanager
    def _calling(self) -> Iterator[_Call]:
        with self._lock:
            if self._call is not None:
                yield self._call
                return
            with ExitStack() as stack:
                call = _Call(stack)
                call.proxy = _CallSession(lambda: self._open(call), lambda: call.session)
                self._call = call
                try:
                    yield call
                finally:
                    self._call = None
                    self._record_login(call)

    def _open(self, call: _Call) -> BrowserSession:
        if call.session is None:
            if call.busy:
                raise BrowserBusy()
            try:
                call.session = call.stack.enter_context(self._session_factory())
            except BrowserBusy:
                call.busy = True
                raise
        return call.session

    def _yahoo(self, call: _Call) -> YahooSource:
        if call.yahoo is None:
            call.yahoo = self._yahoo_factory(call.proxy, self._index, self._today)
        return call.yahoo

    def _bbm(self, call: _Call) -> BbmSource:
        if call.bbm is None:
            call.bbm = self._bbm_factory(call.proxy, self._index)
        return call.bbm

    def _yahoo_mode(self) -> bool:
        return self._config.projections == "yahoo"

    def _source_name(self) -> str:
        """The projection source as notices name it: BBM or Yahoo."""
        return SOURCE_NAME[self._config.projections]

    def _to_yahoo(self, yahoo_keys: Iterable[str], rows: Iterable[BbmRow]) -> dict[str, str]:
        """BBM key -> Yahoo key of the ROS rows; none in Yahoo mode, whose rows are
        keyed by Yahoo already (reconciling them would pair distinct Yahoo players)."""
        if self._yahoo_mode():
            return {}
        return _bbm_to_yahoo_keys(yahoo_keys, (r.projection.player_key for r in rows))

    def _record_login(self, call: _Call) -> None:
        now = self._clock()
        for site, reason in call.needs_login.items():
            self._cache.put(f"login:{site}", {"needs_login": True, "reason": reason}, now=now)
        for site in call.ok_sites - set(call.needs_login):
            self._cache.put(f"login:{site}", {"needs_login": False, "reason": None}, now=now)

    @staticmethod
    def _envelope(call: _Call, data: Any) -> Envelope:
        return Envelope(data, list(call.ages.values()), list(call.notices))

    def _today(self) -> date:
        return self._clock().astimezone(NBA_TZ).date()

    def _attempt(self, call: _Call, site: str, label: str, fetch: Callable[[], Any]) -> tuple[Outcome, Any]:
        """Run ``fetch`` with the fallbacks.

        Outcome: "ok"; "parse" (the page changed layout); "failed" (this request
        failed: fetch error, BBM state, a source's ValueError);
        "blocked" (the site cannot be used for the rest of the call: busy browser,
        login needed, daily cap; or a cache-only Advisor, which never fetches).
        """
        if self._cache_only:
            call.notice(CACHE_ONLY_NOTICE)
            return "blocked", None
        if site in BROWSER_SITES and site not in call.backed_off:
            until = self._backoff_until(site)
            if until is not None:
                call.backed_off.add(site)
                call.notice(f"{site} backed off until {until:%H:%M} UTC after a blocking answer; showing cached data")
        if call.blocked(site):
            if site in BROWSER_SITES and call.busy:
                call.notice(BUSY_NOTICE)
            return "blocked", None
        try:
            value = fetch()
        except BrowserBusy:
            call.busy = True
            call.notice(BUSY_NOTICE)
        except NeedsLogin as exc:
            call.needs_login[exc.site] = exc.reason
            call.notice(f"{exc.site} needs login: {LOGIN_HINT}")
        except DailyCapReached as exc:
            call.capped.add(exc.site)
            call.notice(f"daily page-load cap reached for {exc.site} ({exc.cap}); showing cached data")
        except ParseError as exc:
            call.notice(f"could not read the {exc.page} page ({exc.detail}); {label} unavailable")
            return "parse", None
        except FetchFailed as exc:
            if not _backs_off(exc):
                call.notice(f"{label}: {exc}; showing cached data")
                return "failed", None
            call.backed_off.add(exc.site)
            self._cache.put(
                f"backoff:{exc.site}",
                {"status": exc.status_or_reason, "seconds": BACKOFF_COOLDOWN_S},
                now=self._clock(),
            )
            call.notice(
                f"{exc.site} answered {exc.status_or_reason}: backing off for "
                f"{BACKOFF_COOLDOWN_S // 60} min; showing cached data"
            )
        except (BbmStateError, ValueError) as exc:
            call.notice(f"{label}: {exc}; showing cached data")
            return "failed", None
        else:
            if site in BROWSER_SITES:
                call.ok_sites.add(site)
            return "ok", value
        return "blocked", None

    def _backoff_until(self, site: str) -> datetime | None:
        """End of the site's cooldown after a blocking answer, if still running."""
        item = self._cache.get(f"backoff:{site}")
        if item is None:
            return None
        until = item.fetched_at + timedelta(seconds=item.value["seconds"])
        return until if until > self._clock() else None

    def _get(
        self,
        call: _Call,
        key: str,
        ttl: str | None,
        site: str,
        label: str,
        fetch: Callable[[], Any],
        decode: Callable[[Any], Any],
        refresh: bool = False,
        force: bool = False,
    ) -> Any:
        """Fresh cache, else fetch, else cached data with a notice, else None.

        ``ttl`` names an entry of ``config.ttl_s``; None means cached forever.
        ``refresh`` is ignored for an item younger than REFRESH_FLOOR_S. ``force``
        fetches whatever the cache and this call's memo hold (consistency repair).
        A cached fallback is stale when it is past its TTL or the site needs login.
        """
        if key in call.values and not force:
            return call.values[key]
        now = self._clock()
        item = self._cache.get(key)
        fresh = item is not None and (ttl is None or Cache.is_fresh(item, self._config.ttl_s[ttl], now))
        if item is not None and not force:
            young = Cache.is_fresh(item, REFRESH_FLOOR_S, now)
            if (fresh and not refresh) or young:
                return call.keep(key, decode(item.value), SourceAge(label, item.fetched_at, False))
        outcome, value = self._attempt(call, site, label, fetch)
        if outcome == "ok":
            self._cache.put(key, value, now=now)
            return call.keep(key, value, SourceAge(label, now, False))
        if outcome == "parse":
            return call.keep(key, None, SourceAge(label, item.fetched_at if item else None, True))
        if item is None:
            call.notice(f"no cached data for {label}")
            return call.keep(key, None, SourceAge(label, None, True))
        stale = not fresh or site in call.needs_login
        return call.keep(key, decode(item.value), SourceAge(label, item.fetched_at, stale))

    # -- pieces ----------------------------------------------------------------------

    def _leagues(self, call: _Call, refresh: bool = False) -> list[LeagueRef] | None:
        return self._get(
            call, "leagues", "settings", "yahoo", "yahoo:leagues",
            lambda: self._yahoo(call).leagues(), _as(list[LeagueRef]), refresh,
        )  # fmt: skip

    def _resolve(self, call: _Call, league: str) -> str:
        """League id, or a case-insensitive substring of exactly one league's name."""
        wanted = str(league).strip()
        refs = self._leagues(call)
        if refs is None:
            if wanted.isdigit():
                return wanted
            raise ValueError(f"cannot look up league {wanted!r}: the league list is unavailable")
        if any(r.league_id == wanted for r in refs):
            return wanted
        needle = wanted.casefold()
        matches = [r for r in refs if needle and needle in r.name.casefold()]
        if len(matches) == 1:
            return matches[0].league_id
        listing = "; ".join(f"{r.league_id}: {r.name}" for r in refs)
        problem = "matches several leagues" if matches else "matches no league"
        raise ValueError(f"{wanted!r} {problem}; leagues: {listing}")

    def _league_ref(self, call: _Call, lid: str) -> LeagueRef | None:
        refs = self._leagues(call) or []
        return next((r for r in refs if r.league_id == lid), None)

    def _settings(self, call: _Call, lid: str, refresh: bool, force_week: bool = False) -> LeagueSettings | None:
        """Static settings (7 d) with week info from the matchup page (matchup TTL).

        ``force_week`` re-fetches the week info whatever its age (consistency repair).
        """
        static = self._get(
            call, f"settings:{lid}", "settings", "yahoo", f"yahoo:settings:{lid}",
            lambda: self._yahoo(call).settings(lid), _as(LeagueSettings), refresh,
        )  # fmt: skip
        week = self._get(
            call, f"week:{lid}", "matchup", "yahoo", f"yahoo:week:{lid}",
            lambda: self._yahoo(call).week(lid), _as(tuple[int, date, date]), refresh,
            force=force_week,
        )  # fmt: skip
        if static is None or week is None:
            return None
        current, start, end = week
        settings = replace(static, current_week=current, week_start=start, week_end=end)
        if settings.il_unknown:
            call.notice(
                f"{settings.name}: IL-eligible statuses not understood: {', '.join(settings.il_unknown)} "
                "(players with them are never moved to IL in a plan)"
            )
        league_cfg = self._config.leagues.get(lid)
        if league_cfg and league_cfg.max_adds is not None and settings.max_adds_per_week <= 0:
            settings = replace(settings, max_adds_per_week=league_cfg.max_adds)
        return settings

    def _matchup(
        self,
        call: _Call,
        lid: str,
        week: int | None,
        refresh: bool,
        force: bool = False,
    ) -> Matchup | None:
        suffix = "" if week is None else f":{week}"
        return self._get(
            call, f"matchup:{lid}{suffix}", "matchup", "yahoo", f"yahoo:matchup:{lid}{suffix}",
            lambda: self._yahoo(call).matchup(lid, week), _as(Matchup), refresh,
            force=force,
        )  # fmt: skip

    def _opponent_activity(
        self, call: _Call, settings: LeagueSettings, matchup: Matchup, refresh: bool
    ) -> ManagerActivity | None:
        """The opponent's season Moves (league home page) and adds this week (one page of
        its adds); None, with a notice, when the Moves are unknown."""
        lid, team = settings.league_id, matchup.opponent_team_id
        moves = self._get(
            call, f"moves:{lid}", "standings", "yahoo", f"yahoo:moves:{lid}",
            lambda: self._yahoo(call).moves(lid), _as(list[TeamMoves]), refresh,
        )  # fmt: skip
        found = next((m for m in moves or [] if m.team_id == team), None)
        if found is None:
            call.notice(f"{settings.name}: the opponent's moves are unknown, so their adds are not modelled")
            return None
        if found.moves == 0:  # no add this season: their adds page has no rows to read
            return ManagerActivity(team, found.name, 0, 0, True)
        start = settings.week_start.isoformat()
        adds = self._get(
            call, f"adds:{lid}:{team}:{start}", "adds", "yahoo", f"yahoo:adds:{lid}:{team}",
            lambda: self._yahoo(call).adds_since(lid, team, settings.week_start), _as(tuple[int, bool]), refresh,
        )  # fmt: skip
        used, complete = adds if adds is not None else (None, True)
        return ManagerActivity(team, found.name, found.moves, used, complete)

    def _roster(self, call: _Call, lid: str, team: str, refresh: bool) -> list[RosterEntry] | None:
        if team == "me":
            ref = self._league_ref(call, lid)
            if ref is None:
                call.notice(f"my team in league {lid} is unknown: the league list is unavailable")
                return None
            team_id = ref.team_id
        elif team == "opponent":
            current = self._matchup(call, lid, None, refresh)
            if current is None:
                return None
            team_id = current.opponent_team_id
        else:
            team_id = str(team)
        return self._get(
            call, f"roster:{lid}:{team_id}", "roster", "yahoo", f"yahoo:roster:{lid}:{team_id}",
            lambda: self._yahoo(call).roster(lid, team_id), _as(list[RosterEntry]), refresh,
        )  # fmt: skip

    def _ros(self, call: _Call, lid: str, refresh: bool) -> BbmPage | None:
        """The rest-of-season rows: BBM's ROS page (every league's), or in Yahoo mode
        league ``lid``'s Yahoo players as rows (``_yahoo_ros``)."""
        if self._yahoo_mode():
            return self._yahoo_ros(call, lid, refresh)
        return self._get(
            # The key names the cached shape: rows with BBM's Rank and the analysts' tags.
            call, "bbm:ros:tags", "bbm_ros", "bbm", "bbm:ros",
            lambda: self._bbm(call).ros(), _as(BbmPage), refresh,
        )  # fmt: skip

    def _yahoo_ros(self, call: _Call, lid: str, refresh: bool) -> BbmPage | None:
        """League ``lid``'s players with Yahoo's rest-of-season projection, as the rows
        BBM's ROS page gives: the taken list (the z-score pool), then the waivers and
        the available list, scored against that pool.

        Per game is Yahoo's ROS line and games left its ``GP*``. Value and category
        values are the z-scores (``analysis.value``) over the rostered players'
        lines, in the league's categories; a player Yahoo projects no games scores a
        line of zeros. No rank, tags or minutes: Yahoo has none. A player whose
        projection could not be read has no row and is named in a notice, so he is
        neither in the pool nor valued as a player with no games. None without the
        settings or the taken list.
        """
        settings = self._settings(call, lid, refresh)
        taken = self._taken(call, lid, refresh)
        if settings is None or taken is None:
            return None
        listed = self._yahoo_free_agents(call, lid, refresh) or []
        rostered = {r.player.key: r for r in taken}
        entries: dict[str, RosteredPlayer | FreeAgent] = dict(rostered)
        for fa in listed:
            entries.setdefault(fa.player.key, fa)  # a player on both lists is rostered
        unread = [e.player.name for e in entries.values() if not e.projection_read]
        if unread:
            shown = ", ".join(unread[:SHOWN_UNREAD]) + (
                f" and {len(unread) - SHOWN_UNREAD} more" if len(unread) > SHOWN_UNREAD else ""
            )
            call.notice(
                f"{settings.name}: could not read Yahoo's projections for {len(unread)} player(s), left out: {shown}"
            )
        read = {key: e for key, e in entries.items() if e.projection_read}
        lines = {key: e.projection.per_game if e.projection else StatLine() for key, e in read.items()}
        pool = {key: lines[key] for key, e in read.items() if key in rostered and e.projection}
        values = z_values(pool, settings.categories, {k: v for k, v in lines.items() if k not in pool})
        rows = [
            BbmRow(
                Projection(
                    key, e.player.name, e.player.nba_team, lines[key], values[key].value, values[key].cat_values
                ),
                own=_own(e),
                bbm_id=e.player.yahoo_id or "",
                games=e.projection.games if e.projection else 0.0,
                positions=e.player.positions,
                status=e.player.status,
            )
            for key, e in sorted(read.items(), key=lambda item: (-values[item[0]].value, item[0]))  # rank by value
        ]
        return BbmPage(rows, None, "All", None, {})

    def _day(self, call: _Call, day: date, refresh: bool) -> BbmPage | None:
        iso = day.isoformat()
        # ":games": pages cached before BBM's games table was parsed lack it and
        # would read as a day without games, so they are never reused.
        return self._get(
            call, f"bbm:day:{iso}:games", "bbm_day", "bbm", f"bbm:day:{iso}",
            lambda: self._checked_day(call, day), _as(BbmPage), refresh,
        )  # fmt: skip

    def _checked_day(self, call: _Call, day: date) -> BbmPage:
        """Load a day page; a future page whose games table lacks a team that has
        projected games is unreadable. Today's (and earlier) may legitimately lack
        games already started, so it is kept and the schedule is completed from
        its player rows (``_day_pages``)."""
        page = self._bbm(call).day(day)
        if page.uncovered_teams and day > self._today():
            raise ParseError(
                "bbm",
                f"games table lacks games for {', '.join(page.uncovered_teams)}, which have projected games",
            )
        return page

    def _day_pages(self, call: _Call, days: list[date], refresh: bool) -> dict[date, BbmPage]:
        """The BBM day page of each day that has one (others get a notice)."""
        pages: dict[date, BbmPage] = {}
        for d in days:
            page = self._day(call, d, refresh)
            if page is None:
                call.notice(f"BBM day page for {d.isoformat()} unavailable: no games or projections known for that day")
            else:
                pages[d] = page
                if page.uncovered_teams:
                    call.notice(f"BBM games table may omit games already started ({', '.join(page.uncovered_teams)})")
        return pages

    def _schedule(self, call: _Call, days: list[date], refresh: bool) -> Schedule:
        """Teams playing on each of ``days`` that has a BBM day page, from its games;
        in Yahoo mode, on each day ESPN's scoreboard gives."""
        if self._yahoo_mode():
            return self._espn_schedule(call, days, refresh)
        return _schedule_of(self._day_pages(call, days, refresh))

    def _espn_schedule(self, call: _Call, days: list[date], refresh: bool) -> Schedule:
        """Teams playing on each of ``days`` from ESPN's scoreboard, one GET per day,
        each day cached for the ``espn_schedule`` TTL and loaded once per call.

        A day ESPN cannot give is its cached teams when there are any (stale), else it
        is left out, with a notice: an unknown day, never a day without games.
        """
        if self._espn is None and not self._cache_only:
            call.notice("ESPN is not available here: the NBA schedule is unknown")
            return {}
        # day -> (teams, None when unknown; fetched at; stale), for every day of the call
        memo: dict[date, tuple[frozenset[str] | None, datetime | None, bool]] = call.values.setdefault(
            "espn:schedule", {}
        )
        now = self._clock()
        ttl = self._config.ttl_s["espn_schedule"]
        for day in days:
            if day in memo:
                continue
            key = f"espn_schedule:{day.isoformat()}"
            item = self._cache.get(key)
            fresh = item is not None and Cache.is_fresh(item, ttl, now)
            if item is not None and ((fresh and not refresh) or Cache.is_fresh(item, REFRESH_FLOOR_S, now)):
                memo[day] = (frozenset(item.value), item.fetched_at, False)
                continue
            if self._espn is None:  # cache-only: the day as cached, stale; never cached, unknown
                call.notice(CACHE_ONLY_NOTICE)
                memo[day] = (None, None, True) if item is None else (frozenset(item.value), item.fetched_at, True)
                continue
            try:
                teams = self._espn.teams_playing(day)
            except EspnError as exc:
                if item is None:
                    call.notice(f"ESPN schedule for {day.isoformat()} unavailable ({exc}): no games known for that day")
                    memo[day] = (None, None, True)
                else:
                    call.notice(f"ESPN schedule for {day.isoformat()} unavailable ({exc}); showing cached data")
                    memo[day] = (frozenset(item.value), item.fetched_at, True)
                continue
            self._cache.put(key, sorted(teams), now=now)
            memo[day] = (teams, now, False)
        if memo:
            times = [t for _, t, _ in memo.values() if t is not None]
            stale = any(s for _, _, s in memo.values())
            call.ages["espn:schedule"] = SourceAge("espn:schedule", min(times, default=None), stale)
        return {d: teams for d in days if (teams := memo[d][0]) is not None}

    def _waivers(self, call: _Call, lid: str, refresh: bool) -> list[FreeAgent] | None:
        # The key names the cached shape: a list of FreeAgent with Yahoo's projection.
        return self._get(
            call, f"waivers_proj:{lid}", "free_agents", "yahoo", f"yahoo:waivers:{lid}",
            lambda: self._yahoo(call).waivers(lid), _as(list[FreeAgent]), refresh,
        )  # fmt: skip

    def _bbm_league_id(self, call: _Call, lid: str, settings: LeagueSettings, refresh: bool) -> str | None:
        """Configured BBM league id, else the one-to-one name match (with a notice)."""
        league_cfg = self._config.leagues.get(lid)
        if league_cfg and league_cfg.bbm_league_id is not None:
            return league_cfg.bbm_league_id
        ros = self._ros(call, lid, refresh)
        options = ros.league_options if ros is not None else {}
        names = {r.league_id: r.name for r in self._leagues(call) or []}
        names.setdefault(lid, settings.name)
        taken = {
            c.bbm_league_id for other, c in self._config.leagues.items() if other != lid and c.bbm_league_id is not None
        }
        free_options = {v: t for v, t in options.items() if v not in taken}
        bbm_id = match_bbm_leagues(names, free_options).get(lid)
        if bbm_id is None:
            # "<option value> = <name>": the value is what goes in the config.
            by_name = sorted(options.items(), key=lambda o: o[1])
            listing = "; ".join(f"{v} = {t}" for v, t in by_name) or "none loaded"
            call.notice(f"set bbm_league_id for {settings.name} in config (BBM leagues: {listing})")
        else:
            call.notice(f"matched {settings.name} ↔ BBM {options[bbm_id]}")
        return bbm_id

    def _taken(self, call: _Call, lid: str, refresh: bool) -> list[RosteredPlayer] | None:
        # The key names the cached shape: a list of RosteredPlayer (player, team and
        # Yahoo's projection).
        return self._get(
            call, f"rostered_proj:{lid}", "free_agents", "yahoo", f"yahoo:taken:{lid}",
            lambda: self._yahoo(call).taken(lid), _as(list[RosteredPlayer]), refresh,
        )  # fmt: skip

    def _free_agents(self, call: _Call, lid: str, settings: LeagueSettings, refresh: bool) -> list[FreeAgent] | None:
        """Who is free is Yahoo's call: every BBM player (rest-of-season page) who is
        not on a Yahoo roster, with Yahoo's waivers list for who must be claimed.

        BBM's own league view only follows Yahoo when someone syncs it there by hand,
        so it is the fallback (with a notice) when Yahoo's list of rostered players
        cannot be read; Yahoo's players pages when BBM has nothing either. In Yahoo
        mode those pages are the list, with no BBM page loaded.
        """
        if self._yahoo_mode():
            return self._yahoo_free_agents(call, lid, refresh)
        taken = self._taken(call, lid, refresh)
        if taken is not None:
            ros = self._ros(call, lid, refresh)
            if ros is not None:
                rows = self._not_taken(ros.rows, [r.player for r in taken])
                return self._merge_bbm_free_agents(call, lid, settings, rows, refresh)
        else:
            call.notice(
                f"{settings.name}: Yahoo's list of rostered players is unavailable; "
                "who is free comes from Basketball Monster, which can lag behind Yahoo"
            )
        bbm_id = self._bbm_league_id(call, lid, settings, refresh)
        if bbm_id is not None:
            page = self._get(
                call, f"bbm:league:{bbm_id}", "free_agents", "bbm", f"bbm:league:{bbm_id}",
                lambda: self._bbm(call).league_view(bbm_id), _as(BbmPage), refresh,
            )  # fmt: skip
            if page is not None:
                rows = [r for r in page.rows if r.own in ("free_agent", "waivers")]
                return self._merge_bbm_free_agents(call, lid, settings, rows, refresh)
        return self._yahoo_free_agents(call, lid, refresh)

    def _yahoo_free_agents(self, call: _Call, lid: str, refresh: bool) -> list[FreeAgent] | None:
        """Yahoo's available players (the top 50 by Yahoo's rank), with anyone on the
        waivers list it does not reach; None when the available list is unavailable."""
        fas = self._get(  # key: a list of FreeAgent with Yahoo's projection
            call, f"free_agents_proj:{lid}", "free_agents", "yahoo", f"yahoo:free_agents:{lid}",
            lambda: self._yahoo(call).free_agents(lid, limit=50), _as(list[FreeAgent]), refresh,
        )  # fmt: skip
        if fas is None:
            return None
        merged = {f.player.key: f for f in fas}
        for w in self._waivers(call, lid, refresh) or []:
            merged.setdefault(w.player.key, w)
        return list(merged.values())

    def _week_free_agents(self, call: _Call, lid: str, week: _Week, refresh: bool) -> list[FreeAgent] | None:
        """The free agents, less anyone on my or the opponent's roster page: the pages are
        fresher than the cached list of who is taken (an add made since is no free agent,
        nor a stream to add again)."""
        return self._free_agents_off(call, lid, week.settings, week.on_rosters, refresh)

    def _free_agents_off(
        self, call: _Call, lid: str, settings: LeagueSettings, on_rosters: Iterable[Player], refresh: bool
    ) -> list[FreeAgent] | None:
        fas = self._free_agents(call, lid, settings, refresh)
        if fas is None:
            return None
        # the pages as loaded, not week.ctx: the IL plan has taken out who it drops, and
        # he is still on the roster. BBM-keyed free agents match short Yahoo names too.
        keys = {p.key for p in on_rosters}
        rostered = keys | set(reconcile_keys(keys, (f.player.key for f in fas)).values())
        stale = [f.player.name for f in fas if f.player.key in rostered]
        if stale:
            call.notice(
                f"{settings.name}: {len(stale)} cached free agent(s) now on a roster left out "
                f"({', '.join(sorted(stale))}); refresh=true reloads the list"
            )
        return [f for f in fas if f.player.key not in rostered]

    def _not_taken(self, rows: list[BbmRow], taken: list[Player]) -> list[BbmRow]:
        """BBM rows of players on no Yahoo roster.

        Yahoo's shortened names are reconciled to BBM's; a rostered player still
        unmatched is looked up by name alone, so one BBM lists on another NBA team
        (a trade Yahoo or BBM has not caught up with) is not shown as free.
        """
        by_key = {p.key: p for p in taken}
        mapped = reconcile_keys(by_key, (r.projection.player_key for r in rows))
        gone = set(mapped.values())
        rest = {k: p for k, p in by_key.items() if k not in mapped}
        return [
            r
            for r in rows
            if r.projection.player_key not in gone
            and self._index.match(r.projection.name, r.projection.nba_team, rest) is None
        ]

    def _merge_bbm_free_agents(
        self,
        call: _Call,
        lid: str,
        settings: LeagueSettings,
        rows: list[BbmRow],
        refresh: bool,
    ) -> list[FreeAgent]:
        """BBM rows of available players, with Yahoo's waivers list as authority.

        Every player on Yahoo's waivers page is on waivers with Yahoo's date, whatever
        BBM's Own column says. BBM's column lags: a BBM waiver player missing from a
        complete Yahoo list has cleared and is a free agent; only when the list may be
        cut off (WAIVERS_LIMIT players) or did not load does he stay undated.
        Yahoo's player (positions, injury status) wins; the key stays BBM's so
        projections line up. Otherwise the injury status comes from BBM.
        """
        waivers = self._waivers(call, lid, refresh)
        yahoo_waivers = {f.player.key: f for f in waivers or []}
        complete = waivers is not None and len(waivers) < WAIVERS_LIMIT
        # Yahoo's shortened names ("N. Alexander-Walker") against BBM's full ones
        yahoo_by_bbm_key = {
            bbm: yahoo_waivers[yahoo]
            for yahoo, bbm in reconcile_keys(yahoo_waivers, (r.projection.player_key for r in rows)).items()
        }
        reserved = {f.player.key for f in yahoo_by_bbm_key.values()}
        matched: set[str] = set()
        out: list[FreeAgent] = []
        undated: list[str] = []
        for row in rows:
            p = row.projection
            player = Player(p.player_key, p.name, p.nba_team, row.positions, _status(row.status))
            found = yahoo_by_bbm_key.get(p.player_key)
            if found is None:
                # name-only fallback: never a waiver player another row already took
                # or that the reconciled map assigns to another BBM row
                found = self._index.match(
                    p.name,
                    p.nba_team,
                    {k: f for k, f in yahoo_waivers.items() if k not in matched and k not in reserved},
                )
            if found is not None:
                matched.add(found.player.key)
                out.append(
                    FreeAgent(
                        replace(found.player, key=player.key),
                        on_waivers=True,
                        waiver_clear=found.waiver_clear,
                    )
                )
            elif row.own == "waivers" and not complete:
                undated.append(p.name)
                out.append(FreeAgent(player, on_waivers=True, waiver_clear=None))
            else:
                out.append(FreeAgent(player, on_waivers=False))
        out += [f for key, f in yahoo_waivers.items() if key not in matched]
        if undated and waivers is not None:
            call.notice(
                f"{settings.name}: no Yahoo waiver date for {', '.join(undated)}; left out of adds until it is known"
            )
        return out

    def _history(self, call: _Call, lid: str, current_week: int) -> list[Matchup]:
        """Weeks 1..current-1, loaded week by week and cached forever once fetched.

        A week that fails to load or parse is negatively cached for
        HISTORY_RETRY_S (not retried each call); the age is stale while any week
        is missing.
        """
        memo = f"history:{lid}"
        if memo in call.values:
            return call.values[memo]
        label = f"yahoo:history:{lid}"
        found: dict[int, Matchup] = {}
        newest: datetime | None = None
        missing = False
        for week in range(1, current_week):
            item = self._cache.get(f"history:{lid}:{week}")
            if item is not None:
                found[week] = _decode(Matchup, item.value)
                newest = item.fetched_at if newest is None else max(newest, item.fetched_at)
                continue
            now = self._clock()
            failed = self._cache.get(f"history_failed:{lid}:{week}")
            if failed is not None and Cache.is_fresh(failed, HISTORY_RETRY_S, now):
                missing = True
                continue
            outcome, fetched = self._attempt(
                call, "yahoo", f"{label}:{week}",
                lambda week=week: self._yahoo(call).history(lid, [week]),
            )  # fmt: skip
            if outcome == "ok":
                (m,) = fetched
                self._cache.put(f"history:{lid}:{week}", m, now=now)
                found[week] = m
                newest = now
                continue
            missing = True
            if outcome in ("parse", "failed"):
                self._cache.put(f"history_failed:{lid}:{week}", {"week": week}, now=now)
                call.notice(f"week {week} history unavailable; retried after 24 h")
        history = [found[w] for w in sorted(found)]
        return call.keep(memo, history, SourceAge(label, newest, missing))

    # -- analysis inputs -------------------------------------------------------------

    def _week(self, call: _Call, lid: str, horizon: Horizon, refresh: bool) -> _Week | None:
        """WeekContext from settings, matchup, rosters, BBM day pages and ROS.

        The day pages of all remaining days give the schedule (the teams in each
        page's games); a day whose page is unavailable has no schedule, with a
        notice. Projections come from the pages from the effective start (only the
        first of them for horizon "today"). A player gets an active day when his day
        row has g >= 1; on a day without projections the schedule decides, unless
        every loaded row of his says g = 0 and every day from the effective start
        has a page: then he keeps only the days before the effective start (never
        loaded, already locked in), where the schedule decides. A ruled-out
        player (Yahoo O, INJ, SUSP, NA) gets only loaded days with g >= 1: never a day
        without a page, nor a locked day before the effective start. Per-game
        stats are the mean of his playing days' rows, else his ROS per-game line.

        Yahoo mode has no day pages: ESPN's scoreboard gives the schedule, per-game
        stats are his Yahoo ROS line, and his active days are his team's game days,
        but for one Yahoo projects no games left (only the locked days before the
        effective start) and a ruled-out one (no day through the effective start's
        week; a later day of a longer matchup stays to the schedule).

        The week info and the matchup are cached separately: if their weeks differ
        (a Sunday boundary), both are re-fetched once whatever their age (the matchup
        page is memoised per call, so this costs at most the team page); still
        different, the week cannot be analysed.
        """
        settings = self._settings(call, lid, refresh)
        matchup = self._matchup(call, lid, None, refresh)
        if settings is None or matchup is None:
            return None
        if settings.current_week != matchup.week:
            settings = self._settings(call, lid, refresh, force_week=True)
            matchup = self._matchup(call, lid, None, refresh, force=True)
            if settings is None or matchup is None or settings.current_week != matchup.week:
                week_info = settings.current_week if settings else "unknown"
                shown = matchup.week if matchup else "unknown"
                call.notice(
                    f"league {lid}: week info (week {week_info}) and matchup "
                    f"(week {shown}) disagree; week analysis unavailable"
                )
                return None
        mine = self._roster(call, lid, "me", refresh)
        opp = self._roster(call, lid, matchup.opponent_team_id, refresh)
        ros = self._ros(call, lid, refresh)
        if mine is None or opp is None or ros is None:
            return None

        today = self._today()
        probe = WeekContext(settings, matchup, mine, opp, {}, {}, {}, {}, today)
        days = remaining_days(probe)
        start = effective_start(settings, today)
        yahoo = self._yahoo_mode()
        # Every remaining day's page gives the schedule (today's too, even when
        # lineups take effect tomorrow); only some also give projections. Yahoo mode
        # has no day pages: ESPN gives the schedule and the ROS line every day.
        pages = {} if yahoo else self._day_pages(call, days, refresh)
        schedule = self._espn_schedule(call, days, refresh) if yahoo else _schedule_of(pages)
        if days and not schedule:
            missing = "ESPN schedule" if yahoo else "BBM day page"
            call.notice(f"league {lid}: no {missing} available; week analysis unavailable")
            return None
        probe = replace(probe, schedule=schedule)
        to_load = [d for d in days if d >= start]
        if horizon == "today":
            # the day the streamers are scored on: past a day without NBA games
            first = first_play_day(schedule, to_load)
            to_load = [first] if first is not None else []
        # BBM rows are keyed in Yahoo's key space for the rostered players, so the
        # rest of the build (per game, active days, values, ROS cats) stays keyed by
        # Yahoo's player.key even when Yahoo shortens a first name.
        bbm_rows = [*ros.rows, *(r for d in to_load if d in pages for r in pages[d].rows)]
        to_yahoo = self._to_yahoo([e.player.key for e in [*mine, *opp]], bbm_rows)
        rows_by_day: dict[date, dict[str, Any]] = {
            d: _rows_by_key(pages[d].rows, to_yahoo) for d in to_load if d in pages
        }

        # Days from the effective start without a page (horizon "today", failures):
        # there the schedule still decides, even for a player g = 0 on loaded days.
        unloaded_ahead = [d for d in days if d >= start and d not in rows_by_day]
        ros_rows = _rows_by_key(ros.rows, to_yahoo)
        keys = set(ros_rows).union(*(rows.keys() for rows in rows_by_day.values()))
        per_game: dict[str, StatLine] = {}
        values: dict[str, float] = {}
        active: dict[str, set[date]] = {}
        for key in keys:
            playing = [rows[key] for rows in rows_by_day.values() if key in rows and rows[key].games >= 1]
            if playing:
                total = StatLine()
                for row in playing:
                    total = total + row.projection.per_game
                per_game[key] = total.scale(1 / len(playing))
            elif key in ros_rows:
                per_game[key] = ros_rows[key].projection.per_game
            listed = [rows[key] for rows in rows_by_day.values() if key in rows]
            no_games = yahoo and key in ros_rows and ros_rows[key].games <= 0  # Yahoo: GP* 0
            if no_games or (listed and not playing and not unloaded_ahead):
                # projected not to play on any loaded day (or, by Yahoo, any game
                # left): only the locked days before the effective start (never
                # loaded) stay to the schedule
                active[key] = {d for d in days if d < start}
            else:
                active[key] = {
                    d for d in days
                    if d not in rows_by_day
                    or (key in rows_by_day[d] and rows_by_day[d][key].games >= 1)
                }  # fmt: skip
            ros_row = ros_rows.get(key)
            if ros_row is not None and ros_row.projection.value is not None:
                values[key] = ros_row.projection.value

        # Yahoo's out status (O, INJ, SUSP, NA) is his next game, not the matchup: a
        # ruled-out player plays the days a loaded BBM day page lists him with a game,
        # and no other day, since on a day without a page only the schedule would speak
        # for him, and a locked day before the effective start is the game he is out of.
        # Yahoo mode has no day pages: he is out through the effective start's week
        # (OUT_WEEK), and a later day of a longer matchup stays to the schedule.
        back = start + OUT_WEEK
        for entry in [*mine, *opp]:
            key = entry.player.key
            if entry.player.status in OUT_STATUSES and key in active:
                active[key] = {d for d in active[key] if (d > back if yahoo else d in rows_by_day)}

        # A drop-first note says the player is useless: the user will not start him,
        # so from the effective start his games count for nothing, as is or when an
        # add takes his place (only locked days before the start keep theirs).
        for key in self._drop_first(lid, mine):
            active[key] = {d for d in active.get(key, set(days)) if d < start}

        unknown = [e.player.name for e in [*mine, *opp] if e.player.key not in per_game]
        if unknown:
            call.notice(f"{settings.name}: no {self._source_name()} projection for {', '.join(unknown)}")
        ctx = replace(
            probe,
            per_game=per_game,
            values=values,
            ros_values=dict(values),
            active_days=active,
        )
        ros_games = {key: row.games for key, row in ros_rows.items()}
        ros_cats = _ros_cats(ros, to_yahoo)
        # Who is a throwaway depends on the build: BBM's overall value counts punted
        # categories, so a shot-blocker without points looks cheaper than he is and a
        # scorer on a punt-PTS team looks dearer. Drops are ranked on build value.
        punt = self._build(call, lid, settings, matchup, mine, ros_cats, season_only=True).punt
        ctx = replace(ctx, ros_values=_build_ros(values, ros_cats, punt))
        # An IL-slot player with a game left (BBM's day pages, for a ruled-out one) is
        # coming back: count him (and the drop).
        never_drop = self._protected(lid)
        proj_minutes = {
            key: row.projection.minutes for key, row in ros_rows.items() if row.projection.minutes is not None
        }
        rotation = self._rotation(call, ctx, mine, never_drop, proj_minutes, refresh)
        keep = frozenset(rotation)
        projected_days = ctx.active_days
        with_il, il_moves = activate_il(ctx, "mine", never_drop, keep)
        il_skipped: list[IlMove] = []
        if il_moves and (analyze_week_ctx(with_il).matchup_win_prob < analyze_week_ctx(ctx).matchup_win_prob):
            # the dropped player is worth more this week than the returning one adds
            il_skipped, il_moves, with_il = il_moves, [], ctx
        ctx = with_il
        ctx, opp_il = activate_il(ctx, "opponent")
        on_rosters = tuple(e.player for e in (*mine, *opp))
        rostered = ctx  # the opponent as rostered: the as-rostered odds are shown beside the adjusted
        released = frozenset(m.released.key for m in opp_il)  # an IL return already drops them
        ctx, activity = self._opponent_model(call, lid, ctx, on_rosters, released, refresh)
        # Who starts when more players have a game than there are slots follows what can
        # still move this week (a conceded punt, a won or lost category barely counts) and,
        # in a one-win league, only the categories that make the majority.
        build = self._build(call, lid, settings, matchup, ctx.my_roster, ros_cats)
        outlook = analyze_week_ctx(ctx)
        weights = lineup_weights(build, outlook.categories, outlook.objective)
        ctx = replace(ctx, my_values=_build_values(ctx.values, ros_cats, weights))
        # An IL slot left open takes a player IL-eligible today, so an add needs no drop:
        # an empty slot from the effective start, one a returning player frees (and nobody
        # is parked in) only from his return day, while he still holds it before then.
        start = effective_start(settings, ctx.today)
        in_il = sum(1 for e in ctx.my_roster if e.slot in INACTIVE_SLOTS)
        empty = max(0, il_slots(settings) - in_il - len(il_moves))
        il_open = tuple(sorted([start] * empty + [m.on or start for m in il_moves if not m.parked]))
        # nobody the IL returns already moved (back, parked or dropped) is parked again
        settled = {m.activated.key for m in il_moves} | {m.released.key for m in il_moves}
        parks = [e for e in park_candidates(ctx.my_roster, settings, len(il_open)) if e.player.key not in settled]
        if activity is not None:
            # the odds as they were before the model: my lineup chosen on the as-rostered outlook
            before = analyze_week_ctx(rostered)
            values = _build_values(
                rostered.values, ros_cats, lineup_weights(build, before.categories, before.objective)
            )
            as_rostered = analyze_week_ctx(replace(rostered, my_values=values)).matchup_win_prob
            activity = replace(activity, matchup_win_prob_as_rostered=as_rostered)
        return _Week(
            settings,
            matchup,
            ctx,
            ros_cats,
            ros_games,
            il_moves,
            il_skipped,
            rotation,
            proj_minutes,
            parks,
            il_open,
            on_rosters,
            projected_days,
            activity,
        )

    def _opponent_model(
        self,
        call: _Call,
        lid: str,
        ctx: WeekContext,
        on_rosters: tuple[Player, ...],
        released: frozenset[str],
        refresh: bool,
    ) -> tuple[WeekContext, OpponentActivity | None]:
        """`ctx` with the opponent's expected adds made from the free agents, and their profile
        (its as-rostered odds still to fill); `ctx` as it is when their moves are unknown."""
        settings = ctx.settings
        activity = self._opponent_activity(call, settings, ctx.matchup, refresh)
        if activity is None:
            return ctx, None
        k = expected_adds(ctx, activity.moves, activity.adds_this_week)
        adds: list[OpponentAdd] = []
        if k > 0:
            fas = self._free_agents_off(call, lid, settings, on_rosters, refresh)
            if fas is None:
                call.notice(f"{settings.name}: no free agents read, so the opponent's adds are not modelled")
            else:
                ctx, adds = opponent_adds(ctx, fas, k, released)
        profile = OpponentActivity(
            moves=activity.moves,
            adds_per_week=adds_per_week(activity.moves, settings, ctx.today),
            adds_used=activity.adds_this_week,
            adds_left=adds_left(settings, activity.adds_this_week),
            adds_complete=activity.adds_complete,
            expected_adds=k,
            adds=adds,
            matchup_win_prob_as_rostered=0.0,
        )
        return ctx, profile

    def _rotation(
        self,
        call: _Call,
        ctx: WeekContext,
        roster: list[RosterEntry],
        never_drop: set[str],
        proj_minutes: dict[str, float],
        refresh: bool,
    ) -> dict[str, RecentMinutes]:
        """Players among my weakest by ROS value playing well above their baseline minutes.

        A rest-of-season projection lags a role change: a player it rates a throwaway can
        be playing 25 minutes a night. A player counts as a rotation player when his last
        games average at least `rotation_mpg` and exceed his baseline by
        `rotation_gain_mpg`. The baseline is BBM's projected minutes (``proj_minutes``),
        or in Yahoo mode, which projects no minutes, his season minutes per game from
        the same ESPN game log. Baseline unknown: minutes alone decide, the cautious way.
        Only the few players that could be offered as a drop are looked up; results are
        cached per player. Fail-soft: an unreachable ESPN leaves the check out with a
        notice and never stops the brief.
        """
        if self._espn is None and not self._cache_only:
            return {}
        weakest = sorted(
            (
                e.player
                for e in roster
                if e.slot not in INACTIVE_SLOTS
                and e.player.status not in OUT_STATUSES
                and normalize_name(e.player.name) not in never_drop
            ),
            key=lambda p: (ctx.ros_values.get(p.key, float("-inf")), p.key),
        )[:ROTATION_CHECKED]
        now = self._clock()
        ttl = self._config.ttl_s["espn_minutes"]
        found: dict[str, RecentMinutes] = {}
        fetched_at: list[datetime] = []
        todo: list[Player] = []
        old_cached = False  # cache-only: an entry past its TTL was used
        for player in weakest:
            # The key names the cached shape: recent minutes with the season mean, which
            # Yahoo mode measures them against (an entry without it would keep everyone).
            item = self._cache.get(f"espn_min_season:{player.key}")
            if item is not None and (
                (Cache.is_fresh(item, ttl, now) and not refresh) or Cache.is_fresh(item, REFRESH_FLOOR_S, now)
            ):
                found[player.key] = _decode(RecentMinutes, item.value)
                fetched_at.append(item.fetched_at)
            elif self._espn is not None:
                todo.append(player)
            elif item is not None:  # cache-only: an old entry beats none; a missing one claims nothing
                found[player.key] = _decode(RecentMinutes, item.value)
                fetched_at.append(item.fetched_at)
                old_cached = True
        failed: list[str] = []
        if todo:
            with ThreadPoolExecutor(max_workers=4) as pool:
                outcomes = list(pool.map(lambda p: self._minutes_of(p), todo))
            for player, outcome in zip(todo, outcomes, strict=True):
                if isinstance(outcome, EspnError):
                    failed.append(player.name)
                    old = self._cache.get(f"espn_min_season:{player.key}")
                    if old is not None:  # stale beats nothing
                        found[player.key] = _decode(RecentMinutes, old.value)
                        fetched_at.append(old.fetched_at)
                    continue
                self._cache.put(f"espn_min_season:{player.key}", outcome, now=now)
                found[player.key] = outcome
                fetched_at.append(now)
        if failed:
            call.notice("ESPN game logs unavailable for " + ", ".join(failed) + ": recent minutes not checked for them")
        if old_cached:
            call.notice(CACHE_ONLY_NOTICE)
        if fetched_at:
            call.ages["espn:minutes"] = SourceAge("espn:minutes", min(fetched_at), bool(failed) or old_cached)
        floor, gain = self._config.rotation_mpg, self._config.rotation_gain_mpg
        baseline = (
            {key: m.season_mpg for key, m in found.items() if m.season_mpg is not None}
            if self._yahoo_mode()
            else proj_minutes
        )
        return {
            key: m
            for key, m in found.items()
            if m.games >= ROTATION_MIN_GAMES
            and m.mpg >= floor
            and (key not in baseline or m.mpg - baseline[key] >= gain)
        }

    def _minutes_of(self, player: Player) -> RecentMinutes | EspnError:
        """Recent minutes of one player (athlete ids cached for good); never raises."""
        assert self._espn is not None
        try:
            id_key = f"espn_id:{player.key}"
            cached = self._cache.get(id_key)
            athlete = cached.value.get("id") if cached is not None else None
            if athlete is None:
                athlete = self._espn.athlete_id(player.name, player.nba_team)
                if athlete is None:
                    return RecentMinutes(0, 0.0, [], None)  # not found: no rotation claim
                self._cache.put(id_key, {"id": athlete}, now=self._clock())
            return self._espn.recent_minutes(athlete) or RecentMinutes(0, 0.0, [], None)
        except EspnError as exc:
            return exc

    def _build(
        self,
        call: _Call,
        lid: str,
        settings: LeagueSettings,
        matchup: Matchup,
        mine: list[RosterEntry],
        ros_cats: dict[str, dict[Category, float]],
        *,
        season_only: bool = False,
    ) -> Build:
        """The build this matchup is played for: the season's, under an active week build.

        `season_only` leaves the week build out: rest-of-season values (drop ranking,
        long-term upgrades, trades) outlast the matchup, so they follow the season build.
        """
        history = self._history(call, lid, matchup.week)
        roster_cats = {c: sum(ros_cats.get(e.player.key, {}).get(c, 0.0) for e in mine) for c in NINE_CAT}
        inferred = infer_build(roster_cats, [matchup_result(m, settings.categories) for m in history])
        league_cfg = self._config.leagues.get(lid)
        season = resolve_build(build_from_config(league_cfg.build if league_cfg else None), inferred)
        week = None if season_only else next(iter(self._week_builds(lid)), None)
        if week is None:
            return season
        return with_week_build(
            season,
            frozenset(Category(c) for c in week.punt),
            frozenset(Category(c) for c in week.strong),
        )

    def _build_for(self, call: _Call, lid: str, week: _Week, *, season_only: bool = False) -> Build:
        return self._build(
            call, lid, week.settings, week.matchup, week.ctx.my_roster, week.ros_cats, season_only=season_only
        )

    def _pool(self, lid: str, week: _Week, fas: list[FreeAgent], positional: bool = True) -> list[RosterEntry]:
        league_cfg = self._config.leagues.get(lid)
        # a player an IL return already moves out (dropped, or parked) is no stream's price
        released = {m.released.key for m in week.il_moves}
        return drop_pool(
            [e for e in week.ctx.my_roster if e.player.key not in released],
            week.ctx.ros_values,
            fas,
            never_drop=self._protected(lid),
            margin=self._config.drop_margin,
            stream_slots=league_cfg.stream_slots if league_cfg else None,
            keep=frozenset(week.rotation),
            drop_first=self._drop_first(lid, week.ctx.my_roster),
            positional=positional,
        )

    # -- notes: the user's short-lived guidance ---------------------------------------

    def _notes_path(self) -> Path:
        return self._notes_file or paths.notes_file()

    def _notes(self, lid: str | None = None) -> list[notes_store.Note]:
        """Notes that count today; an unreadable file is a notice, never a failed brief."""
        try:
            return notes_store.active(self._notes_path(), self._today(), lid)
        except ValueError as exc:
            self._notes_unreadable(exc)
            return []

    def _week_target(self, lid: str) -> int | None:
        """The league's active week build's target_cats: what every plan of the matchup ranks by."""
        return next((b.target_cats for b in self._week_builds(lid)), None)

    def _week_builds(self, lid: str | None = None) -> list[notes_store.WeekBuild]:
        """Week builds that count today, one league's or all; unreadable: a notice."""
        try:
            return notes_store.active_week_builds(self._notes_path(), self._today(), lid)
        except ValueError as exc:
            self._notes_unreadable(exc)
            return []

    def _notes_unreadable(self, exc: ValueError) -> None:
        if self._call is not None:
            self._call.notice(f"notes ignored: {exc}")

    def _protected(self, lid: str) -> set[str]:
        """Names never offered as a drop: config `never_drop` plus "keep" notes.

        A "drop_first" note on the same name wins: it is the user's latest word.
        """
        active = self._notes(lid)
        keep = {n.name_key for n in active if n.kind == "keep"}
        dropping = {n.name_key for n in active if n.kind == "drop_first"}
        return (self._config.never_drop_for(lid) | keep) - dropping

    def _held_back(self, lid: str, week: _Week, drops: list[RosterEntry]) -> list[tuple[str, str]]:
        """Each active roster player outside `drops`, with why no stream may drop him: the
        first that holds of an IL move (the returning player, the one dropped to make room for
        him, or the one parked in IL in his place), keep note, never-drop (config), minutes, out, park, else worth more (above the
        pool's fallback). IL-slot players are no drop's price and are left out."""
        notes = {n.name_key for n in self._notes(lid) if n.kind == "keep"}
        config = self._config.never_drop_for(lid)
        returning = {m.activated.key for m in week.il_moves}
        # a release is dropped for the return, or parked in IL in the returner's place (no drop)
        room = {m.released.key: m.activated.name for m in week.il_moves if not m.parked}
        parks_for = {m.released.key: m.activated.name for m in week.il_moves if m.parked}
        parked = {e.player.key for e in week.parks}
        skip = {e.player.key for e in drops}
        held = []
        for e in week.ctx.my_roster:
            if e.slot in INACTIVE_SLOTS or e.player.key in skip:
                continue
            name = normalize_name(e.player.name)
            why = (
                "back from IL" if e.player.key in returning
                else f"makes room for {room[e.player.key]} from IL" if e.player.key in room
                else f"moves to IL for {parks_for[e.player.key]}" if e.player.key in parks_for
                else "keep note" if name in notes
                else "never-drop" if name in config
                else "minutes" if e.player.key in week.rotation
                else "out" if e.player.status in OUT_STATUSES
                else "IL park" if e.player.key in parked
                else "worth more"
            )  # fmt: skip
            held.append((e.player.name, why))
        return held

    def _drop_first(self, lid: str, roster: list[RosterEntry]) -> frozenset[str]:
        """Player keys on `roster` the user said to drop first."""
        names = {n.name_key for n in self._notes(lid) if n.kind == "drop_first"}
        return frozenset(e.player.key for e in roster if normalize_name(e.player.name) in names)

    def _streamers(
        self,
        lid: str,
        week: _Week,
        fas: list[FreeAgent],
        horizon: Horizon,
        build: Build,
        max_results: int,
    ) -> tuple[list[StreamerOption], str | None]:
        options, reason = rank_streamers_ctx(
            week.ctx,
            fas,
            self._pool(lid, week, fas),
            horizon,
            build,
            light_day_max_games=self._config.light_day_max_games,
            max_results=max_results,
            margin=self._config.drop_margin,
            parks=week.parks,
            il_open=week.il_open,
        )
        # a follow-up is never their modelled add (`_best_follow_up`): only the first add can be contested
        modelled = _modelled_keys(week.ctx)
        return [replace(o, contested=o.add.key in modelled) for o in options], reason

    def _trades(
        self,
        call: _Call,
        lid: str,
        give: str | None,
        team: str | None,
        max_results: int,
        refresh: bool,
    ) -> dict[str, Any] | None:
        ref = self._league_ref(call, lid)
        if ref is None:
            call.notice(f"my team in league {lid} is unknown: the league list is unavailable")
            return None
        settings = self._settings(call, lid, refresh)
        matchup = self._matchup(call, lid, None, refresh)
        mine = self._roster(call, lid, "me", refresh)
        rostered = self._taken(call, lid, refresh)
        ros = self._ros(call, lid, refresh)
        if settings is None or matchup is None or mine is None or rostered is None or ros is None:
            return None
        # The taken list holds every rostered player; my team comes from my roster page,
        # which is fresher (an add made since is mine, not a free agent; a player traded
        # to me since is mine alone, not his old team's too).
        on_mine = {e.player.key for e in mine}
        rostered = [r for r in rostered if r.team_id != ref.team_id and r.player.key not in on_mine] + [
            RosteredPlayer(e.player, ref.team_id, ref.team_name) for e in mine
        ]
        to_yahoo = self._to_yahoo([r.player.key for r in rostered], ros.rows)
        rows = _rows_by_key(ros.rows, to_yahoo)
        build = self._build(call, lid, settings, matchup, mine, _ros_cats(ros, to_yahoo), season_only=True)
        players, unmatched = _trade_candidates(rostered, rows)
        source = self._source_name()
        if unmatched:
            shown = ", ".join(unmatched[:5]) + (f" and {len(unmatched) - 5} more" if len(unmatched) > 5 else "")
            call.notice(
                f"{settings.name}: no {source} projection for {len(unmatched)} rostered players, left out: {shown}"
            )
        my_players = [p for p in players if p.team_id == ref.team_id]
        names = self._protected(lid)
        protected = frozenset(p.player.key for p in my_players if normalize_name(p.player.name) in names)
        sent = None if give is None else _pick_player(give, my_players, source)
        team_id = None if team is None else _pick_team(team, [p for p in players if p.team_id != ref.team_id])
        # The free-agent pool sets each position's replacement level: a center the waiver
        # wire is full of is worth less in a trade than a guard nobody free can match. A
        # free agent with no games left (out for the season) replaces nobody.
        pool = [
            Available(positions=r.positions, cats=dict(r.projection.cat_values))
            for r in self._not_taken(ros.rows, [r.player for r in rostered])
            if r.projection.cat_values and r.games != 0
        ]
        if not pool:
            call.notice(
                f"{settings.name}: no free agents with {source} numbers, so trade gains are raw build value, "
                "not measured against what the waiver wire offers at each position"
            )
        proposals = find_trades_ctx(
            players,
            ref.team_id,
            build.punt,
            protected,
            give=None if sent is None else sent.player.key,
            team=team_id,
            max_results=max_results,
            waiver_rank=len(rostered),
            free_agents=pool,
        )
        blocked = None if sent is None else send_block(sent, protected, len(rostered))
        return {
            "name": settings.name,
            "my_team": ref.team_name,
            "build": {"punt": sorted(c.value for c in build.punt), "source": build.source},
            # + 0.0 turns round's -0.0 into 0.0
            "replacement": {pos: round(v, 2) + 0.0 for pos, v in replacement_levels(pool, build.punt).items()},
            "proposals": proposals,
            "reason": None if proposals else _no_trades_reason(sent is not None, team_id is not None, blocked, source),
        }

    def _upgrades(
        self,
        lid: str,
        week: _Week,
        fas: list[FreeAgent],
        build: Build,
        max_results: int,
    ) -> list[LongTermUpgrade]:
        upgrades = long_term_upgrades_ctx(
            week.ctx,
            fas,
            self._pool(lid, week, fas, positional=False),  # #49 left upgrades' pool as it was
            week.ros_cats,
            build,
            margin=self._config.drop_margin,
            max_results=max_results,
            ros_games=week.ros_games,
        )
        modelled = _modelled_keys(week.ctx)
        return [replace(u, contested=u.add.key in modelled) for u in upgrades]

    def _brief(self, call: _Call, lid: str, horizon: Horizon, refresh: bool) -> dict[str, Any]:
        empty = {"analysis": None, "streamers": [], "streamer_reason": None,
                 "upgrades": [], "claims": {}, "facts": [], "potential": None,
                 "sits": None, "sit_reason": None}  # fmt: skip
        # The status block always uses the whole week's day pages (shared by every
        # league, one load per date per call); the horizon only shapes streamers.
        week = self._week(call, lid, "rest_of_week", refresh)
        if week is None:
            return empty
        build = self._build_for(call, lid, week)
        analysis = analyze_week_ctx(week.ctx)
        sits, sit_reason = plan_sits(week.ctx, build)
        brief = {
            **empty,
            "name": week.settings.name,
            "analysis": _analysis_data(analysis, build),
            "facts": self._facts(call, lid, week, analysis),
            "sits": sits,
            "sit_reason": sit_reason,
            "opponent_activity": week.opponent_activity,
        }
        fas = self._week_free_agents(call, lid, week, refresh)
        if fas is not None:
            options, reason = self._streamers(lid, week, fas, horizon, build, BRIEF_STREAMERS)
            upgrades = self._upgrades(lid, week, fas, self._build_for(call, lid, week, season_only=True), 5)
            pool = self._pool(lid, week, fas)
            drop_first = self._drop_first(lid, week.ctx.my_roster)
            # the user's own drop_first pick (a park too) is their decision, not an exhausted pool;
            # a park (IL-eligible today, an IL slot open) is no drop: an add takes his place for free
            parked = {e.player.key for e in week.parks}
            drops = [e for e in pool if e.player.key not in parked]
            if not any(e.player.key in drop_first for e in pool) and pool_exhausted(
                drops, week.ctx.ros_values, fas, self._config.drop_margin
            ):
                held = "; ".join(f"{name} ({why})" for name, why in self._held_back(lid, week, drops))
                brief["facts"].append(
                    f"Only {', '.join(e.player.name for e in drops)} can be dropped, worth more than a free "
                    f"agent at his position. Held back: {held}. A drop_first note on a player the user calls "
                    "droppable opens the streams"
                )
            plan = brief["potential"] = _mark_contested(
                plan_adds_ctx(
                    week.ctx,
                    fas,
                    pool,
                    self._config.drop_margin,
                    target_cats=self._week_target(lid),
                    build=build,
                    drop_first=drop_first,
                    parks=week.parks,
                    il_open=week.il_open,
                ),
                week.ctx,
            )
            brief["facts"].extend(_contest_facts(week, plan))
            if sits is not None and plan.moves:
                brief["facts"].append("Sits are scored on the roster as it is, without the planned adds")
            adds = [*_option_adds(options), *(u.add.key for u in upgrades), *(m.add.key for m in plan.moves)]
            brief.update(
                streamers=options,
                streamer_reason=reason,
                upgrades=upgrades,
                claims=_claims(fas, adds, week.settings),
            )
        return brief

    def _facts(self, call: _Call, lid: str, week: _Week, analysis: WeekAnalysis) -> list[str]:
        ctx, settings, matchup = week.ctx, week.settings, week.matchup
        facts: list[str] = []
        start = effective_start(settings, ctx.today)
        # a day absent from the schedule has no BBM page: unknown, not "0 games"
        games = [(d, len(ctx.schedule[d]) // 2) for d in analysis.days_left if d >= start and d in ctx.schedule]
        light = [(d, n) for d, n in games if 0 < n <= self._config.light_day_max_games]
        if light:
            facts.append(
                "Light days left: " + ", ".join(f"{d.isoformat()} ({n} game{'' if n == 1 else 's'})" for d, n in light)
            )
        idle = [d for d, n in games if n == 0]
        if idle:
            facts.append("No NBA games: " + ", ".join(d.isoformat() for d in idle))
        close = [o for o in analysis.categories if abs(o.win_prob - 0.5) < CLOSE_CATEGORY]
        if close:
            facts.append("Close categories: " + ", ".join(f"{o.category.value} ({o.win_prob:.0%})" for o in close))
        # a drop_first note empties the player's days by the user's word, not the source's
        noted = self._drop_first(lid, ctx.my_roster)
        for label, roster in (
            ("me", [e for e in ctx.my_roster if e.player.key not in noted]),
            ("opponent", ctx.opp_roster),
        ):
            # read before the IL plan: a player it drops on a return day is not resting after it
            sitting = projected_rest(
                roster, ctx.schedule, [d for d in analysis.days_left if d >= start], week.projected_days
            )
            if sitting:
                facts.append(
                    f"Projected to sit though their team plays ({self._source_name()}), {label}: "
                    + ", ".join(f"{p.name} ({', '.join(d.strftime('%a') for d in days)})" for p, days in sitting)
                )
        if week.rotation:
            yahoo = self._yahoo_mode()
            by_key = {e.player.key: e.player for e in ctx.my_roster}
            games = [d for d in analysis.days_left if d >= start]
            parts = []
            for key, m in week.rotation.items():
                player = by_key[key]
                days = [
                    d.strftime("%a")
                    for d in games
                    if player.nba_team in ctx.schedule.get(d, frozenset())
                    and d in (ctx.active_days or {}).get(key, set(games))
                ]
                baseline, label = (m.season_mpg, "this season") if yahoo else (week.proj_minutes.get(key), "projected")
                against = f" vs {baseline:.0f} {label}" if baseline is not None else ""
                plays = f", plays {', '.join(days)}" if days else ", no game left this week"
                parts.append(f"{player.name} {m.mpg:.0f} mpg{against}{plays}")
            why = (
                "playing more minutes in their last games than over the season"
                if yahoo
                else "playing more than Basketball Monster projects"
            )
            facts.append(f"Kept off the drop list, {why} (ESPN, last games): " + "; ".join(parts))
        for m in week.il_skipped:
            room = f"moving {_with_status(m.released)} to IL" if m.parked else f"dropping {m.released.name}"
            facts.append(
                f"{_with_status(m.activated, 'healthy')} could leave IL, but {room} costs more this "
                "week than he adds: kept in IL, not counted"
            )
        for m in week.il_moves:
            # a later return day is when the move is made: made today, the room's games before it are lost
            later = m.on is not None and m.on > start
            then = " then" if later else ""
            room = (
                f"{_with_status(m.released)} moved to IL in his place{then} (IL-eligible today): no drop"
                if m.parked
                else f"{m.released.name} dropped{then} (weakest ROS{'; he plays until then' if later else ''})"
            )
            when = ""
            if later and m.on is not None and make_on(settings, m.on) != m.on:
                # a move counts from the next day: made on the game day, it misses his game
                act = make_on(settings, m.on)
                when = f" for {m.on:%a} {m.on.isoformat()}, his first game back (make the move on {act:%a}),"
            elif later and m.on is not None:
                when = f" on {m.on:%a} {m.on.isoformat()}, his first game back,"
            facts.append(
                f"Assumes {_with_status(m.activated, 'healthy')} is moved out of IL{when} and {room}: he "
                "counts in every projection here; if he does not play, the outlook is lower"
            )
        if week.parks:
            names = ", ".join(_with_status(e.player) for e in week.parks)
            n = len(week.il_open)
            slots = "IL slot" if n == 1 else f"{n} IL slots"
            first = week.il_open[0]
            when = ""
            if first > effective_start(week.settings, ctx.today):
                act = make_on(week.settings, first)
                # where a move counts from tomorrow, the park is made the day before the slot frees
                when = f" from {first.isoformat()}" + (f" (make the move on {act:%a})" if act != first else "")
            who = "him" if len(week.parks) == 1 else "one of them"
            facts.append(
                f"Open {slots}{when}: {names} IL-eligible today - move {who} there and add without "
                "dropping anyone (the plan counts it as a park; his games from then on count for nothing)"
            )
        today = self._today()
        noted = [_week_build_text(b, today) for b in self._week_builds(lid)]
        noted += [_note_text(n, ctx.my_roster, today) for n in self._notes(lid)]
        if noted:
            facts.append("Your notes (the engine follows them): " + "; ".join(noted))
        mine = _usable_games(ctx, ctx.my_roster, ctx.active_days)
        theirs = _usable_games(ctx, ctx.opp_roster, ctx.active_days)
        facts.append(f"Usable games left: me {mine}, opponent {theirs} ({mine - theirs:+d})")
        met = [m for m in self._history(call, lid, matchup.week)
               if m.opponent_team_id == matchup.opponent_team_id]  # fmt: skip
        if met:
            won = [
                c for c in settings.categories
                if 2 * sum(1 for m in met if matchup_result(m, (c,))[c] < 0) > len(met)
            ]  # fmt: skip
            if won:
                facts.append(
                    f"{matchup.opponent_name} won {', '.join(c.value for c in won)} "
                    f"in most of your {len(met)} past meeting(s)"
                )
        return facts


# -- helpers -------------------------------------------------------------------------


class CacheOnly(RuntimeError):
    """A cache-only Advisor was asked for a browser session."""


def _no_browser() -> AbstractContextManager[BrowserSession]:
    """The cache-only Advisor's session factory: it never opens a browser."""
    raise CacheOnly("the cockpit reads only the cache and never opens a browser")


@dataclass(frozen=True)
class TodoItem:
    """One move of the cockpit's to-do list, dated as the skills date it."""

    day: date  # the day to make it: `make_on` (today for a claim, placed now)
    on: date  # the first day it counts
    league_id: str
    league: str
    kind: Literal["add", "claim", "if_free", "park", "sit"]
    text: str
    contested: bool = False  # the opponent is modelled to add him too: make it first


def cockpit_todo(lid: str, league: str, brief: dict[str, Any], today: date) -> list[TodoItem]:
    """A league's to-do list from its brief: the plan's moves (a claim placed today, the
    rest on `make_on`) and the sits (on `make_on`), by the day to make them."""
    items: list[TodoItem] = []
    plan: AddPlan | None = brief.get("potential")
    claims = brief.get("claims") or {}
    for m in plan.moves if plan else []:
        counts = f"counts from {m.on:%a} {m.on.isoformat()}"
        day = m.make_on or m.on
        kind: Literal["add", "claim", "if_free", "park"]
        if m.claim:
            bid = "a FAB bid" if claims.get(m.add.key, {}).get("faab") else "a waiver claim"
            kind, day = "claim", today
            text = f"Place {bid} for {_with_status(m.add)}, dropping {m.drop.name} when he clears ({counts})"
        elif m.if_free:
            kind = "if_free"
            text = f"Add {_with_status(m.add)} if he is still free, dropping {m.drop.name} ({counts})"
        elif m.park:
            kind = "park"
            text = f"Move {_with_status(m.drop)} to IL and add {_with_status(m.add)}, no drop ({counts})"
        else:
            kind = "add"
            text = f"Add {_with_status(m.add)}, dropping {m.drop.name} ({counts})"
        items.append(TodoItem(day, m.on, lid, league, kind, text, m.contested))
    sits: SitPlan | None = brief.get("sits")
    for s in sits.moves if sits else []:
        starts = sits.starts.get(s.on, [])
        instead = f", and start {', '.join(p.name for p in starts)} in the open slot" if starts else ""
        text = f"Move {s.player.name} to the bench before his {s.on:%a} {s.on.isoformat()} game{instead}"
        items.append(TodoItem(s.make_on or s.on, s.on, lid, league, "sit", text))
    return sorted(items, key=lambda t: t.day)


def _check_horizon(horizon: str) -> None:
    if horizon not in ("today", "rest_of_week"):
        raise ValueError(f"horizon must be 'today' or 'rest_of_week', got {horizon!r}")


def _backs_off(exc: FetchFailed) -> bool:
    status = exc.status_or_reason
    return isinstance(status, int) and (status in (403, 429) or status >= 500)


def _item_type(key: str) -> str:
    parts = key.split(":")
    return ":".join(parts[:2]) if parts[0] == "bbm" else parts[0]


def _eligible(player: Player) -> set[str]:
    positions = set(player.positions)
    if positions & {"PG", "SG"}:
        positions.add("G")
    if positions & {"SF", "PF"}:
        positions.add("F")
    return positions


_ORDINAL = re.compile(r"^_?\d+\.\s*")
_SITE_SUFFIX = re.compile(r"\s*\(yahoo!?\)$", re.IGNORECASE)
_ELLIPSIS = ("…", "...")


def _bbm_league_text(text: str) -> tuple[str, bool]:
    """A BBM league option as (casefolded name, truncated?).

    Options read ``_<n>. <name> (Yahoo!)``. In the fixtures no name is cut short
    (the longest, 29 characters, is shown whole), so the only sign of truncation
    we trust is a trailing ellipsis.
    """
    name = _SITE_SUFFIX.sub("", _ORDINAL.sub("", " ".join(text.split()), count=1))
    truncated = name.endswith(_ELLIPSIS)
    for mark in _ELLIPSIS:
        name = name.removesuffix(mark)
    return " ".join(name.split()).casefold(), truncated


def match_bbm_leagues(names: dict[str, str], options: dict[str, str]) -> dict[str, str]:
    """Yahoo league id -> BBM option value, one-to-one.

    An option matches a Yahoo league on equal names (casefold, whitespace
    normalised), or as a prefix only when the option text is truncated. A league
    with several candidate options, or an option claimed by several leagues, is
    left unmatched.
    """
    candidates: dict[str, list[str]] = {}
    for lid, name in names.items():
        target = " ".join(name.split()).casefold()
        found = []
        for value, text in options.items():
            short, truncated = _bbm_league_text(text)
            if short and (short == target or (truncated and target.startswith(short))):
                found.append(value)
        candidates[lid] = found
    claims: dict[str, int] = {}
    for found in candidates.values():
        for value in found:
            claims[value] = claims.get(value, 0) + 1
    return {lid: found[0] for lid, found in candidates.items() if len(found) == 1 and claims[found[0]] == 1}


def _own(entry: RosteredPlayer | FreeAgent) -> OwnStatus | None:
    """A Yahoo player's availability as a row's ``own``: None for a rostered one."""
    if isinstance(entry, RosteredPlayer):
        return None
    return "waivers" if entry.on_waivers else "free_agent"


def _status(bbm_status: str | None) -> str | None:
    """A BBM injury label as Player.status (OUT -> O, INJ -> INJ, others as shown)."""
    if bbm_status is None:
        return None
    return _BBM_STATUS.get(bbm_status, bbm_status)


def _bbm_to_yahoo_keys(yahoo_keys: Iterable[str], bbm_keys: Iterable[str]) -> dict[str, str]:
    """BBM key -> Yahoo key for players Yahoo names differently (exact matches omitted)."""
    return {bbm: yahoo for yahoo, bbm in reconcile_keys(yahoo_keys, bbm_keys).items() if yahoo != bbm}


def _trade_candidates(rostered: list[RosteredPlayer], rows: dict[str, BbmRow]) -> tuple[list[Candidate], list[str]]:
    """Rostered players with BBM numbers, and the names of those without. A row
    without BBM's Rank is ranked by Value among the rows."""
    by_value = sorted(rows, key=lambda k: (-(rows[k].projection.value or float("-inf")), k))
    value_rank = {k: i for i, k in enumerate(by_value, start=1)}
    players: list[Candidate] = []
    unmatched: list[str] = []
    for r in rostered:
        row = rows.get(r.player.key)
        if row is None or row.projection.value is None or not row.projection.cat_values:
            unmatched.append(r.player.name)
            continue
        players.append(
            Candidate(
                player=r.player,
                team_id=r.team_id,
                team_name=r.team_name,
                rank=row.rank if row.rank is not None else value_rank[r.player.key],
                value=row.projection.value,
                cats=dict(row.projection.cat_values),
                games=row.games,
                status=r.player.status or row.status,
                tags=row.tags,
            )
        )
    return players, unmatched


def _pick_player(wanted: str, players: list[Candidate], source: str = "BBM") -> Candidate:
    """The one player whose name contains ``wanted`` (case-insensitive)."""
    needle = normalize_name(wanted)
    matches = [p for p in players if needle and needle in normalize_name(p.player.name)]
    if len(matches) == 1:
        return matches[0]
    listing = ", ".join(sorted(p.player.name for p in players))
    problem = "matches several of your players" if matches else "matches none of your players"
    raise ValueError(f"{wanted!r} {problem}; your players with {source} numbers: {listing}")


def _pick_team(wanted: str, players: list[Candidate]) -> str:
    """The id of the one other team whose id is ``wanted`` or whose name contains it."""
    teams = {p.team_id: p.team_name for p in players}
    if wanted in teams:
        return wanted
    needle = wanted.strip().casefold()
    matches = [tid for tid, name in teams.items() if needle and needle in name.casefold()]
    if len(matches) == 1:
        return matches[0]
    listing = "; ".join(f"{tid}: {name}" for tid, name in sorted(teams.items()))
    problem = "matches several teams" if matches else "matches no other team"
    raise ValueError(f"{wanted!r} {problem}; teams: {listing}")


def _no_trades_reason(give: bool, team: bool, blocked: str | None, source: str = "BBM") -> str:
    """Why ``find_trades`` has nothing: the named player's own block, else every rule."""
    if blocked is not None:
        return f"none qualify: {blocked}"
    scope = " for that player" if give else ""
    scope += " with that team" if team else ""
    return (
        f"none qualify{scope}: no 1-for-1 swap passes every rule: the same {source} band (rank, value and "
        f"games left), a gain for your build of at least {MIN_TRADE_GAIN} per game, neither player at "
        "waiver level, no protected player of yours (never_drop or a keep note) sent, no Buy Low or Must Add "
        "player of yours sent, no Sell High or Droppable player received, no player received with no games left"
    )


def _rows_by_key(rows: Iterable[BbmRow], to_yahoo: dict[str, str]) -> dict[str, BbmRow]:
    return {to_yahoo.get(r.projection.player_key, r.projection.player_key): r for r in rows}


def _ros_cats(ros: BbmPage, to_yahoo: dict[str, str] | None = None) -> dict[str, dict[Category, float]]:
    return {
        key: dict(row.projection.cat_values)
        for key, row in _rows_by_key(ros.rows, to_yahoo or {}).items()
        if row.projection.cat_values
    }


def _with_status(player: Player, default: str | None = None) -> str:
    """ "Paul Reed (O)"; without a status, the default in brackets, or the bare name."""
    status = player.status or default
    return f"{player.name} ({status})" if status else player.name


def _note_text(note: notes_store.Note, roster: list[RosterEntry], today: date) -> str:
    action = "keep" if note.kind == "keep" else "drop first"
    on_roster = any(normalize_name(e.player.name) == note.name_key for e in roster)
    ends = "ends today" if note.until == today else f"until {note.until.isoformat()}"
    parts = [ends, *([note.reason] if note.reason else [])]
    if not on_roster:
        parts.append("not on your roster")
    return f"#{note.id} {action} {note.player} ({', '.join(parts)})"


def _week_build_text(build: notes_store.WeekBuild, today: date) -> str:
    lists = [f"{label} {', '.join(cats)}" for label, cats in (("punt", build.punt), ("strong", build.strong)) if cats]
    if build.target_cats is not None:
        lists.append(f"plans ranked by the chance of {build.target_cats}+ categories")
    ends = "ends today" if build.until == today else f"until {build.until.isoformat()}"
    parts = [ends, *([build.reason] if build.reason else [])]
    return f"#{build.id} week build: {'; '.join(lists)} ({', '.join(parts)})"


def _build_ros(
    values: dict[str, float],
    ros_cats: dict[str, dict[Category, float]],
    punt: frozenset[Category],
) -> dict[str, float]:
    """Rest-of-season value for this build: the mean of a player's category values (BBM's,
    or Yahoo mode's z-scores) over the categories not punted (the plain value is the mean
    over all of them, so the scale, and `drop_margin`, stay the same). No category
    values: his plain value.
    """
    out: dict[str, float] = {}
    for key, value in values.items():
        cats = {c: v for c, v in ros_cats.get(key, {}).items() if c not in punt}
        out[key] = sum(cats.values()) / len(cats) if cats else value
    return out


def _build_values(
    values: dict[str, float],
    ros_cats: dict[str, dict[Category, float]],
    weights: dict[Category, float],
) -> dict[str, float]:
    """Lineup value per player: his category values (BBM's, or Yahoo mode's z-scores)
    weighted by `lineup_weights` (what can still move this week, by the league objective).

    A player without category values keeps his plain overall value.
    """
    return {
        key: sum(weights.get(c, 0.0) * v for c, v in ros_cats[key].items()) if key in ros_cats else value
        for key, value in values.items()
    }


def _schedule_of(pages: dict[date, BbmPage]) -> Schedule:
    """Teams in each day page's games, plus any team the page's players show with a
    game that its games table omits; a day without games maps to no teams."""
    return {
        d: frozenset(team for game in page.games for team in game) | frozenset(page.uncovered_teams)
        for d, page in pages.items()
    }


def _claims(fas: list[FreeAgent], keys: list[str], settings: LeagueSettings) -> dict[str, dict[str, Any]]:
    """For each add that is on waivers: when he clears and whether it is a FAB bid."""
    by_key = {f.player.key: f for f in fas}
    claims = {}
    for key in keys:
        fa = by_key.get(key)
        if fa is not None and fa.on_waivers:
            claims[key] = {
                "waiver_clear": fa.waiver_clear.isoformat() if fa.waiver_clear else None,
                "faab": settings.faab,
            }
    return claims


def _option_adds(options: list[StreamerOption]) -> list[str]:
    adds = []
    for option in options:
        adds.append(option.add.key)
        if option.follow_up is not None:
            adds.append(option.follow_up.add.key)
    return adds


def _modelled_keys(ctx: WeekContext) -> frozenset[str]:
    """The free agents the opponent is modelled to add this week."""
    return frozenset(m.key for m in ctx.opp_modelled)


def _mark_contested(plan: AddPlan, ctx: WeekContext) -> AddPlan:
    """`plan` with each move whose add the opponent is modelled to make marked `contested`."""
    modelled = _modelled_keys(ctx)
    return replace(plan, moves=[replace(m, contested=m.add.key in modelled) for m in plan.moves])


def _contest_facts(week: _Week, plan: AddPlan) -> list[str]:
    """The brief's lines on the plan's adds the opponent may take first.

    A contested add is dated on the first day a move counts (`_move_days`), so it is made
    today. A waiver player is never a modelled add (their claim would process only on his
    clear day), so for an opponent expected to add this week it says they may claim him too.
    """
    opponent = week.matchup.opponent_name
    activity = week.opponent_activity
    facts = []
    for m in plan.moves:
        if m.contested:
            facts.append(
                f"Contested: {opponent} is modelled to add {m.add.name} too. Make that add first, today, "
                f"before they can (it counts from {m.on:%a} {m.on.isoformat()}); if they get him first, "
                "re-read the plan"
            )
        elif (m.claim or m.if_free) and activity is not None and activity.expected_adds > 0:
            facts.append(
                f"{m.add.name} is on waivers: {opponent}, with {_adds_left_text(activity)} left this week, "
                "may claim him too"
            )
    return facts


def _adds_left_text(activity: OpponentActivity) -> str:
    """The opponent's adds left as known: the cap when this week's adds were not read, and an
    upper bound when they were read only in part."""
    if activity.adds_used is None:
        return f"up to {activity.adds_left} add(s)"
    if not activity.adds_complete:
        return f"at most {activity.adds_left} add(s)"
    return f"{activity.adds_left} add(s)"


def _analysis_data(analysis: WeekAnalysis, build: Build) -> dict[str, Any]:
    data: dict[str, Any] = {
        "analysis": analysis,
        "objective": analysis.objective,
        "expected_cats_won": analysis.expected_cats_won,
        "matchup_win_prob": analysis.matchup_win_prob,
        "build": build,
        "at_risk_strong": at_risk_strong(build, analysis.categories),
    }
    if analysis.objective == "one_win":
        data["targets"] = one_win_targets(build, analysis.categories)
    return data


def _streamer_data(
    options: list[StreamerOption],
    reason: str | None,
    fas: list[FreeAgent],
    settings: LeagueSettings,
    build: Build,
) -> dict[str, Any]:
    return {
        "options": options,
        "reason": reason,
        "claims": _claims(fas, _option_adds(options), settings),
        "faab": settings.faab,
        "build": build,
    }


def _usable_games(
    ctx: WeekContext,
    roster: list[RosterEntry],
    active_days: dict[str, set[date]] | None,
) -> int:
    lineups = lineup_by_day(
        roster, ctx.per_game, ctx.my_lineup_values if roster is ctx.my_roster else ctx.values,
        ctx.schedule, remaining_days(ctx),
        ctx.settings.roster_slots, active_days=active_days,
    )  # fmt: skip
    return sum(len(day) for day in lineups.values())
