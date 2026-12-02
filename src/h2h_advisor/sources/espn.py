"""Recent minutes and the NBA schedule from ESPN's public APIs (no login, JSON).

Recent minutes answer one question: is a player in a real rotation right now? Basketball
Monster's projections lag a role change, so a player it rates as a throwaway can be
playing 25 minutes a night. The scoreboard gives the teams playing each day, for leagues
read without Basketball Monster. The source is unofficial and may change without notice,
so every failure is an `EspnError` the caller turns into a notice. Read-only: GET
requests to one host, no cookies, nothing about the user.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from h2h_advisor.identity import normalize_name, team_code

HOST = "site.web.api.espn.com"
SEARCH_URL = f"https://{HOST}/apis/search/v2"
GAMELOG_URL = f"https://{HOST}/apis/common/v3/sports/basketball/nba/athletes/{{id}}/gamelog"
SCOREBOARD_URL = f"https://{HOST}/apis/site/v2/sports/basketball/nba/scoreboard"
ALL_STAR = "ALLSTAR"  # the competition type of All-Star weekend's games
# Event statuses of a game that will not be played that day. ESPN keeps a postponed game
# on its original day for good (its makeup is an event of its own on the new day), and
# its `state` is "post", like a finished game's, so the status name tells them apart.
NOT_PLAYED = frozenset({"STATUS_POSTPONED", "STATUS_CANCELED"})
TIMEOUT_S = 8.0
USER_AGENT = "h2h-advisor"  # a generic client name, nothing about the user
RECENT_GAMES = 5

# Team (Basketball Monster abbreviation) -> a word of ESPN's team name, to tell apart
# players who share a name. Only used when the name alone is ambiguous.
TEAM_WORD: dict[str, str] = {
    "ATL": "hawks",
    "BKN": "nets",
    "BOS": "celtics",
    "CHA": "hornets",
    "CHI": "bulls",
    "CLE": "cavaliers",
    "DAL": "mavericks",
    "DEN": "nuggets",
    "DET": "pistons",
    "GSW": "warriors",
    "HOU": "rockets",
    "IND": "pacers",
    "LAC": "clippers",
    "LAL": "lakers",
    "MEM": "grizzlies",
    "MIA": "heat",
    "MIL": "bucks",
    "MIN": "timberwolves",
    "NOR": "pelicans",
    "NOP": "pelicans",
    "NYK": "knicks",
    "OKC": "thunder",
    "ORL": "magic",
    "PHI": "76ers",
    "PHO": "suns",
    "PHX": "suns",
    "POR": "trail blazers",
    "SAC": "kings",
    "SAS": "spurs",
    "TOR": "raptors",
    "UTA": "jazz",
    "WAS": "wizards",
}

# The 30 canonical NBA tricodes, as `identity.team_code` gives them.
NBA_TEAMS = frozenset(team_code(team) for team in TEAM_WORD)


class EspnError(Exception):
    """ESPN did not answer, or answered something other than what was asked for."""


@dataclass(frozen=True)
class RecentMinutes:
    games: int  # games in the sample (at most RECENT_GAMES)
    mpg: float  # mean minutes over them
    last: list[float]  # minutes, newest first
    last_game: date | None
    # mean minutes over every regular-season game he played this season; None when
    # not known (no game, or cached before it was read)
    season_mpg: float | None = None


def fetch_json(url: str) -> Any:
    """GET `url` and decode its JSON; the host is fixed to ESPN's API host."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname != HOST:
        raise EspnError(f"refusing to fetch {url!r}: only https://{HOST} is allowed")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise EspnError(f"ESPN request failed: {exc}") from exc


def search_candidates(data: Any) -> list[tuple[str, str, str]]:
    """(athlete id, display name, subtitle) of every player result of a search response."""
    found = []
    for group in data.get("results", []) if isinstance(data, dict) else []:
        if group.get("type") != "player":
            continue
        for item in group.get("contents", []):
            uid = str(item.get("uid", ""))
            athlete = next((part[2:] for part in uid.split("~") if part.startswith("a:")), "")
            if athlete and item.get("displayName"):
                found.append((athlete, item["displayName"], str(item.get("subtitle", ""))))
    return found


def pick_athlete(candidates: list[tuple[str, str, str]], name: str, team: str) -> str | None:
    """The athlete id for `name`: the one exact normalised-name match, else the one on `team`."""
    wanted = normalize_name(name)
    same = [c for c in candidates if normalize_name(c[1]) == wanted]
    if len(same) == 1:
        return same[0][0]
    word = TEAM_WORD.get(team.upper())
    if len(same) > 1 and word:
        on_team = [c for c in same if word in c[2].lower()]
        if len(on_team) == 1:
            return on_team[0][0]
    return None


def parse_gamelog(data: Any, games: int = RECENT_GAMES) -> RecentMinutes | None:
    """Minutes of the latest `games` regular-season games of the current season, and
    the mean over all of them played (`season_mpg`).

    None when the log has no played game yet. Anything that is not the documented
    shape is an `EspnError`: the caller must not read silence as "does not play".
    """
    try:
        names = data["names"]
        minutes_at = names.index("minutes")
        season = next(t for t in data["seasonTypes"] if str(t.get("displayName", "")).endswith("Regular Season"))
        dates = {eid: ev["gameDate"] for eid, ev in data.get("events", {}).items()}
        played: list[tuple[date, float]] = []
        for category in season.get("categories", []):
            for event in category.get("events", []):
                try:
                    minutes = float(event["stats"][minutes_at])
                except (ValueError, IndexError):
                    continue  # "--": did not play
                if minutes <= 0:
                    continue
                played.append((datetime.fromisoformat(dates[event["eventId"]]).date(), minutes))
    except (KeyError, StopIteration, ValueError, TypeError, AttributeError) as exc:
        raise EspnError(f"unexpected game-log shape: {exc!r}") from exc
    if not played:
        return None
    recent = sorted(played, key=lambda g: g[0], reverse=True)[:games]
    last = [m for _, m in recent]
    season = sum(m for _, m in played) / len(played)
    return RecentMinutes(len(last), sum(last) / len(last), last, recent[0][0], season)


def parse_scoreboard(data: Any) -> frozenset[str]:
    """Canonical tricodes of the teams in a scoreboard response; empty on a day with no games.

    A team code that maps to no NBA team is an `EspnError`, never dropped: a missing
    team would read as a team with no game that day. All-Star games (competition type
    `ALLSTAR`, teams such as `STARS` and `WORLD`) are no NBA team's game and are skipped,
    as are postponed and cancelled games (`NOT_PLAYED`).
    """
    try:
        codes = [
            str(competitor["team"]["abbreviation"])
            for event in data["events"]
            if ((event.get("status") or {}).get("type") or {}).get("name") not in NOT_PLAYED
            for competition in event["competitions"]
            if (competition.get("type") or {}).get("abbreviation") != ALL_STAR
            for competitor in competition["competitors"]
        ]
    except (KeyError, TypeError, AttributeError) as exc:
        raise EspnError(f"unexpected scoreboard shape: {exc!r}") from exc
    teams = frozenset(team_code(code) for code in codes)
    unknown = sorted(teams - NBA_TEAMS)
    if unknown:
        raise EspnError(f"unknown ESPN team code(s): {', '.join(unknown)}")
    return teams


class EspnSource:
    """Athlete lookup, recent minutes and the day's games; `fetch` is injectable for tests."""

    def __init__(self, fetch: Callable[[str], Any] = fetch_json) -> None:
        self._fetch = fetch

    def athlete_id(self, name: str, team: str) -> str | None:
        query = urllib.parse.urlencode({"query": name, "limit": 6, "type": "player"})
        return pick_athlete(search_candidates(self._fetch(f"{SEARCH_URL}?{query}")), name, team)

    def recent_minutes(self, athlete_id: str) -> RecentMinutes | None:
        return parse_gamelog(self._fetch(GAMELOG_URL.format(id=athlete_id)))

    def teams_playing(self, day: date) -> frozenset[str]:
        """Teams with a game on `day`, a US Eastern date (the fantasy day), one GET."""
        return parse_scoreboard(self._fetch(f"{SCOREBOARD_URL}?dates={day:%Y%m%d}"))
