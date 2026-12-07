"""MCP server: the Advisor service as sixteen read-only tools and four note tools over stdio.

A thin layer. Each tool forwards its parameters to one ``Advisor`` method and
returns the resulting ``Envelope`` as JSON (dates ISO, enums by value). Nothing here
can navigate, click, type or fetch an arbitrary URL. The note tools write only the
local notes file (the user's short-lived guidance), never Yahoo or Basketball Monster. The Advisor, and with it the
cache and browser plumbing, is built on the first tool call; starting the server
opens no browser and touches no network. ``open_cockpit`` starts or reuses the local cockpit
page (``h2h_advisor.cockpit``), which shows what the last refresh generated.
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Callable
from typing import Any, Literal

import anyio.from_thread
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from h2h_advisor import paths
from h2h_advisor.browser.guard import GuardRules
from h2h_advisor.browser.ratelimit import RateLimiter
from h2h_advisor.browser.session import BrowserSession
from h2h_advisor.cache import Cache, jsonable
from h2h_advisor.cockpit import launch as cockpit_launch
from h2h_advisor.config import load_config
from h2h_advisor.service import Advisor, Envelope
from h2h_advisor.sources.espn import EspnSource

INSTRUCTIONS = (
    "Read-only fantasy basketball advisor over Yahoo Fantasy NBA. Projections come "
    "from Yahoo by default; Basketball Monster is optional, read only with "
    'projections = "bbm" in config (status() names the source). No tool changes '
    "anything on Yahoo or Basketball Monster: adds, drops, "
    "lineups and trades are made by the user, by hand. For 'how am I doing' or "
    "'what should I do', call daily_brief first (one call, all leagues). Every "
    "response carries per-source fetched_at and stale flags: report how old the "
    "data is and pass refresh=true only when the user wants fresher numbers. "
    "Relay every notice. 'browser busy in another session' means another Claude "
    "session holds the browser, so cached data is shown. '<site> needs login' "
    "means the user must log in themselves: they type /h2h-advisor:login (or "
    "/h2h-advisor:setup), or in a terminal: uv run --directory <path to the "
    "h2h-advisor plugin> h2h-advisor login. No tool can log in. 'set bbm_league_id for <league>' appears only in "
    "Basketball Monster mode and means the Basketball Monster league could not be "
    "matched by name: offer setup to pin it in config. In Yahoo mode Basketball "
    "Monster is never read: never ask the user to log in to it or promise its "
    "analysts' tags or projected minutes, which are Basketball Monster's only. "
    "Never claim a move was made; only recommend it. "
    "When the user gives guidance on a player that should outlast this answer "
    "('keep him for now', 'drop him first'), store it with add_note: notes expire "
    "(two weeks unless until is given), the analysis follows the active ones, and "
    "the note tools write only a local file. Guidance on categories for this "
    "matchup ('this week punt TO', 'we can win AST', 'we need points') goes to "
    "set_week_build: it overrides the season build until the matchup ends. "
    "'Open the cockpit' or 'show me everything': open_cockpit opens a local page with every "
    "league's advisors as the last /h2h-advisor:refresh (or `h2h-advisor refresh`) generated them."
)

Horizon = Literal["today", "rest_of_week"]
READ_ONLY = " It is read-only and never changes anything on Yahoo or Basketball Monster."
LOCAL_ONLY = " It writes only the local notes file and never changes anything on Yahoo or Basketball Monster."

mcp = MCPServer("h2h-advisor", instructions=INSTRUCTIONS)

_advisor: Advisor | None = None
_advisor_lock = threading.Lock()


def _build_advisor() -> Advisor:
    config = load_config()
    cache = Cache(paths.cache_db())
    limiter = RateLimiter(cache, config.limits)
    rules = GuardRules.load()
    return Advisor(
        config,
        cache,
        lambda: BrowserSession(cache, limiter, rules, headless=True),
        lambda: dt.datetime.now(dt.UTC),
        espn_source=EspnSource(),
    )


def get_advisor() -> Advisor:
    """The process-wide Advisor, built on first use."""
    global _advisor
    with _advisor_lock:
        if _advisor is None:
            _advisor = _build_advisor()
        return _advisor


def _parse_date(text: str, name: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError:
        raise ToolError(f"invalid {name} {text!r}: use an ISO date, YYYY-MM-DD") from None


def _at_least_one(value: int, name: str) -> int:
    if value < 1:
        raise ToolError(f"{name} must be at least 1, got {value}")
    return value


def _respond(method: str, **kwargs: Any) -> dict[str, Any]:
    """Call one Advisor method; its Envelope becomes plain JSON data."""
    try:
        envelope: Envelope = getattr(get_advisor(), method)(**kwargs)
    except ValueError as exc:  # unknown or ambiguous league, bad horizon, ...
        raise ToolError(str(exc)) from exc
    return jsonable(envelope)


def _tool(title: str, description: str, *, open_world: bool = True) -> Any:
    return mcp.tool(
        title=title,
        description=description + READ_ONLY,
        annotations=ToolAnnotations(
            title=title,
            read_only_hint=True,
            destructive_hint=False,
            idempotent_hint=True,
            open_world_hint=open_world,
        ),
    )


@_tool("List leagues", "Lists the user's Yahoo NBA fantasy leagues (id and name).")
def list_leagues(refresh: bool = False) -> dict[str, Any]:
    return _respond("list_leagues", refresh=refresh)


@_tool(
    "League settings",
    "Scoring categories, roster slots, max adds per week and the current week for one league (name or id).",
)
def get_league_settings(league: str, refresh: bool = False) -> dict[str, Any]:
    return _respond("league_settings", league=league, refresh=refresh)


@_tool(
    "Matchup",
    "The head-to-head matchup (both teams' category totals so far) for this week or a given week of one league.",
)
def get_matchup(league: str, week: int | None = None, refresh: bool = False) -> dict[str, Any]:
    return _respond("matchup", league=league, week=week, refresh=refresh)


@_tool(
    "Roster",
    "A team's roster with slots and injury status; team is 'me' (default), "
    "'opponent' (this week's opponent) or a Yahoo team id.",
)
def get_roster(league: str, team: str = "me", refresh: bool = False) -> dict[str, Any]:
    return _respond("roster", league=league, team=team, refresh=refresh)


@_tool(
    "Free agents",
    "Best available free agents and waiver claims for one league, optionally filtered to one position.",
)
def get_free_agents(
    league: str,
    limit: int = 50,
    position: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    return _respond(
        "free_agents",
        league=league,
        limit=_at_least_one(limit, "limit"),
        position=position,
        refresh=refresh,
    )


@_tool(
    "Projections",
    "Projections for one day (scope='day'; date is ISO and defaults to today) or for "
    "the rest of the season (scope='ros'; date is ignored): Yahoo's rest-of-season "
    "lines for one league (league is a name or id, default the first league), on a "
    'day those of players whose team plays; with projections = "bbm" in config, '
    "Basketball Monster's (league is ignored).",
)
def get_projections(
    scope: Literal["day", "ros"],
    date: str | None = None,
    league: str | None = None,
    refresh: bool = False,
) -> dict[str, Any]:
    day = None if date is None else _parse_date(date, "date")
    return _respond("projections", scope=scope, day=day, league=league, refresh=refresh)


@_tool(
    "NBA schedule",
    "Which NBA teams play on each day between two ISO dates, inclusive (at most 14 "
    'days), read from ESPN\'s public scoreboard, or with projections = "bbm" in '
    "config from Basketball Monster's daily pages (ranges beyond the current week "
    "cost one Basketball Monster page load per day).",
)
def get_schedule(start: str, end: str) -> dict[str, Any]:
    first, last = _parse_date(start, "start"), _parse_date(end, "end")
    if last < first:
        raise ToolError(f"end {end} is before start {start}")
    return _respond("schedule", start=first, end=last)


@_tool(
    "Analyze week",
    "Projected category outcome for the rest of the matchup week, with the swing "
    "categories and the build and objective in use.",
)
def analyze_week(league: str, refresh: bool = False) -> dict[str, Any]:
    return _respond("analyze_week", league=league, refresh=refresh)


@_tool(
    "Rank streamers",
    "Ranks add/drop streaming moves for one league over the horizon ('today' or "
    "'rest_of_week'); use for 'who should I pick up'.",
)
def rank_streamers(
    league: str,
    horizon: Horizon = "today",
    max_results: int = 10,
    refresh: bool = False,
) -> dict[str, Any]:
    return _respond(
        "rank_streamers",
        league=league,
        horizon=horizon,
        max_results=_at_least_one(max_results, "max_results"),
        refresh=refresh,
    )


@_tool(
    "Plan adds",
    "Dated add/drop plan for the rest of the week in one league: which day to make "
    "each move so the dropped player plays until then and the add counts from his "
    "first useful game. Each move counts from `on` and is made on `make_on` (the day "
    "before where lineup changes count from tomorrow): moves whose make_on is today are "
    "'do now'; the rest are for planning. A waiver player's move is a claim on the day he "
    "clears (`claim`) or, dated later, a free-agent add if he clears unclaimed (`if_free`). "
    "Pass target_cats (e.g. 6) to rank moves by the chance of winning at least that "
    "many categories instead of the chance of winning the matchup; without it, the "
    "league's week build's target_cats (set_week_build), if it has one.",
)
def plan_adds(league: str, refresh: bool = False, target_cats: int | None = None) -> dict[str, Any]:
    return _respond("plan_adds", league=league, refresh=refresh, target_cats=target_cats)


@_tool(
    "Long-term upgrades",
    "Free agents whose rest-of-season value beats someone on the roster; use for "
    "permanent swaps rather than streaming.",
)
def long_term_upgrades(league: str, max_results: int = 5, refresh: bool = False) -> dict[str, Any]:
    return _respond(
        "long_term_upgrades",
        league=league,
        max_results=_at_least_one(max_results, "max_results"),
        refresh=refresh,
    )


@_tool(
    "Find trades",
    "1-for-1 trade ideas with the league's other managers: same rest-of-season band "
    "(rank and value, from the projection source in config), a gain for your build, "
    "scored for their build too, steered by Basketball Monster's Buy Low / Sell High "
    'tags with projections = "bbm" (Yahoo mode has none). give: one of your players '
    "(part of his name); team: another team (id or part of its name). Only ideas: "
    "the user proposes any trade on Yahoo by hand.",
)
def find_trades(
    league: str,
    give: str | None = None,
    team: str | None = None,
    max_results: int = 10,
    refresh: bool = False,
) -> dict[str, Any]:
    return _respond(
        "find_trades",
        league=league,
        give=give,
        team=team,
        max_results=_at_least_one(max_results, "max_results"),
        refresh=refresh,
    )


@_tool(
    "Matchup history",
    "The results of this season's earlier matchup weeks for one league.",
)
def get_history(league: str) -> dict[str, Any]:
    return _respond("history", league=league)


@_tool(
    "Daily brief",
    "Status or moves for one or all leagues in one call; prefer this for 'how am I "
    "doing' / 'what should I do'. leagues is 'all' or a list of names or ids.",
)
def daily_brief(
    leagues: str | list[str] = "all",
    horizon: Horizon = "today",
    refresh: bool = False,
    ctx: Context | None = None,
) -> dict[str, Any]:
    wanted = [leagues] if isinstance(leagues, str) and leagues != "all" else leagues
    return _respond(
        "daily_brief",
        leagues=wanted,
        horizon=horizon,
        refresh=refresh,
        progress=league_progress(ctx),
    )


def league_progress(ctx: Context | None) -> Callable[[int, int, str], None]:
    """A progress notification per league of a brief, when the client asked for them.

    Sync tools run in a worker thread, so the notification is sent on the event
    loop through ``anyio.from_thread``. Best effort: progress never fails a brief.
    """

    def report(done: int, total: int, league: str) -> None:
        if ctx is None:
            return
        try:
            anyio.from_thread.run(ctx.report_progress, done, total, f"league {league} done")
        except Exception:  # noqa: BLE001 - no request, no worker thread, client gone
            return

    return report


@_tool(
    "Status",
    "Login state, page loads against the daily caps, cache ages and recently blocked requests; loads no pages.",
    open_world=False,
)
def status() -> dict[str, Any]:
    return _respond("status")


@_tool(
    "Open the cockpit",
    "Starts (or reuses) the cockpit, a page on this computer (127.0.0.1) with every H2H league at "
    "once: matchup, win chance as is and with the planned moves, add plan, sits, claims, upgrades, "
    "opponent, trade ideas when cached, and one to-do list; and opens it in the browser. Returns its "
    "URL. The page shows what the last /h2h-advisor:refresh (`h2h-advisor refresh` in a terminal) "
    "generated, and when; it analyses nothing and loads no page from any site.",
    open_world=False,
)
def open_cockpit() -> dict[str, Any]:
    result = cockpit_launch.open_cockpit()
    if "error" in result:
        raise ToolError(f"could not open the cockpit: {result['error']}")
    return result


def _note_tool(title: str, description: str, *, idempotent: bool) -> Any:
    return mcp.tool(
        title=title,
        description=description + LOCAL_ONLY,
        annotations=ToolAnnotations(
            title=title,
            read_only_hint=False,
            destructive_hint=False,
            idempotent_hint=idempotent,
            open_world_hint=False,
        ),
    )


@_note_tool(
    "Add note",
    "Remember the user's guidance on one player so every later analysis follows it. "
    "kind 'keep': never offered as a drop (e.g. 'keep him while the starter is out'); "
    "'drop_first': offered first as a drop, even above replacement level or playing "
    "more minutes than projected, and his remaining games this week count for nothing "
    "('he is useless'). league is a league name or id, "
    "or 'all'. until (YYYY-MM-DD) is the last day it counts; default two weeks, use "
    "the matchup week's end for 'this week'. A new note on the same player and league "
    "replaces the old one.",
    idempotent=False,
)
def add_note(
    kind: Literal["keep", "drop_first"],
    player: str,
    league: str = "all",
    reason: str = "",
    until: str | None = None,
) -> dict[str, Any]:
    return _respond(
        "add_note",
        kind=kind,
        player=player,
        league=league,
        reason=reason,
        until=None if until is None else _parse_date(until, "until"),
    )


@_note_tool(
    "List notes",
    "The user's notes and week builds that still count today, for one league (with the "
    "all-leagues notes) or, without league, every league.",
    idempotent=True,
)
def list_notes(league: str | None = None) -> dict[str, Any]:
    return _respond("list_notes", league=league)


@_note_tool(
    "Remove note",
    "Forget one note or week build by its id (from add_note, set_week_build or list_notes), "
    "when the user's guidance no longer holds.",
    idempotent=True,
)
def remove_note(note_id: int) -> dict[str, Any]:
    return _respond("remove_note", note_id=note_id)


@_note_tool(
    "Set week build",
    "Change one league's punt and strong categories for one matchup, over its season "
    "build (config or inferred), when the opponent changes what is worth chasing "
    "('this week punt TO, we can win AST and need PTS'). punt and strong are category "
    "names (FG_PCT, FT_PCT, TPM, PTS, REB, AST, STL, BLK, TO); a list given replaces the "
    "season's, and a category named leaves the other list. until (YYYY-MM-DD) is the "
    "last day it counts; default the matchup's last day. A new one replaces the "
    "league's older one; list_notes lists it and remove_note removes it by id. It "
    "shapes this matchup only: rest-of-season values, upgrades and trades keep the "
    "season build. target_cats (e.g. 5, 'protect the 5-4') ranks every plan for the "
    "matchup by the chance of winning at least that many categories: the brief's plan, "
    "plan_adds without its own target_cats and the cockpit's to-do list. A week build "
    "may hold only a target. Without target_cats the league's current target is kept; "
    "target_cats=0 clears it.",
    idempotent=False,
)
def set_week_build(
    league: str,
    punt: list[str] | None = None,
    strong: list[str] | None = None,
    reason: str = "",
    until: str | None = None,
    target_cats: int | None = None,
) -> dict[str, Any]:
    return _respond(
        "set_week_build",
        league=league,
        punt=list(punt or []),
        strong=list(strong or []),
        reason=reason,
        until=None if until is None else _parse_date(until, "until"),
        target_cats=target_cats,
    )


def run() -> None:
    """Serve over stdio until the client disconnects."""
    mcp.run("stdio")
