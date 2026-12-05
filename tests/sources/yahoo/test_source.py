import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from h2h_advisor.browser.session import PageResult
from h2h_advisor.identity import PlayerIndex
from h2h_advisor.models import Category
from h2h_advisor.sources.yahoo import urls
from h2h_advisor.sources.yahoo.parsers import ParseError, parse_projections
from h2h_advisor.sources.yahoo.source import YahooSource

FIXTURES = Path(__file__).parents[2] / "fixtures" / "yahoo"
TODAY = date(2026, 11, 25)


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeSession:
    def __init__(self, pages: dict[str, str]) -> None:
        self.pages = pages
        self.calls: list[tuple[str, str]] = []

    def fetch(self, site: str, url: str) -> PageResult:
        self.calls.append((site, url))
        return PageResult(url, url, self.pages[url], datetime.now(UTC))

    @property
    def urls(self) -> list[str]:
        return [u for _, u in self.calls]


def make(pages: dict[str, str], aliases: dict[str, str] | None = None):
    session = FakeSession(pages)
    return session, YahooSource(session, PlayerIndex(aliases or {}), today=lambda: TODAY)


def test_leagues():
    session, source = make({urls.home(): load("home.html")})
    leagues = source.leagues()
    assert [x.league_id for x in leagues] == [
        "52201",
        "55501",
        "58801",
        "220201",
        "250501",
    ]
    assert session.calls == [("yahoo", urls.home())]


def test_settings_combines_settings_and_matchup_pages():
    session, source = make(
        {
            urls.league_settings(52201): load("settings_52201.html"),
            urls.matchup(52201): load("matchup_52201.html"),
        }
    )
    s = source.settings("52201")
    assert s.max_adds_per_week == 5
    assert s.categories[0] is Category.FG_PCT
    assert (s.current_week, s.week_start, s.week_end) == (
        6,
        date(2026, 11, 23),
        date(2026, 11, 29),
    )
    assert sorted(session.urls) == sorted([urls.league_settings(52201), urls.matchup(52201)])


def test_matchup_current_week_reads_adds_from_my_team_page():
    session, source = make(
        {
            urls.matchup(52201): load("matchup_52201.html"),
            urls.team(52201, 9): load("team_52201.html"),
        }
    )
    m = source.matchup("52201")
    assert (m.week, m.opponent_team_id, m.moves_used) == (6, "13", 2)
    assert session.urls == [urls.matchup(52201), urls.team(52201, 9)]


def matchup_page(week: int) -> str:
    """The week-6 fixture relabelled as another week."""
    html = load("matchup_52201.html")
    relabelled = html.replace('title="Week 6"', f'title="Week {week}"', 1)
    return relabelled.replace("Week 6\n", f"Week {week}\n", 1)


def test_history_fetches_one_matchup_page_per_week_plus_one_team_page():
    session, source = make(
        {
            urls.matchup(52201, 4): matchup_page(4),
            urls.matchup(52201, 5): matchup_page(5),
            urls.team(52201, 9): load("team_52201.html"),
        }
    )
    matchups = source.history("52201", [4, 5])
    assert [m.week for m in matchups] == [4, 5]
    assert {m.moves_used for m in matchups} == {0}
    assert session.urls == [
        urls.matchup(52201, 4),
        urls.matchup(52201, 5),
        urls.team(52201, 9),
    ]


def test_matchup_for_the_current_week_by_number_reads_adds_used():
    _, source = make(
        {
            urls.matchup(52201, 6): load("matchup_52201.html"),
            urls.team(52201, 9): load("team_52201.html"),
        }
    )
    assert source.matchup("52201", week=6).moves_used == 2


def test_matchup_for_a_past_week_has_no_moves_used():
    _, source = make(
        {
            urls.matchup(52201, 5): matchup_page(5),
            urls.team(52201, 9): load("team_52201.html"),
        }
    )
    m = source.matchup("52201", week=5)
    assert (m.week, m.moves_used) == (5, 0)


def test_matchup_raises_when_the_page_shows_another_week():
    session, source = make({urls.matchup(52201, 5): load("matchup_52201.html")})
    with pytest.raises(ParseError, match="asked for week 5.*week 6"):
        source.matchup("52201", week=5)
    assert session.urls == [urls.matchup(52201, 5)]


def test_history_raises_when_yahoo_ignores_the_week_param():
    _, source = make(
        {
            urls.matchup(52201, 4): load("matchup_52201.html"),
            urls.matchup(52201, 5): load("matchup_52201.html"),
        }
    )
    with pytest.raises(ParseError):
        source.history("52201", [4, 5])


def test_history_of_no_weeks_loads_nothing():
    session, source = make({})
    assert source.history("52201", []) == []
    assert session.calls == []


def test_roster_rekeys_players_through_the_index():
    _, source = make(
        {urls.team(52201, 9): load("team_52201.html")},
        aliases={"Y. Konan Niederhäuser": "Konan Niederhauser"},
    )
    roster = source.roster("52201", "9")
    assert len(roster) == 14
    assert roster[9].player.key == "konan niederhauser|LAC"
    assert roster[0].player.key == "deanthony melton|GSW"


def test_free_agents_page_cap():
    session, source = make(
        {
            urls.free_agents(52201, 0, stat="S_PSR"): load("projections_ros_52201.html"),
            urls.free_agents(52201, 25, stat="S_PSR"): load("projections_ros_52201.html"),
            urls.free_agents(52201, 50, stat="S_PSR"): load("projections_ros_52201.html"),
        }
    )
    fas = source.free_agents("52201", limit=50)
    assert len(fas) == 50
    assert session.urls == [urls.free_agents(52201, 0, stat="S_PSR"), urls.free_agents(52201, 25, stat="S_PSR")]


def test_free_agents_trims_to_limit_and_fetches_only_needed_pages():
    session, source = make({urls.free_agents(52201, 0, stat="S_PSR"): load("projections_ros_52201.html")})
    assert len(source.free_agents("52201", limit=10)) == 10
    assert len(session.calls) == 1


def test_free_agents_uneven_limit_uses_ceil_pages():
    session, source = make(
        {
            urls.free_agents(52201, 0, stat="S_PSR"): load("projections_ros_52201.html"),
            urls.free_agents(52201, 25, stat="S_PSR"): load("projections_ros_52201.html"),
        }
    )
    assert len(source.free_agents("52201", limit=30)) == 30
    assert len(session.calls) == 2


def test_free_agents_stops_when_there_is_no_next_page():
    page = load("projections_ros_52201.html")
    last = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", page)
    assert last != page
    session, source = make({urls.free_agents(52201, 0, stat="S_PSR"): last})
    assert len(source.free_agents("52201", limit=100)) == 25
    assert len(session.calls) == 1


def test_free_agents_position_filter_is_passed_to_the_url():
    session, source = make(
        {urls.free_agents(52201, 0, position="PG", stat="S_PSR"): load("projections_ros_52201.html")}
    )
    source.free_agents("52201", limit=25, position="PG")
    assert session.urls == [urls.free_agents(52201, 0, position="PG", stat="S_PSR")]


def test_free_agents_rejects_non_positive_limit():
    _, source = make({})
    with pytest.raises(ValueError):
        source.free_agents("52201", limit=0)


def test_week_reads_the_current_matchup_page():
    session, source = make({urls.matchup(52201): load("matchup_52201.html")})
    assert source.week("52201") == (6, date(2026, 11, 23), date(2026, 11, 29))
    assert session.urls == [urls.matchup(52201)]


def test_waivers_use_the_waiver_filter_and_at_most_two_pages():
    page = load("projections_ros_52201.html")
    session, source = make(
        {
            urls.free_agents(52201, 0, status="W", stat="S_PSR"): page,
            urls.free_agents(52201, 25, status="W", stat="S_PSR"): page,
        }
    )
    assert len(source.waivers("52201")) == 50
    assert session.urls == [
        urls.free_agents(52201, 0, status="W", stat="S_PSR"),
        urls.free_agents(52201, 25, status="W", stat="S_PSR"),
    ]


def test_empty_waivers_page_gives_no_waivers_and_one_load():
    page = load("projections_ros_52201.html")
    head, sep, rest = page.partition("<table")
    table, end, tail = rest.partition("</table>")
    table = re.sub(r"<tbody>.*</tbody>", "<tbody></tbody>", table, flags=re.DOTALL)
    session, source = make({urls.free_agents(52201, 0, status="W", stat="S_PSR"): head + sep + table + end + tail})
    assert source.waivers("52201") == []
    assert len(session.calls) == 1


def test_taken_reads_every_page_until_there_is_no_next():
    page = load("projections_ros_taken_52201.html")
    last = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", page)
    session, source = make(
        {
            urls.free_agents(52201, 0, status="T", stat="S_PSR"): page,
            urls.free_agents(52201, 25, status="T", stat="S_PSR"): last,
        }
    )
    taken = source.taken(52201)
    assert len(taken) == 50
    assert taken[0].player.key == "victor wembanyama|SAS"
    assert taken[0].team_id == "8"  # his Roster Status links /nba/52201/8
    assert session.urls == [
        urls.free_agents(52201, 0, status="T", stat="S_PSR"),
        urls.free_agents(52201, 25, status="T", stat="S_PSR"),
    ]


def test_taken_players_carry_their_rest_of_season_projection_from_the_same_page():
    page = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", load("projections_ros_taken_52201.html"))
    session, source = make({urls.free_agents(52201, 0, status="T", stat="S_PSR"): page})
    taken = source.taken(52201)
    first = taken[0]
    # Wembanyama's row: GP* 58.4, 1663 PTS, 615/1,139 FGM/A.
    assert first.projection is not None
    assert first.projection.games == 58.4
    assert first.projection.per_game.pts == pytest.approx(1663 / 58.4)
    assert first.projection.per_game.fga == pytest.approx(1139 / 58.4)
    # every row gets its own row's projection, never a neighbour's
    rows = parse_projections(page, "S_PSR")
    assert len({r.projection for r in rows}) == len(rows)
    assert [r.projection for r in taken] == [r.projection for r in rows]
    assert len(session.calls) == 1


def test_free_agents_and_waivers_carry_their_rest_of_season_projection():
    page = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", load("projections_ros_52201.html"))
    _, source = make(
        {
            urls.free_agents(52201, 0, stat="S_PSR"): page,
            urls.free_agents(52201, 0, status="W", stat="S_PSR"): page,
        }
    )
    rows = parse_projections(page, "S_PSR")
    assert len({r.projection for r in rows}) == len(rows)
    for listed in (source.free_agents("52201", limit=25), source.waivers("52201")):
        # Leaky Black's row: GP* 61.4, 434 PTS.
        assert listed[0].projection is not None
        assert listed[0].projection.per_game.pts == pytest.approx(434 / 61.4)
        assert [fa.projection for fa in listed] == [r.projection for r in rows]


def test_free_agents_page_in_another_stat_view_lists_players_with_no_projection_not_wrong_numbers():
    _, source = make({urls.free_agents(52201, 0, stat="S_PSR"): load("players_52201.html")})
    listed = source.free_agents("52201", limit=25)
    assert len(listed) == 25
    assert all(fa.projection is None for fa in listed)


def _no_projection_columns(name: str) -> str:
    """A last players page whose GP* header (which the projection parser needs) is renamed."""
    page = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", load(name))
    return page.replace("GP*", "Games")


def test_a_page_whose_projection_columns_cannot_be_read_still_lists_its_players():
    _, source = make(
        {
            urls.free_agents(52201, 0, status="T", stat="S_PSR"): _no_projection_columns(
                "projections_ros_taken_52201.html"
            ),
            urls.free_agents(52201, 0, stat="S_PSR"): _no_projection_columns("projections_ros_52201.html"),
            urls.free_agents(52201, 0, status="W", stat="S_PSR"): _no_projection_columns("projections_ros_52201.html"),
        }
    )
    for listed in (source.taken(52201), source.free_agents("52201", limit=25), source.waivers("52201")):
        assert len(listed) == 25
        assert all(p.projection is None for p in listed)
        assert not any(p.projection_read for p in listed)  # unknown, not "no games"


def test_rows_of_a_page_whose_projections_were_read_say_so():
    page = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", load("projections_ros_taken_52201.html"))
    fas = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", load("projections_ros_52201.html"))
    _, source = make(
        {
            urls.free_agents(52201, 0, status="T", stat="S_PSR"): page,
            urls.free_agents(52201, 0, stat="S_PSR"): fas,
            urls.free_agents(52201, 0, status="W", stat="S_PSR"): fas,
        }
    )
    for listed in (source.taken(52201), source.free_agents("52201", limit=25), source.waivers("52201")):
        assert listed and all(p.projection_read for p in listed)


def test_a_taken_list_whose_second_page_cannot_be_read_marks_only_that_pages_players_unread():
    page = load("projections_ros_taken_52201.html")
    _, source = make(
        {
            urls.free_agents(52201, 0, status="T", stat="S_PSR"): page,
            urls.free_agents(52201, 25, status="T", stat="S_PSR"): _no_projection_columns(
                "projections_ros_taken_52201.html"
            ),
        }
    )
    taken = source.taken(52201)
    assert [p.projection_read for p in taken] == [True] * 25 + [False] * 25


def test_players_url_sends_a_known_stat_view_as_stat1_and_none_by_default():
    assert "stat1" not in urls.free_agents(52201)
    assert urls.free_agents(52201, stat="S_PS7").endswith("?status=A&stat1=S_PS7")
    with pytest.raises(ValueError, match="stat must be one of"):
        urls.free_agents(52201, stat="S_AS_2026")


def test_taken_list_that_never_ends_is_an_error_not_a_short_list(monkeypatch):
    monkeypatch.setattr("h2h_advisor.sources.yahoo.source.TAKEN_PAGES_MAX", 2)
    page = load("projections_ros_taken_52201.html")
    _, source = make({urls.free_agents(52201, n, status="T", stat="S_PSR"): page for n in (0, 25, 50)})
    with pytest.raises(ParseError, match="not read whole"):
        source.taken(52201)


# --- moves and adds --------------------------------------------------------------

TODAY_ADDS = date(2026, 12, 5)


def test_moves_reads_the_league_home_page():
    session, source = make({urls.league_home(90001): load("league_90001.html")})
    moves = {t.team_id: t.moves for t in source.moves("90001")}
    assert moves["16"] == 28
    assert session.urls == [urls.league_home(90001)]


def adds_source(html: str, today: date = TODAY_ADDS):
    session = FakeSession({urls.team_adds(90001, 16): html})
    return YahooSource(session, PlayerIndex({}), today=lambda: today)


def test_adds_since_counts_this_weeks_adds_from_one_page():
    source = adds_source(load("adds_90001.html"))
    assert source.adds_since("90001", "16", date(2026, 11, 30)) == (3, True)


def test_adds_since_counts_every_player_a_transaction_adds():
    icon = 'title="Added Player">'
    html = load("adds_90001.html").replace(icon, icon + '</span><span class="F-icon" title="Added Player">', 1)
    assert adds_source(html).adds_since("90001", 16, date(2026, 11, 30)) == (4, True)


def test_adds_since_is_a_lower_bound_when_the_whole_page_is_recent_and_more_follow():
    source = adds_source(load("adds_90001.html"))
    assert source.adds_since("90001", 16, date(2026, 10, 31)) == (24, False)


def test_adds_since_is_whole_when_the_page_is_the_last():
    html = re.sub(r"<a [^>]*count=[^>]*>.*?</a>", "", load("adds_90001.html"), flags=re.DOTALL)
    source = adds_source(html)
    assert source.adds_since("90001", 16, date(2026, 10, 31)) == (24, True)


def test_adds_since_refuses_a_page_that_lists_another_team():
    html = load("adds_90001.html").replace("/nba/90001/16", "/nba/90001/7", 1)
    source = adds_source(html)
    with pytest.raises(ParseError, match="another team"):
        source.adds_since("90001", 16, date(2026, 11, 30))
