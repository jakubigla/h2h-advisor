import re
from datetime import date
from pathlib import Path

import pytest

from h2h_advisor.models import Category, StatLine
from h2h_advisor.sources.yahoo import parsers
from h2h_advisor.sources.yahoo.parsers import ParseError

FIXTURES = Path(__file__).parents[2] / "fixtures" / "yahoo"
TODAY = date(2026, 11, 25)
WEEK6 = (6, date(2026, 11, 23), date(2026, 11, 29))


def load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_parse_league_list():
    leagues = parsers.parse_league_list(load("home.html"))
    assert [(x.league_id, x.name) for x in leagues] == [
        ("52201", "League 1"),
        ("55501", "League 2"),
        ("58801", "League 3"),
        ("220201", "League 4"),
        ("250501", "League 5"),
    ]
    assert {x.league_id: x.team_id for x in leagues} == {
        "52201": "9",
        "55501": "6",
        "58801": "7",
        "220201": "9",
        "250501": "9",
    }
    assert {x.team_name for x in leagues} == {"Team 1"}


def test_parse_week():
    assert parsers.parse_week(load("matchup_52201.html")) == WEEK6


@pytest.mark.parametrize(
    ("league_id", "max_adds", "scoring_type", "faab"),
    [
        ("52201", 5, "one_win", True),
        ("220201", 5, "categories", False),
        ("250501", 5, "categories", False),
        ("55501", 7, "categories", True),
        ("58801", 5, "categories", False),
    ],
)
def test_parse_settings_per_league(league_id, max_adds, scoring_type, faab):
    s = parsers.parse_settings(load(f"settings_{league_id}.html"), league_id, WEEK6)
    assert s.league_id == league_id
    assert s.max_adds_per_week == max_adds
    assert s.scoring_type == scoring_type
    assert s.faab is faab
    assert s.lineup_effective == "today"
    assert s.categories == (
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
    assert (s.current_week, s.week_start, s.week_end) == (
        6,
        date(2026, 11, 23),
        date(2026, 11, 29),
    )


def test_parse_settings_details():
    s = parsers.parse_settings(load("settings_52201.html"), "52201", WEEK6)
    assert s.name == "League 1"
    assert s.waiver_type == "FAB w/ Continual rolling list tiebreak"
    assert s.roster_slots == {
        "PG": 1, "SG": 1, "G": 1, "SF": 1, "PF": 1, "F": 1, "C": 1,
        "Util": 3, "BN": 3, "IL": 1,
    }  # fmt: skip
    snake = parsers.parse_settings(load("settings_58801.html"), "58801", WEEK6)
    assert snake.roster_slots["Util"] == 1
    assert snake.roster_slots["BN"] == 5
    assert snake.waiver_type is not None
    assert "FAB" not in snake.waiver_type


@pytest.mark.parametrize(
    ("league_id", "statuses", "direct"),
    [
        ("52201", ("INJ", "O", "OFS"), True),
        ("220201", ("INJ", "O", "OFS"), True),
        ("250501", ("INJ", "O", "OFS"), True),
        ("55501", ("INJ", "O", "OFS", "Q", "D"), False),
        ("58801", ("INJ", "O", "OFS", "Q", "D"), False),
    ],
)
def test_parse_settings_reads_the_il_rules(league_id, statuses, direct):
    s = parsers.parse_settings(load(f"settings_{league_id}.html"), league_id, WEEK6)
    assert (s.il_statuses, s.il_unknown, s.il_direct_add) == (statuses, (), direct)


def test_parse_settings_il_rules_missing_or_unknown():
    original = load("settings_55501.html")
    unknown = parsers.parse_settings(original.replace("Doubtful", "Tired"), "55501", WEEK6)
    assert unknown.il_statuses == ("INJ", "O", "OFS", "Q")
    assert unknown.il_unknown == ("Tired",)
    without = original.replace("IL-eligible statuses:", "Something else:").replace(
        "Allow injured players from waivers", "Something more"
    )
    s = parsers.parse_settings(without, "55501", WEEK6)
    assert (s.il_statuses, s.il_unknown, s.il_direct_add) == (None, (), None)


def test_parse_settings_rejects_other_scoring_type():
    html = load("settings_52201.html").replace("Head-to-Head - One Win", "Season Points")
    with pytest.raises(ParseError, match="Scoring Type"):
        parsers.parse_settings(html, "52201", WEEK6)


def test_parse_settings_lineup_effective_tomorrow():
    html = load("settings_52201.html").replace("Daily - Today", "Daily - Tomorrow")
    s = parsers.parse_settings(html, "52201", WEEK6)
    assert s.lineup_effective == "tomorrow"


def test_parse_settings_max_adds_not_a_number_is_an_error():
    original = load("settings_52201.html")
    head, label, tail = original.partition("Max Acquisitions per Week:")
    html = head + label + tail.replace("<b>5</b>", "<b>No maximum</b>", 1)
    assert html != original  # the replacement hit its target
    with pytest.raises(ParseError, match="Max Acquisitions per Week"):
        parsers.parse_settings(html, "52201", WEEK6)


def test_parse_matchup():
    m = parsers.parse_matchup(load("matchup_52201.html"), "52201", moves_used=2)
    assert m.league_id == "52201"
    assert m.week == 6
    assert m.opponent_team_id == "13"
    assert m.opponent_name == "Team 2"
    assert m.moves_used == 2
    assert m.my_totals == StatLine(
        fgm=48,
        fga=120,
        ftm=22,
        fta=28,
        tpm=24,
        pts=142,
        reb=43,
        ast=35,
        stl=12,
        blk=8,
        to=17,
    )
    assert m.opp_totals == StatLine(
        fgm=42,
        fga=81,
        ftm=14,
        fta=17,
        tpm=16,
        pts=114,
        reb=41,
        ast=23,
        stl=4,
        blk=6,
        to=11,
    )
    assert (m.cats_won, m.cats_lost) == (6, 3)


def test_parse_matchup_games_remaining():
    m = parsers.parse_matchup(load("matchup_52201.html"), "52201", moves_used=0)
    assert (m.my_games_played, m.my_games_total, m.my_games_remaining) == (11, 38, 27)
    assert (m.opp_games_played, m.opp_games_total, m.opp_games_remaining) == (
        10,
        34,
        24,
    )


def _without_remaining_games(html: str) -> str:
    start = html.index('<div id="remaining-games"')
    # Drop the whole remaining-games block; the rest of the page is intact.
    end = html.index("</div>\n</div>", start) + len("</div>\n</div>")
    return html[:start] + html[end:]


def _without_score_row(html: str) -> str:
    # "vs" is the row header of the score row only; rename it out of the way.
    return html.replace(">vs</div></div></th>", ">v</div></div></th>")


def test_parse_matchup_past_week_without_extras_leaves_them_unset():
    html = _without_score_row(_without_remaining_games(load("matchup_52201.html")))
    m = parsers.parse_matchup(html, "52201", moves_used=0, current=False)
    assert m.my_games_remaining is None
    assert m.opp_games_total is None
    assert (m.cats_won, m.cats_lost) == (None, None)
    assert m.my_totals.pts == 142


def test_parse_matchup_current_week_requires_remaining_games():
    html = _without_remaining_games(load("matchup_52201.html"))
    with pytest.raises(ParseError, match="remaining-games"):
        parsers.parse_matchup(html, "52201", moves_used=0)


def test_parse_matchup_current_week_requires_score_row():
    html = _without_score_row(load("matchup_52201.html"))
    assert html != load("matchup_52201.html")
    with pytest.raises(ParseError, match="score"):
        parsers.parse_matchup(html, "52201", moves_used=0)


def test_parse_matchup_future_week_reads_dashes_as_zero():
    # Before a week starts Yahoo shows "-" and "-/-" for every stat; the page
    # still names the opponent and counts each side's games for the week.
    m = parsers.parse_matchup(load("matchup_55501_future.html"), "55501", moves_used=0, current=False)
    assert m.week == 7
    assert (m.opponent_team_id, m.opponent_name) == ("3", "Team 2")
    zero = StatLine(fgm=0, fga=0, ftm=0, fta=0, tpm=0, pts=0, reb=0, ast=0, stl=0, blk=0, to=0)
    assert m.my_totals == zero
    assert m.opp_totals == zero
    assert (m.cats_won, m.cats_lost) == (0, 0)
    assert (m.my_games_played, m.my_games_total, m.my_games_remaining) == (0, 22, 22)
    assert (m.opp_games_played, m.opp_games_total, m.opp_games_remaining) == (
        0,
        23,
        23,
    )


def test_parse_matchup_rejects_text_that_is_not_a_dash():
    original = load("matchup_55501_future.html")
    html = original.replace(">-/-<", ">n/a<", 1)
    assert html != original  # the replacement hit its target
    with pytest.raises(ParseError, match="FGM/A"):
        parsers.parse_matchup(html, "55501", moves_used=0, current=False)


def test_parse_matchup_week():
    assert parsers.parse_matchup_week(load("matchup_52201.html")) == 6


@pytest.mark.parametrize("name", ["52201", "55501"])
def test_parse_team_week(name):
    assert parsers.parse_team_week(load(f"team_{name}.html")) == 6


def test_parse_settings_empty_league_name_is_an_error():
    original = load("settings_52201.html")
    head, label, tail = original.partition("League Name:")
    html = head + label + tail.replace("League 1", "&nbsp;", 1)
    assert html != original
    with pytest.raises(ParseError, match="League Name"):
        parsers.parse_settings(html, "52201", WEEK6)


@pytest.mark.parametrize(("name", "used", "cap"), [("52201", 2, 5), ("55501", 3, 7)])
def test_parse_adds_used(name, used, cap):
    assert parsers.parse_adds_used(load(f"team_{name}.html")) == (used, cap)


def test_parse_my_team_id():
    assert parsers.parse_my_team_id(load("matchup_52201.html"), "52201") == "9"


def test_parse_roster():
    roster = parsers.parse_roster(load("team_52201.html"))
    assert len(roster) == 14
    assert [e.slot for e in roster] == [
        "PG", "SG", "G", "SF", "PF", "F", "C", "Util", "Util", "Util",
        "BN", "BN", "BN", "IL",
    ]  # fmt: skip
    first = roster[0].player
    assert first.name == "De'Anthony Melton"
    assert first.yahoo_id == "6057"
    assert first.nba_team == "GSW"
    assert first.positions == ("PG", "SG")
    assert first.key == "deanthony melton|GSW"
    assert first.status is None
    il = roster[-1]
    assert il.slot == "IL"
    assert il.player.name == "Dejounte Murray"
    assert il.player.status == "O"
    assert il.player.nba_team == "NOP"
    assert roster[6].player.status == "D"
    assert roster[9].player.name == "Y. Konan Niederhäuser"


def test_parse_roster_skips_an_empty_slot():
    # Yahoo labels an unfilled slot "(Empty)" in a div.emptyplayer, with no name link.
    roster = parsers.parse_roster(load("team_55501_empty_slot.html"))
    assert len(roster) == 14
    assert "G" not in [e.slot for e in roster]
    assert roster[0].player.name == "Darius Acuff Jr."
    assert roster[-1].slot == "IL"


def test_parse_free_agents():
    fas = parsers.parse_free_agents(load("players_52201.html"), TODAY)
    assert len(fas) == 25
    first = fas[0]
    assert first.player.name == "Justin Champagnie"
    assert first.player.yahoo_id == "6632"
    assert first.player.nba_team == "WAS"
    assert first.player.status == "O"
    assert (first.on_waivers, first.waiver_clear) == (False, None)
    martin = next(f for f in fas if f.player.name == "Caleb Martin")
    assert martin.on_waivers
    assert martin.waiver_clear == date(2026, 11, 26)
    assert martin.player.positions == ("SF", "PF")
    waivers = {f.player.name: f.waiver_clear for f in fas if f.on_waivers}
    assert waivers["Bennett Stirtz"] == date(2026, 11, 28)
    assert len(waivers) == 6


def test_parse_free_agents_waiver_date_rolls_into_next_year():
    html = load("players_52201.html").replace("W (Nov 26)", "W (Jan 2)")
    fas = parsers.parse_free_agents(html, date(2026, 12, 30))
    clears = {f.waiver_clear for f in fas if f.on_waivers}
    assert date(2027, 1, 2) in clears


def test_parse_taken_players():
    rostered = parsers.parse_taken_players(load("players_taken_55501.html"))
    assert len(rostered) == 25
    first = rostered[0]
    assert (first.player.name, first.player.nba_team, first.player.positions) == ("Victor Wembanyama", "SAS", ("C",))
    assert first.player.yahoo_id == "10094"
    assert parsers.has_next_page(load("players_taken_55501.html"))


def test_parse_taken_players_reads_each_players_fantasy_team():
    rostered = parsers.parse_taken_players(load("players_taken_55501.html"))
    # The Roster Status link, not the drop or trade links beside it.
    assert (rostered[0].team_id, rostered[0].team_name) == ("6", "Team 6")
    assert (rostered[1].team_id, rostered[1].team_name) == ("4", "Team 7")
    assert len({r.team_id for r in rostered}) > 5


@pytest.mark.parametrize(
    "cell",
    [
        "Team 6",  # no link
        '<a href="/nba/55501/6">Team 6</a><a href="/nba/55501/4">Team 7</a>',  # two teams
        '<a href="/nba/55501/6"> </a>',  # no name
    ],
)
def test_parse_taken_players_needs_one_named_fantasy_team_link_per_row(cell):
    html = load("players_taken_55501.html").replace('<a href="/nba/55501/6">Team 6</a>', cell, 1)
    with pytest.raises(ParseError, match="fantasy team link"):
        parsers.parse_taken_players(html)


def test_parse_taken_players_needs_rows_and_the_roster_status_column():
    html = load("players_taken_55501.html")
    with pytest.raises(ParseError, match="Roster Status"):
        parsers.parse_taken_players(html.replace("Roster Status", "Owner"))
    with pytest.raises(ParseError, match="no rows"):
        parsers.parse_taken_players(_without_player_rows(html))


def test_has_next_page():
    html = load("players_52201.html")
    assert parsers.has_next_page(html)
    last = re.sub(r'<a href="[^"]*">(Next 25)</a>', r"\1", html)
    assert last != html
    assert not parsers.has_next_page(last)


@pytest.mark.parametrize(
    "call",
    [
        lambda h: parsers.parse_league_list(h),
        lambda h: parsers.parse_week(h),
        lambda h: parsers.parse_settings(h, "52201", WEEK6),
        lambda h: parsers.parse_matchup(h, "52201", moves_used=0),
        lambda h: parsers.parse_adds_used(h),
        lambda h: parsers.parse_my_team_id(h, "52201"),
        lambda h: parsers.parse_matchup_week(h),
        lambda h: parsers.parse_team_week(h),
        lambda h: parsers.parse_roster(h),
        lambda h: parsers.parse_free_agents(h, TODAY),
    ],
)
def test_parse_error_on_layout_change(call):
    with pytest.raises(ParseError):
        call("<html></html>")


def test_parse_error_names_page_and_detail():
    with pytest.raises(ParseError) as exc:
        parsers.parse_roster("<html></html>")
    assert exc.value.page == "team"
    assert "statTable0" in exc.value.detail


def _without_player_rows(html: str) -> str:
    head, sep, rest = html.partition("<table")
    table, end, tail = rest.partition("</table>")
    table = re.sub(r"<tbody>.*</tbody>", "<tbody></tbody>", table, flags=re.DOTALL)
    return head + sep + table + end + tail


def test_empty_waivers_page_is_an_empty_list():
    html = _without_player_rows(load("players_52201.html"))
    assert parsers.parse_free_agents(html, TODAY, allow_empty=True) == []
    with pytest.raises(ParseError, match="no rows"):
        parsers.parse_free_agents(html, TODAY)


def test_empty_table_without_filter_form_is_still_a_parse_error():
    html = _without_player_rows(load("players_52201.html"))
    html = html.replace('name="status"', 'name="other"')
    with pytest.raises(ParseError):
        parsers.parse_free_agents(html, TODAY, allow_empty=True)


def test_live_empty_waivers_page_is_an_empty_list():
    html = load("waivers_empty_220201.html")
    assert parsers.parse_free_agents(html, TODAY, allow_empty=True) == []
    with pytest.raises(ParseError):
        parsers.parse_free_agents(html, TODAY)


def test_no_table_and_no_empty_state_text_is_a_parse_error():
    html = load("waivers_empty_220201.html").replace("No players found", "Oops")
    with pytest.raises(ParseError):
        parsers.parse_free_agents(html, TODAY, allow_empty=True)


def test_empty_state_text_outside_the_players_table_container_is_not_enough():
    html = load("waivers_empty_220201.html").replace('id="players-table"', 'id="other-table"')
    with pytest.raises(ParseError):
        parsers.parse_free_agents(html, TODAY, allow_empty=True)


# --- players page in a projection view --------------------------------------

# Wembanyama's GP* cell, the first row of the taken projection fixture.
_FIRST_GP = "<div>58.4</div>"


def test_projected_per_game_line_is_each_total_over_the_projected_games():
    rows = parsers.parse_projections(load("projections_ros_taken_52201.html"), "S_PSR")
    player, projection = rows[0].player, rows[0].projection
    assert player.key == "victor wembanyama|SAS"
    # By hand from the fixture's row: GP* 58.4, 615/1,139 FGM/A, 318/407 FTM/A,
    # 113 3PTM, 1663 PTS, 694 REB, 186 AST, 71 ST, 215 BLK, 127 TO.
    assert projection is not None
    assert projection.games == 58.4
    totals = StatLine(fgm=615, fga=1139, ftm=318, fta=407, tpm=113, pts=1663, reb=694, ast=186, stl=71, blk=215, to=127)
    for name, total in vars(totals).items():
        assert getattr(projection.per_game, name) == pytest.approx(total / 58.4), name
    assert projection.per_game.pts == pytest.approx(28.476, abs=1e-3)


@pytest.mark.parametrize(
    ("name", "view", "games", "pts"),
    [
        ("projections_ros_52201.html", "S_PSR", 61.4, 434),  # Leaky Black
        ("projections_next7_52201.html", "S_PS7", 2.0, 30.2),  # Kyle Kuzma
    ],
)
def test_parse_projections_reads_every_row_of_each_view(name, view, games, pts):
    html = load(name)
    rows = parsers.parse_projections(html, view)
    assert [r.player for r in rows] == [fa.player for fa in parsers.parse_free_agents(html, TODAY)]
    assert all(r.projection is not None for r in rows)
    first = rows[0].projection
    assert first is not None
    assert first.games == games
    assert first.per_game.pts == pytest.approx(pts / games)


@pytest.mark.parametrize(
    ("name", "view", "shown"),
    [
        ("players_52201.html", "S_PSR", "S_AS_2026"),  # Season (avg): per-game averages
        ("projections_next7_52201.html", "S_PSR", "S_PS7"),
        ("projections_ros_52201.html", "S_PS7", "S_PSR"),
    ],
)
def test_parse_projections_refuses_a_page_in_another_stat_view(name, view, shown):
    with pytest.raises(ParseError, match=f"stat view is '{shown}'"):
        parsers.parse_projections(load(name), view)


def test_parse_projections_takes_only_a_projection_view():
    with pytest.raises(ValueError, match="view must be one of"):
        parsers.parse_projections(load("players_52201.html"), "S_AS_2026")


@pytest.mark.parametrize("gp", ["0", "-"])
def test_a_row_with_no_projected_games_has_no_projection(gp):
    html = load("projections_ros_taken_52201.html").replace(_FIRST_GP, f"<div>{gp}</div>", 1)
    rows = parsers.parse_projections(html, "S_PSR")
    assert rows[0].player.key == "victor wembanyama|SAS"
    assert rows[0].projection is None
    assert rows[1].projection is not None


def test_parse_projections_needs_the_selected_view_the_games_column_full_rows_and_a_row():
    html = load("projections_ros_taken_52201.html")
    with pytest.raises(ParseError, match="selected stat view"):
        parsers.parse_projections(html.replace('<option value="S_PSR" selected="">', '<option value="S_PSR">'), "S_PSR")
    with pytest.raises(ParseError, match="'GP\\*' column"):
        parsers.parse_projections(html.replace("GP*", "GP"), "S_PSR")
    short = re.sub(re.escape(_FIRST_GP) + r"</td>.*?</tr>", _FIRST_GP + "</td></tr>", html, count=1, flags=re.DOTALL)
    with pytest.raises(ParseError, match="Victor Wembanyama: row has fewer cells"):
        parsers.parse_projections(short, "S_PSR")
    with pytest.raises(ParseError, match="no rows"):
        parsers.parse_projections(_without_player_rows(html), "S_PSR")


# --- league home and transactions ----------------------------------------------


def test_parse_standings_moves_reads_every_team():
    teams = parsers.parse_standings_moves(load("league_90001.html"), "90001")
    assert len(teams) == 16
    assert teams[0] == parsers.TeamMoves("4", "Team 5", 33)
    assert {t.team_id: t.moves for t in teams}["14"] == 4
    assert {t.team_id: t.moves for t in teams}["3"] == 45


def test_parse_standings_moves_without_the_column_raises():
    html = load("league_90001.html").replace(">Moves<", ">Trades<")
    with pytest.raises(ParseError, match="Moves"):
        parsers.parse_standings_moves(html, "90001")


def test_parse_standings_moves_without_the_table_raises():
    with pytest.raises(ParseError, match="standingstable"):
        parsers.parse_standings_moves("<html><body></body></html>", "90001")


def test_parse_standings_moves_with_a_short_row_raises():
    html = re.sub(r'<td class="Ta-c Px-sm last">.*?</td>', "", load("league_90001.html"), count=1, flags=re.DOTALL)
    with pytest.raises(ParseError, match="fewer cells"):
        parsers.parse_standings_moves(html, "90001")


def test_parse_standings_moves_with_no_teams_raises():
    html = re.sub(r"<tbody>.*</tbody>", "<tbody></tbody>", load("league_90001.html"), flags=re.DOTALL)
    with pytest.raises(ParseError, match="no teams"):
        parsers.parse_standings_moves(html, "90001")


def test_parse_adds_reads_each_row_newest_first():
    adds, more = parsers.parse_adds(load("adds_90001.html"), "90001", date(2026, 12, 5))
    assert more is True
    assert len(adds) == 24
    assert {a.team_id for a in adds} == {"16"}
    assert adds[0] == parsers.TeamAdd("16", date(2026, 12, 5), 1)
    assert adds[-1].on == date(2026, 10, 31)
    # the week from Monday Nov 30: the rows of Dec 1, 4 and 5
    assert sum(a.players for a in adds if a.on >= date(2026, 11, 30)) == 3


def test_parse_adds_with_only_a_previous_link_has_no_next_page():
    html = load("adds_90001.html").replace("Next 25", "Previous 25")
    _, more = parsers.parse_adds(html, "90001", date(2026, 12, 5))
    assert more is False


def test_parse_adds_without_a_next_link_says_so():
    html = re.sub(r"<a [^>]*count=[^>]*>.*?</a>", "", load("adds_90001.html"), flags=re.DOTALL)
    _, more = parsers.parse_adds(html, "90001", date(2026, 12, 5))
    assert more is False


def test_parse_adds_dates_a_december_row_in_january_to_last_year():
    adds, _ = parsers.parse_adds(load("adds_90001.html"), "90001", date(2027, 1, 3))
    assert adds[0].on == date(2026, 12, 5)


def test_parse_adds_with_no_rows_raises_rather_than_reading_zero():
    html = re.sub(r"<tr>.*</tr>", "", load("adds_90001.html"), flags=re.DOTALL)
    with pytest.raises(ParseError, match="no rows"):
        parsers.parse_adds(html, "90001", date(2026, 12, 5))


def test_parse_adds_keeps_a_row_the_accounts_clock_dates_tomorrow_in_this_year():
    # a European account past midnight while the US Eastern day is still Dec 4
    adds, _ = parsers.parse_adds(load("adds_90001.html"), "90001", date(2026, 12, 4))
    assert adds[0].on == date(2026, 12, 5)


@pytest.mark.parametrize(
    ("today", "stamp", "expected"),
    [
        (date(2026, 12, 31), "Jan 1, 2:00 am", date(2027, 1, 1)),
        (date(2026, 12, 3), "Dec 5, 10:43 am", date(2025, 12, 5)),
        (date(2029, 1, 5), "Feb 29, 9:00 am", date(2028, 2, 29)),
    ],
)
def test_parse_adds_picks_the_latest_year_not_after_tomorrow(today, stamp, expected):
    html = load("adds_90001.html").replace("Dec 5, 10:43 am", stamp, 1)
    adds, _ = parsers.parse_adds(html, "90001", today)
    assert adds[0].on == expected


def test_parse_adds_counts_every_player_a_row_adds():
    icon = 'title="Added Player">'
    html = load("adds_90001.html").replace(icon, icon + '</span><span class="F-icon" title="Added Player">', 1)
    adds, _ = parsers.parse_adds(html, "90001", date(2026, 12, 5))
    assert adds[0].players == 2


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('title="Added Player"', 'title="Dropped Player"', "no added player"),
        ("F-timestamp", "F-other", "transaction time"),
        ("Tst-team-name", "Tst-other", "transaction's team"),
        ("/nba/90001/16", "/nba/90001/x", "no team id"),
        ("/nba/90001/16", "/nba/90002/16", "no team id"),
        ("Dec 5, 10:43 am", "Dec 5, 10:43 am (edited)", "unreadable transaction time"),
        ("Dec 5, 10:43 am", "Today, 10:43 am", "unreadable transaction time"),
        ("Dec 5, 10:43 am", "Feb 30, 10:43 am", "no such day"),
        ("Dec 5, 10:43 am", "Xyz 5, 10:43 am", "unreadable transaction time"),
        ('class="Table Table-mid No-bdr Tst-transaction-table"', 'class="Table"', "transactions table"),
    ],
)
def test_parse_adds_raises_on_a_layout_it_cannot_read(old, new, message):
    html = load("adds_90001.html").replace(old, new, 1)
    with pytest.raises(ParseError, match=message):
        parsers.parse_adds(html, "90001", date(2026, 12, 5))
