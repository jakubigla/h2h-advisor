import json
from datetime import date
from pathlib import Path

import pytest

from h2h_advisor.sources import espn
from h2h_advisor.sources.espn import (
    EspnError,
    EspnSource,
    parse_gamelog,
    pick_athlete,
    search_candidates,
)

FIXTURES = Path(__file__).parent / "fixtures" / "espn"


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_gamelog_gives_latest_five_regular_season_games():
    recent = parse_gamelog(load("gamelog_reed.json"))
    assert recent.games == 5 and len(recent.last) == 5
    assert recent.last_game == date(2026, 11, 25)  # ESPN's game date, newest first
    assert recent.mpg == pytest.approx(sum(recent.last) / 5)
    assert 20 <= recent.mpg <= 30  # a rotation player


def test_gamelog_gives_the_season_mean_over_every_game_played():
    data = load("gamelog_reed.json")
    every = parse_gamelog(data, games=1000)  # each of his 17 games this season
    assert every.games == 17
    recent = parse_gamelog(data)
    assert recent.season_mpg == pytest.approx(every.mpg)
    assert recent.season_mpg == pytest.approx(26.0)
    assert recent.season_mpg != pytest.approx(recent.mpg)  # 24.2 over the last five


def test_gamelog_ignores_preseason_and_dnp():
    data = load("gamelog_reed.json")
    data["seasonTypes"].insert(
        0,
        {
            "displayName": "2026-27 Preseason",
            "categories": [{"displayName": "Preseason", "events": [{"eventId": "x", "stats": ["99"] + ["0"] * 13}]}],
        },
    )
    data["events"]["x"] = {"gameDate": "2026-12-31T00:00:00.000+00:00"}
    first = data["seasonTypes"][1]["categories"][0]["events"]
    first.insert(0, {"eventId": first[0]["eventId"], "stats": ["--"] + first[0]["stats"][1:]})
    recent = parse_gamelog(data)
    assert all(m < 60 for m in recent.last)


def test_gamelog_with_no_games_is_none():
    data = load("gamelog_reed.json")
    for season in data["seasonTypes"]:
        season["categories"] = []
    assert parse_gamelog(data) is None


@pytest.mark.parametrize("broken", [{}, {"names": ["points"], "seasonTypes": []}, "html"])
def test_unexpected_gamelog_shape_is_an_error(broken):
    with pytest.raises(EspnError):
        parse_gamelog(broken)


def test_search_of_a_shared_name_picks_the_nba_player_by_team():
    candidates = search_candidates(load("search_paul_reed.json"))
    assert len([c for c in candidates if c[1] == "Paul Reed"]) > 1  # real data: several people
    assert pick_athlete(candidates, "Paul Reed", "DET") == "4278562"
    assert pick_athlete(candidates, "Paul Reed", "BOS") is None  # no Celtic of that name
    assert pick_athlete(candidates, "Somebody Else", "DET") is None


def test_ambiguous_name_is_resolved_by_team_or_left_alone():
    candidates = [("1", "Jaylin Williams", "Oklahoma City Thunder"), ("2", "Jaylin Williams", "Detroit Pistons")]
    assert pick_athlete(candidates, "Jaylin Williams", "DET") == "2"
    assert pick_athlete(candidates, "Jaylin Williams", "BOS") is None


def test_suffixes_and_accents_match():
    assert pick_athlete([("9", "Robert Williams III", "Portland Trail Blazers")], "Robert Williams", "POR") == "9"


def test_source_calls_search_then_gamelog():
    urls = []

    def fake(url):
        urls.append(url)
        return load("search_paul_reed.json") if "search" in url else load("gamelog_reed.json")

    source = EspnSource(fake)
    athlete = source.athlete_id("Paul Reed", "DET")
    assert athlete and source.recent_minutes(athlete).games == 5
    assert "query=Paul+Reed" in urls[0] and f"/athletes/{athlete}/gamelog" in urls[1]


def test_fetch_refuses_other_hosts():
    with pytest.raises(EspnError, match="only https"):
        espn.fetch_json("https://example.com/x")
    with pytest.raises(EspnError, match="only https"):
        espn.fetch_json("http://site.web.api.espn.com/x")


# -- schedule (scoreboard) -------------------------------------------------------

# ESPN's abbreviation of each NBA team -> the canonical tricode the schedule uses.
ESPN_CODES = {
    "ATL": "ATL", "BOS": "BOS", "BKN": "BKN", "CHA": "CHA", "CHI": "CHI", "CLE": "CLE",
    "DAL": "DAL", "DEN": "DEN", "DET": "DET", "GS": "GSW", "HOU": "HOU", "IND": "IND",
    "LAC": "LAC", "LAL": "LAL", "MEM": "MEM", "MIA": "MIA", "MIL": "MIL", "MIN": "MIN",
    "NO": "NOP", "NY": "NYK", "OKC": "OKC", "ORL": "ORL", "PHI": "PHI", "PHX": "PHX",
    "POR": "POR", "SAC": "SAC", "SA": "SAS", "TOR": "TOR", "UTAH": "UTA", "WSH": "WAS",
}  # fmt: skip


def scoreboard(*games):
    """A scoreboard response with one event per (away, home) pair of ESPN codes."""
    return {
        "events": [
            {
                "competitions": [
                    {
                        "competitors": [
                            {"homeAway": "home", "team": {"abbreviation": home}},
                            {"homeAway": "away", "team": {"abbreviation": away}},
                        ]
                    }
                ]
            }
            for away, home in games
        ]
    }


def test_scoreboard_day_gives_its_sixteen_teams_in_canonical_codes():
    teams = espn.parse_scoreboard(load("scoreboard_2026-12-01.json"))
    assert teams == {
        "IND", "CLE", "MEM", "PHI", "ATL", "MIA", "NYK", "CHI",
        "TOR", "HOU", "LAC", "PHX", "UTA", "GSW", "MIN", "POR",
    }  # fmt: skip


@pytest.mark.parametrize(("code", "canonical"), sorted(ESPN_CODES.items()))
def test_every_espn_team_code_maps_to_its_canonical_tricode(code, canonical):
    opponent = "ATL" if code == "BOS" else "BOS"
    assert espn.parse_scoreboard(scoreboard((code, opponent))) == {canonical, ESPN_CODES[opponent]}


def test_canonical_teams_are_the_thirty_nba_tricodes():
    assert espn.NBA_TEAMS == set(ESPN_CODES.values())


def test_a_day_with_no_games_is_an_empty_set():
    assert espn.parse_scoreboard({"events": []}) == frozenset()


def test_an_unknown_team_code_raises_rather_than_dropping_the_game():
    with pytest.raises(EspnError, match="unknown ESPN team code.*LEB"):
        espn.parse_scoreboard(scoreboard(("LEB", "BOS")))


def test_all_star_games_are_no_nba_teams_game():
    # ESPN's All-Star Sunday (dates=20260215): regular-season type, non-NBA team codes
    all_star = scoreboard(("WORLD", "STARS"), ("STARS", "STRIPES"))
    for event in all_star["events"]:
        event["competitions"][0]["type"] = {"abbreviation": "ALLSTAR"}
    regular = scoreboard(("BOS", "NY"))["events"]
    regular[0]["competitions"][0]["type"] = {"abbreviation": "STD"}
    assert espn.parse_scoreboard(all_star) == frozenset()
    assert espn.parse_scoreboard({"events": all_star["events"] + regular}) == {"BOS", "NYK"}


@pytest.mark.parametrize("status", ["STATUS_POSTPONED", "STATUS_CANCELED"])
def test_a_postponed_or_cancelled_game_is_no_game_that_day(status):
    # ESPN keeps the 2025-01-09 CHA @ LAL postponement on its day, state "post"
    day = scoreboard(("CHA", "LAL"), ("BOS", "NY"))
    day["events"][0]["status"] = {"type": {"name": status, "state": "post"}}
    day["events"][1]["status"] = {"type": {"name": "STATUS_FINAL", "state": "post"}}
    assert espn.parse_scoreboard(day) == {"BOS", "NYK"}


@pytest.mark.parametrize(
    "broken",
    [
        {},
        "html",
        {"events": [{}]},
        {"events": [{"competitions": [{"competitors": [{"team": {}}]}]}]},
        {"events": [{"competitions": ["html"]}]},
    ],
)
def test_unexpected_scoreboard_shape_is_an_error(broken):
    with pytest.raises(EspnError, match="unexpected scoreboard shape"):
        espn.parse_scoreboard(broken)


def test_source_reads_one_scoreboard_per_eastern_day():
    urls = []

    def fake(url):
        urls.append(url)
        return load("scoreboard_2026-12-01.json")

    teams = EspnSource(fake).teams_playing(date(2026, 12, 1))
    assert len(teams) == 16
    assert urls == ["https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261201"]


def test_http_failure_of_the_scoreboard_is_an_espn_error(monkeypatch):
    def refuse(request, timeout):
        raise espn.urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, None)

    monkeypatch.setattr(espn.urllib.request, "urlopen", refuse)
    with pytest.raises(EspnError, match="ESPN request failed"):
        EspnSource().teams_playing(date(2026, 12, 1))
