import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "sanitize_fixture.py"
spec = importlib.util.spec_from_file_location("sanitize_fixture", SCRIPT)
sanitize_fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sanitize_fixture)
sanitize = sanitize_fixture.sanitize

PLAYER = (
    '<table><tr><td class="player"><a class="name" '
    'href="https://sports.yahoo.com/nba/players/1">Jaylen Brown</a></td>'
    "<td>C</td><td>td stuff</td></tr></table>"
)


def page(body: str) -> str:
    return f"<html><head><title>L</title></head><body>{body}</body></html>"


def test_manager_named_like_a_player_keeps_the_player_name(capsys):
    out = sanitize(
        page(f'<span class="user-id">Brown</span>{PLAYER}<p>Brown said hi</p>'),
        "yahoo",
    )
    assert ">Jaylen Brown</a>" in out
    assert '<span class="user-id">Manager 1</span>' in out
    # The name also occurs in player text, so free text keeps it and a warning says so.
    assert "<p>Brown said hi</p>" in out
    assert "Brown" in capsys.readouterr().err


def test_short_nicknames_leave_markup_and_position_cells_alone(capsys):
    out = sanitize(
        page(f'<span class="user-id">C</span><span class="user-id">td</span>{PLAYER}<p>c td C</p>'),
        "yahoo",
    )
    assert "<td>C</td>" in out
    assert "<td>td stuff</td>" in out
    assert '<td class="player">' in out
    assert "<p>c td C</p>" in out
    assert '<span class="user-id">Manager 1</span>' in out
    assert '<span class="user-id">Manager 2</span>' in out
    assert "shorter than" in capsys.readouterr().err


def test_similar_names_are_different_managers():
    out = sanitize(
        page(
            '<span class="user-id">Al</span><span class="user-id">Alex</span>'
            '<a href="/profile/alex9">Alex</a><a href="/profile/al2">Al</a>'
        ),
        "yahoo",
    )
    assert '<span class="user-id">Manager 1</span><span class="user-id">Manager 2</span>' in out
    assert '<a href="/profile/manager-2">Manager 2</a>' in out
    assert '<a href="/profile/manager-1">Manager 1</a>' in out


def test_slugs_change_only_in_profile_urls():
    body = (
        '<span class="user-id">C</span><a href="/profile/c">View Profile</a>'
        '<span class="user-id">Brown</span><a href="/profile/brown">View Profile</a>'
        '<a href="/nba/x/brown">team brown</a><a href="https://sports.yahoo.com/nba">c</a>'
        "<b>c</b>"
    )
    out = sanitize(page(body), "yahoo")
    assert 'href="/profile/manager-1"' in out
    assert 'href="/profile/manager-2"' in out
    assert 'href="/nba/x/brown"' in out
    assert 'class="user-id"' in out
    assert "<b>c</b>" in out
    assert 'href="https://sports.yahoo.com/nba"' in out
    assert "/profile/c" not in out
    assert "/profile/brown" not in out


def test_slug_does_not_match_a_longer_slug():
    out = sanitize(
        page(
            '<a href="/profile/ab">Anna</a><a href="/profile/abc">Bella</a>'
            '<span class="user-id">Anna</span><span class="user-id">Bella</span>'
        ),
        "yahoo",
    )
    assert out.count("/profile/manager-1") == 1
    assert out.count("/profile/manager-2") == 1


def test_viewstate_blanked_but_field_count_kept():
    out = sanitize(
        page(
            '<input name="__VIEWSTATEFIELDCOUNT" value="17">'
            '<input name="__VIEWSTATE" value="secret0">'
            '<input name="__VIEWSTATE1" value="secret1">'
            '<input name="__EVENTVALIDATION" value="secret2">'
        ),
        "bbm",
    )
    assert 'name="__VIEWSTATEFIELDCOUNT" value="17"' in out
    assert 'name="__VIEWSTATE" value="X"' in out
    assert 'name="__VIEWSTATE1" value="X"' in out
    assert 'name="__EVENTVALIDATION" value="X"' in out
    assert "secret" not in out


def test_email_replaced_but_image_names_kept():
    out = sanitize(page('<p>mail me@secret.org</p><img src="chat@6x.png">'), "yahoo")
    assert "user@example.com" in out
    assert "secret.org" not in out
    assert "chat@6x.png" in out


@pytest.mark.parametrize(
    "markup",
    [
        '<a href="/x?crumb=abc123&amp;y=1">l</a>',
        '<a href="/x?y=1&amp;crumb=abc123">l</a>',
    ],
)
def test_crumb_value_replaced(markup):
    out = sanitize(page(markup), "yahoo")
    assert "crumb=X" in out
    assert "abc123" not in out
    assert "y=1" in out


def test_crumb_input_blanked_and_scripts_removed():
    out = sanitize(page('<input name="crumb" value="tok"><script>var a=1</script>'), "yahoo")
    assert 'name="crumb" value="X"' in out
    assert "<script" not in out


def bbm_table(own_titles: list[str], *, header: str = "<th>Own</th><th>Rank</th>") -> str:
    rows = "".join(
        f'<tr><td><span data-toggle="tooltip" title="{t}">&nbsp;</span></td><td>1</td></tr>' for t in own_titles
    )
    return f"<table><thead><tr>{header}</tr></thead><tbody>{rows}</tbody></table>"


def test_bbm_own_column_team_names_become_stable_generic_labels():
    out = sanitize(
        page(bbm_table(["Chyzio's Choice Team", "Quokka Five", "Chyzio's Choice Team"])),
        "bbm",
    )
    assert out.count('title="Team 1"') == 2  # the same team keeps its label
    assert out.count('title="Team 2"') == 1
    assert "Chyzio" not in out and "Quokka Five" not in out


def test_bbm_own_team_is_kept_and_does_not_use_up_a_label():
    out = sanitize(
        page(bbm_table(["Wombat City", "Manule", "wombat city"])),
        "bbm",
        keep_teams=["Wombat City"],
    )
    assert out.count('title="Wombat City"') == 1
    assert out.count('title="wombat city"') == 1  # kept, any case
    assert 'title="Team 1"' in out and "Manule" not in out


def test_bbm_other_titles_and_other_columns_are_left_alone():
    other = (
        "<table><thead><tr><th>Name</th></tr></thead><tbody><tr><td>"
        '<span title="New Contract">x</span></td></tr></tbody></table>'
    )
    own_with_tip = (
        "<table><thead><tr><th>Rank</th><th>Own</th></tr></thead><tbody><tr>"
        '<td><span title="Rank tip">1</span></td>'
        '<td><span title="Some Team">&nbsp;</span></td></tr></tbody></table>'
    )
    out = sanitize(page(other + own_with_tip), "bbm")
    assert 'title="New Contract"' in out  # not an Own table
    assert 'title="Rank tip"' in out  # not the Own column
    assert 'title="Team 1"' in out and "Some Team" not in out


def test_yahoo_pages_do_not_get_own_team_relabelling():
    out = sanitize(page(bbm_table(["Some Team"])), "yahoo")
    assert 'title="Some Team"' in out


def test_yahoo_players_filter_team_names_become_generic_labels():
    select = (
        '<select name="fteam" id="fteamselect">'
        '<option value="NONE" selected>No Team Selected</option>'
        '<option value="6">Action Hank</option>'
        '<option value="9">Wombat City</option>'
        "</select>"
    )
    out = sanitize(page(select), "yahoo")
    assert "No Team Selected" in out
    assert ">Team 1<" in out and ">Team 2<" in out
    assert "Action Hank" not in out and "Wombat" not in out
    assert ">Action Hank<" in sanitize(page(select), "bbm")  # yahoo only


YAHOO_LEAGUE_PAGE = (
    "<html><head><title>Quokka Cup - Wombat City | Fantasy Basketball</title></head>"
    "<body>"
    '<h3><a href="/nba/123">Quokka Cup</a></h3>'
    '<a href="https://basketball.fantasysports.yahoo.com/nba/123/9">Wombat City</a>'
    '<a href="/nba/123/4/team?date=2026-11-25&amp;week=6">Emu Gang</a>'
    '<a href="/nba/123/9?stat1=S&amp;stat2=D">Today</a>'
    '<a href="/nba/123/9/team">\ue003</a>'
    '<span class="Nowrap">Wombat City</span>'
    "<caption>Wombat City's Players roster</caption>"
    '<img alt="Emu Gang" src="x.png">'
    '<select name="fteam"><option value="NONE">No Team Selected</option>'
    '<option value="4">Emu Gang</option><option value="7">Dingo Dogs</option></select>'
    "</body></html>"
)


def test_yahoo_league_and_team_names_become_league_n_and_team_n():
    out = sanitize(YAHOO_LEAGUE_PAGE, "yahoo")
    for name in ("Quokka", "Wombat", "Emu", "Dingo"):
        assert name not in out, name
    assert "<title>League 1 - Team 1 | Fantasy Basketball</title>" in out
    assert '<a href="/nba/90001">League 1</a>' in out
    assert ">Team 1</a>" in out and ">Team 2</a>" in out  # own team, opponent
    assert ">Today</a>" in out  # a stat tab of the team page, not a team
    assert "Team 1's Players roster" in out
    assert 'alt="Team 2"' in out
    assert '<option value="4">Team 2</option>' in out  # same team, same label
    assert '<option value="7">Team 3</option>' in out
    assert "No Team Selected" in out


def test_yahoo_settings_league_name_and_custom_url():
    rows = (
        '<table id="settings-table">'
        "<tr><td>League Name:</td><td><b>Quokka Cup</b></td></tr>"
        "<tr><td>Custom League URL:</td><td><b>"
        "https://basketball.fantasysports.yahoo.com/league/quokkacup</b></td></tr>"
        "<tr><td>Draft Type:</td><td><b>Live Standard Draft</b></td></tr>"
        "</table>"
    )
    out = sanitize(page(rows), "yahoo")
    assert "<b>League 1</b>" in out
    assert "quokka" not in out.lower()
    assert "fantasysports.yahoo.com/league/example" in out
    assert "<b>Live Standard Draft</b>" in out


def test_team_name_never_touches_player_names():
    body = f'<a href="/nba/123/4">Jaylen Brown</a>{PLAYER}<p>Jaylen Brown</p>'
    out = sanitize(page(body), "yahoo")
    assert '<a href="/nba/90001/4">Team 1</a>' in out
    assert ">Jaylen Brown</a></td>" in out  # the player link
    assert "<p>Team 1</p>" in out


def test_sanitize_is_idempotent_and_keeps_existing_placeholders():
    once = sanitize(YAHOO_LEAGUE_PAGE, "yahoo")
    assert sanitize(once, "yahoo") == once
    mixed = page(
        '<select name="fteam"><option value="NONE">No Team Selected</option>'
        '<option value="1">Team 2</option><option value="2">Emu Gang</option>'
        '<option value="3">Team 1</option></select>'
    )
    out = sanitize(mixed, "yahoo")
    assert '<option value="1">Team 2</option>' in out
    assert '<option value="2">Team 3</option>' in out
    assert '<option value="3">Team 1</option>' in out


def test_name_map_fixes_labels_across_pages():
    out = sanitize(
        YAHOO_LEAGUE_PAGE,
        "yahoo",
        name_map={"Quokka Cup": "League 4", "Emu Gang": "Team 1"},
    )
    assert '<a href="/nba/90001">League 4</a>' in out
    assert ">Team 1</a>" in out and "<title>League 4 - Team 2 |" in out
    assert "Emu" not in out


BBM_LEAGUE_SELECT = (
    '<span class="bm-custom-select-value">_1. Quokka Cup  (Yahoo!)</span>'
    '<div data-value="1001" class="bm-custom-select-option selected">'
    "_1. Quokka Cup  (Yahoo!)</div>"
    '<select name="pageTitleRowLeague">'
    '<option value="1001" selected="selected">_1. Quokka Cup  (Yahoo!)</option>'
    '<option value="41234">_2. I Liga Emu$  (Yahoo!)</option>'
    '<option value="1003">1. dingoroto  (Yahoo!)</option>'
    "</select>"
)


def test_bbm_league_options_get_synthetic_values_and_keep_ordinals():
    out = sanitize(page(BBM_LEAGUE_SELECT), "bbm")
    for name in ("Quokka", "Emu", "dingo"):
        assert name not in out, name
    for value in ("1001", "41234", "1003"):
        assert value not in out, value
    assert '<option value="90001" selected="selected">_1. League 1  (Yahoo!)</option>' in out
    assert '<option value="90002">_2. League 2  (Yahoo!)</option>' in out
    assert '<option value="90003">1. League 3  (Yahoo!)</option>' in out
    assert '<span class="bm-custom-select-value">_1. League 1  (Yahoo!)</span>' in out
    assert sanitize(out, "bbm") == out


def test_bbm_owner_column_uses_the_own_column_labels():
    table = (
        "<table><thead><tr><th>Own</th><th>Owner</th><th>Name</th></tr></thead><tbody>"
        '<tr><td><span title="Wombat City">&nbsp;</span></td><td>Wombat City</td>'
        "<td>A</td></tr>"
        "<tr><td></td><td>Emu Gang</td><td>B</td></tr>"
        "<tr><td></td><td></td><td>C</td></tr>"
        "</tbody></table>"
    )
    out = sanitize(page(table), "bbm")
    assert 'title="Team 1"' in out
    assert "<td>Team 1</td>" in out and "<td>Team 2</td>" in out
    assert "Wombat" not in out and "Emu" not in out


def test_cli_map_option(tmp_path):
    src, dst = tmp_path / "in.html", tmp_path / "out.html"
    src.write_text(YAHOO_LEAGUE_PAGE, encoding="utf-8")
    sanitize_fixture.main(["yahoo", str(src), str(dst), "--map", "Quokka Cup=League 5"])
    assert '<a href="/nba/90001">League 5</a>' in dst.read_text(encoding="utf-8")


def test_yahoo_team_page_title_names_the_league_and_own_team():
    html = (
        "<html><head><title>Quokka Cup - Wombat City | Fantasy Basketball | Yahoo!"
        "</title></head><body>"
        '<span class="F-reset Nowrap">Wombat City</span>'
        '<a href="/nba/123/4/team?date=2026-11-25">Emu Gang</a></body></html>'
    )
    out = sanitize(html, "yahoo")
    assert "<title>League 1 - Team 1 | Fantasy Basketball | Yahoo!</title>" in out
    assert '<span class="F-reset Nowrap">Team 1</span>' in out
    assert ">Team 2</a>" in out


def test_mapped_names_are_replaced_even_where_no_rule_finds_them():
    out = sanitize(page("<p>Go Wombat City!</p>"), "bbm", name_map={"Wombat City": "Team 7"})
    assert "<p>Go Team 7!</p>" in out


YAHOO_LEAGUE_IDS_PAGE = page(
    '<a href="/nba/48213">Home</a>'
    '<a href="https://basketball.fantasysports.yahoo.com/nba/48213/6/team?week=2">Mine</a>'
    '<a href="https://sports.yahoo.com/nba/players/48213">A player</a>'
    '<a href="/x?redir=https%3A%2F%2Fbasketball.fantasysports.yahoo.com%2Fnba%2F48213%2Fplayers">P</a>'
    '<a href="/report?tid=6&amp;lid=48213&amp;crumb=abc">Report</a>'
    '<form><input type="hidden" name="lid" value="48213"></form>'
    '<div data-league-id="48213" data-key="nba.l.48213.t.6"></div>'
    '<span data-json=\'{"league_id":"48213","team_key":"466.l.48213.t.6"}\'></span>'
    '<span data-json=\'{"leagueId":"123"}\'></span>'
    '<a name="w-48213-6014">watch</a>'
    "<table><tr><td>League ID:</td><td><b>48213</b></td></tr></table>"
    '<a href="/nba/123/4">Other league</a>'
    "<table><tr><td>123</td><td>1482130</td></tr></table>"
)


def test_yahoo_league_ids_become_synthetic_ids_everywhere():
    out = sanitize(YAHOO_LEAGUE_IDS_PAGE, "yahoo")
    assert '<a href="/nba/90001">League 1</a>' in out
    assert "yahoo.com/nba/90001/6/team?week=2" in out
    assert "%2Fnba%2F90001%2Fplayers" in out
    assert "lid=90001&amp;crumb=X" in out
    assert 'name="lid" value="90001"' in out
    assert 'data-league-id="90001" data-key="nba.l.90001.t.6"' in out
    assert "&quot;league_id&quot;:&quot;90001&quot;,&quot;team_key&quot;:&quot;466.l.90001.t.6" in out
    assert "&quot;leagueId&quot;:&quot;90002&quot;" in out  # a short id, found by its key
    assert 'name="w-90001-6014"' in out  # a long id is replaced wherever it occurs
    assert "<b>90001</b>" in out
    assert '<a href="/nba/90002/4">' in out  # the second league, a short id
    # A short id is a plain number elsewhere; numbers that only contain an id are not it.
    assert "<td>123</td><td>1482130</td>" in out
    assert "sports.yahoo.com/nba/players/48213" not in out  # long: the same number anywhere
    assert sanitize(out, "yahoo") == out


def test_league_id_map_fixes_ids_across_pages():
    out = sanitize(YAHOO_LEAGUE_IDS_PAGE, "yahoo", id_map={"123": "90001", "48213": "90007"})
    assert '<a href="/nba/90007">League 1</a>' in out
    assert '<a href="/nba/90001/4">' in out
    again = sanitize(out, "yahoo", id_map={"123": "90001", "48213": "90007"})
    assert again == out  # pinned synthetic ids keep their value
    partly = sanitize(YAHOO_LEAGUE_IDS_PAGE, "yahoo", id_map={"123": "90001"})
    assert '<a href="/nba/90002">League 1</a>' in partly  # 90001 is taken by the pin
    assert '<a href="/nba/90001/4">' in partly


def test_a_real_id_equal_to_a_synthetic_id_is_replaced_once():
    html = page('<a href="/nba/48213">A</a><a href="/nba/90001">B</a><p>90001 48213</p>')
    out = sanitize(html, "yahoo")
    assert '<a href="/nba/90001">League 1</a><a href="/nba/90002">League 2</a>' in out
    assert "<p>90002 90001</p>" in out


def test_bbm_long_league_value_is_replaced_elsewhere_and_short_one_only_in_the_switch():
    switch = (
        '<div data-name="pageTitleRowLeague" class="bm-custom-select">'
        '<div data-value="1001" class="bm-custom-select-option">_1. Quokka Cup  (Yahoo!)</div>'
        '<div data-value="41234" class="bm-custom-select-option">_2. Emu Cup  (Yahoo!)</div></div>'
        '<select name="pageTitleRowLeague"><option value="1001">_1. Quokka Cup  (Yahoo!)</option>'
        '<option value="41234" selected="selected">_2. Emu Cup  (Yahoo!)</option></select>'
        '<select name="other"><option value="12">12 games</option></select>'
        "<table><tr><td>1001</td><td>41234</td></tr></table>"
    )
    out = sanitize(page(switch), "bbm")
    assert '<div data-value="90001" class="bm-custom-select-option">_1. League 1  (Yahoo!)</div>' in out
    assert '<div data-value="90002" class="bm-custom-select-option">_2. League 2  (Yahoo!)</div>' in out
    assert '<option value="90002" selected="selected">_2. League 2  (Yahoo!)</option>' in out
    assert '<option value="12">12 games</option>' in out
    assert "<td>1001</td><td>90002</td>" in out


def test_cli_map_id_option(tmp_path):
    src, dst = tmp_path / "in.html", tmp_path / "out.html"
    src.write_text(YAHOO_LEAGUE_PAGE, encoding="utf-8")
    sanitize_fixture.main(["yahoo", str(src), str(dst), "--map-id", "123=90004"])
    assert '<a href="/nba/90004">League 1</a>' in dst.read_text(encoding="utf-8")


@pytest.mark.parametrize("pair", ["123", "123=League 4", "abc=90004"])
def test_cli_map_id_needs_two_numbers(tmp_path, pair):
    src, dst = tmp_path / "in.html", tmp_path / "out.html"
    src.write_text(YAHOO_LEAGUE_PAGE, encoding="utf-8")
    with pytest.raises(SystemExit):
        sanitize_fixture.main(["yahoo", str(src), str(dst), "--map-id", pair])
    assert not dst.exists()


# One shape per page, with a short id: below the long-id rule, so only that shape finds it.
SHORT_ID_SHAPES = [
    ('<a href="/x?u=https%3A%2F%2Fexample.com%2Fnba%2F4321%2Fplayers">P</a>', "%2Fnba%2F90001%2Fplayers"),
    ('<a href="/report?tid=6&amp;lid=4321&amp;x=1">R</a>', ";lid=90001&amp;"),
    ('<form><input type="hidden" name="lid" value="4321"></form>', 'name="lid" value="90001"'),
    ('<div data-key="nba.l.4321.t.6"></div>', 'data-key="nba.l.90001.t.6"'),
    ('<div data-key="466.l.4321.t.6"></div>', 'data-key="466.l.90001.t.6"'),
    ('<div data-league-id="4321"></div>', 'data-league-id="90001"'),
    (
        '<table id="settings-table"><tr><td>League ID#:</td>\n  <td><b>4321<b></b></b></td></tr></table>',
        "<b>90001<b></b></b>",
    ),
]


@pytest.mark.parametrize(("body", "expected"), SHORT_ID_SHAPES)
def test_each_yahoo_league_id_shape_finds_a_short_id_on_its_own(body, expected):
    out = sanitize(page(body + "<p>4321 points</p>"), "yahoo")
    assert expected in out
    assert "<p>4321 points</p>" in out  # a short id is a plain number anywhere else


def test_settings_page_league_id_cell_is_replaced_without_any_league_link():
    rows = (
        '<table id="settings-table">'
        "<tr><td>League ID#:</td>\n<td><b>48213<b></b></b></td></tr>"
        "<tr><td>League Name:</td><td><b>Quokka Cup</b></td></tr>"
        "</table><p>Invite friends to league 48213.</p>"
    )
    out = sanitize(page(rows), "yahoo")
    assert "48213" not in out
    assert "<b>90001<b></b></b>" in out
    assert "<p>Invite friends to league 90001.</p>" in out  # long: the same id anywhere
    assert sanitize(out, "yahoo") == out


def test_bbm_custom_league_switch_alone_is_found():
    switch = (
        '<div data-name="pageTitleRowLeague" class="bm-custom-select">'
        '<div data-value="4321" class="bm-custom-select-option">_1. Quokka Cup  (Yahoo!)</div></div>'
        "<table><tr><td>4321</td></tr></table>"
    )
    out = sanitize(page(switch), "bbm")
    assert '<div data-value="90001" class="bm-custom-select-option">' in out
    assert "<td>4321</td>" in out
