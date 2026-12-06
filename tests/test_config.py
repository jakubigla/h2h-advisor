import re

import pytest

from h2h_advisor import paths
from h2h_advisor.config import load_config
from h2h_advisor.identity import normalize_name


def test_defaults_when_no_file(home):
    c = load_config()
    assert c.limits.yahoo_daily_pages == 250 and c.limits.bbm_daily_pages == 80
    assert c.ttl_s["matchup"] == 1200 and c.ttl_s["settings"] == 7 * 86400
    assert c.ttl_s["bbm_day"] == 3 * 3600 and c.ttl_s["bbm_ros"] == 12 * 3600
    assert c.ttl_s["espn_schedule"] == 12 * 3600


def test_never_drop_merges_global_and_league(home):
    paths.config_file().parent.mkdir(parents=True)
    paths.config_file().write_text(
        '[global]\nnever_drop=["Victor Wembanyama"]\n[league."123"]\nnever_drop=["Tyrese Haliburton"]\nstream_slots=5\n'
    )
    c = load_config()
    assert c.never_drop_for("123") == {"victor wembanyama", "tyrese haliburton"}
    assert c.never_drop_for("999") == {"victor wembanyama"}
    assert c.leagues["123"].stream_slots == 5


def test_paths_respect_env(home):
    assert paths.cache_db().is_relative_to(home)


def test_never_drop_uses_roster_name_normalisation(home):
    paths.config_file().parent.mkdir(parents=True)
    paths.config_file().write_text('[global]\nnever_drop=["Nikola Jokić", "Jaren Jackson Jr."]\n')
    c = load_config()
    assert c.never_drop_for("1") == {normalize_name("Nikola Jokic"), "jaren jackson"}


def _write(text):
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().write_text(text, encoding="utf-8")


def test_build_parsed_per_league(home):
    _write(
        '[league."123"]\nstream_slots=5\n'
        'build = { strong = ["BLK", "PTS"], punt = ["FG_PCT"], weak = ["REB"] }\n'
        '[league."456"]\nstream_slots=2\n'
    )
    c = load_config()
    assert c.leagues["123"].build == {"strong": ["BLK", "PTS"], "punt": ["FG_PCT"], "weak": ["REB"]}
    assert c.leagues["456"].build is None


def test_light_day_max_games(home):
    assert load_config().light_day_max_games == 4
    _write("[global]\nlight_day_max_games=6\n")
    assert load_config().light_day_max_games == 6


@pytest.mark.parametrize("text", ['[global]\nnever_drop="Nikola Jokic"\n', '[league."1"]\nnever_drop="Nikola Jokic"\n'])
def test_never_drop_string_rejected(home, text):
    _write(text)
    with pytest.raises(ValueError, match="never_drop") as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


def test_bad_toml_error_names_file(home):
    _write("[global\nnever_drop = [")
    with pytest.raises(ValueError) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


def test_config_read_as_utf8(home):
    _write('[global]\nnever_drop=["Nikola Jokić"]\n')
    assert load_config().never_drop == ["Nikola Jokić"]


def test_bbm_league_id_per_league(home):
    _write('[league."123"]\nbbm_league_id = "4567"\n[league."456"]\nstream_slots=2\n')
    c = load_config()
    assert c.leagues["123"].bbm_league_id == "4567"
    assert c.leagues["456"].bbm_league_id is None


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ('[league."123"]\nstream_slot=5\n', "stream_slot"),
        ("[limits]\nyahoo_pages=10\n", "yahoo_pages"),
        ('[global]\nprojection = "bbm"\n', "projection"),
        # the misspelt table setup once proposed: it loaded as no leagues at all
        ('[leagues."123"]\npunt = ["FG_PCT"]\n', "leagues"),
    ],
)
def test_unknown_key_is_a_value_error_naming_file_and_key(home, text, key):
    _write(text)
    with pytest.raises(ValueError, match=key) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


@pytest.mark.parametrize(
    ("text", "where"),
    [
        ("global = 1\n", "[global]"),
        ('limits = "x"\n', "[limits]"),
        ("ttl_s = 3\n", "[ttl_s]"),
        ("aliases = []\n", "[aliases]"),
        ("league = 2\n", "[league]"),
        # one league set as a value under [league] instead of its own [league."123"] table
        ('[league]\n"123" = 5\n', '[league."123"]'),
    ],
)
def test_a_table_set_as_a_plain_value_is_a_value_error_naming_it(home, text, where):
    _write(text)
    with pytest.raises(ValueError, match=re.escape(f"{where} must be a table")) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ("[global]\nnever_drop = 5\n", "[global] never_drop must be a list of names"),
        ('[league."123"]\nnever_drop = 5\n', "[league.123] never_drop must be a list of names"),
        ('[global]\nnever_drop = ["Nikola Jokic", 1]\n', "[global] never_drop must be a list of names"),
        ('[aliases]\n"Nic Claxton" = 1\n', '[aliases] "Nic Claxton" must be set to a player\'s name'),
        ('[aliases]\n"Nic Claxton" = { name = "Nicolas Claxton" }\n', '[aliases] "Nic Claxton" must be set'),
        ('[ttl_s]\nroster = "x"\n', "[ttl_s] roster must be a whole number of seconds"),
        ("[ttl_s]\nroster = 1.5\n", "[ttl_s] roster must be a whole number of seconds"),
        ("[ttl_s]\nroster = true\n", "[ttl_s] roster must be a whole number of seconds"),
        ("[ttl_s]\nrostr = 60\n", "[ttl_s] has unknown key(s) rostr"),
    ],
)
def test_a_value_of_the_wrong_type_in_a_table_is_a_value_error_naming_it(home, text, names):
    # each of these crashed with a TypeError or AttributeError, at load or at the first tool call
    _write(text)
    with pytest.raises(ValueError, match=re.escape(names)) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


@pytest.mark.parametrize(
    ("text", "names"),
    [
        # a number: an int or a float, never text or a boolean
        ('[global]\ndrop_margin = "x"\n', "[global] drop_margin must be a number, such as drop_margin = 0.25"),
        ("[global]\nrotation_mpg = true\n", "[global] rotation_mpg must be a number"),
        ('[global]\nrotation_gain_mpg = "3"\n', "[global] rotation_gain_mpg must be a number"),
        ('[limits]\ndelay_min_s = "x"\n', "[limits] delay_min_s must be a number, such as delay_min_s = 4.0"),
        ("[limits]\ndelay_max_s = [9]\n", "[limits] delay_max_s must be a number"),
        # a whole number: an int, never a float, text or a boolean
        ('[global]\nlight_day_max_games = "x"\n', "[global] light_day_max_games must be a whole number"),
        ("[global]\nlight_day_max_games = 4.5\n", "[global] light_day_max_games must be a whole number"),
        (
            '[league."1"]\nstream_slots = "x"\n',
            "[league.1] stream_slots must be a whole number, such as stream_slots = 2",
        ),
        ('[league."1"]\nmax_adds = 7.0\n', "[league.1] max_adds must be a whole number, such as max_adds = 7"),
        ('[limits]\nyahoo_daily_pages = "x"\n', "[limits] yahoo_daily_pages must be a whole number"),
        ("[limits]\nbbm_daily_pages = false\n", "[limits] bbm_daily_pages must be a whole number"),
        # text
        (
            '[league."1"]\nbbm_league_id = 1.5\n',
            '[league.1] bbm_league_id must be text, such as bbm_league_id = "30101"',
        ),
        ('[league."1"]\nbbm_league_id = true\n', "[league.1] bbm_league_id must be text"),
    ],
)
def test_a_setting_of_the_wrong_type_is_a_value_error_naming_it(home, text, names):
    # each of these loaded as written, to fail later at its first sum or comparison
    _write(text)
    with pytest.raises(ValueError, match=re.escape(names)) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


def test_a_number_setting_takes_a_whole_number_and_an_unquoted_bbm_league_id_is_its_text(home):
    _write(
        '[global]\ndrop_margin = 1\nrotation_mpg = 18\n[limits]\ndelay_min_s = 5\n[league."1"]\nbbm_league_id = 30101\n'
    )
    c = load_config()
    assert (c.drop_margin, c.rotation_mpg, c.limits.delay_min_s) == (1, 18, 5)
    assert c.leagues["1"].bbm_league_id == "30101"


def test_projection_source_defaults_to_yahoo(home):
    assert load_config().projections == "yahoo"
    _write("[global]\ndrop_margin = 0.3\n")
    assert load_config().projections == "yahoo"


@pytest.mark.parametrize("source", ["yahoo", "bbm"])
def test_projection_source_is_read_from_global(home, source):
    _write(f'[global]\nprojections = "{source}"\n')
    assert load_config().projections == source


def test_unknown_projection_source_is_an_error_naming_the_key(home):
    _write('[global]\nprojections = "espn"\n')
    with pytest.raises(ValueError, match=r"\[global\] projections .*'espn'") as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


def test_every_known_table_and_global_key_loads(home):
    _write(
        '[global]\nnever_drop = []\nprojections = "bbm"\ndrop_margin = 0.3\nlight_day_max_games = 5\n'
        "rotation_mpg = 22.0\nrotation_gain_mpg = 4.0\n"
        '[league."1"]\nstream_slots = 2\n[limits]\nyahoo_daily_pages = 100\n'
        '[ttl_s]\nroster = 60\n[aliases]\n"Nic Claxton" = "Nicolas Claxton"\n'
    )
    c = load_config()
    assert (c.projections, c.drop_margin, c.light_day_max_games) == ("bbm", 0.3, 5)
    assert (c.rotation_mpg, c.rotation_gain_mpg) == (22.0, 4.0)
    assert (c.leagues["1"].stream_slots, c.limits.yahoo_daily_pages, c.ttl_s["roster"]) == (2, 100, 60)
    assert c.aliases == {"Nic Claxton": "Nicolas Claxton"}


def test_presentation_defaults_to_console_without_a_theme(home):
    p = load_config().presentation
    assert (p.format, p.theme) == ("console", None)


def test_presentation_deck_with_a_theme_loads(home):
    _write('[presentation]\nformat = "deck"\ntheme = "Chicago Bulls"\n')
    p = load_config().presentation
    assert (p.format, p.theme) == ("deck", "Chicago Bulls")


@pytest.mark.parametrize(
    ("text", "match"),
    [
        ('[presentation]\nformat = "slides"\n', r"\[presentation\] format .*'slides'"),
        ('[presentation]\nformat = "deck"\n', r"\[presentation\] format = \"deck\" needs a theme"),
        ('[presentation]\nformat = "deck"\ntheme = "  "\n', r"needs a theme"),
        ("[presentation]\ntheme = 7\n", r"\[presentation\] theme must be text"),
        ('[presentation]\nformat = "deck"\ntheme = "Lakers"\npalette = "gold"\n', "palette"),
        ('presentation = "deck"\n', r"\[presentation\] must be a table"),
        ("presentation = 1\n", r"\[presentation\] must be a table"),
    ],
)
def test_bad_presentation_is_an_error_naming_the_key(home, text, match):
    _write(text)
    with pytest.raises(ValueError, match=match) as exc:
        load_config()
    assert str(paths.config_file()) in str(exc.value)


@pytest.mark.parametrize(
    ("theme", "name"),
    [
        ("Chicago Bulls", "chicago-bulls.json"),
        ("  Dark & Teal!! ", "dark-teal.json"),
        ("Łódź Kings", "łódź-kings.json"),
        ("!!!", "theme.json"),
    ],
)
def test_theme_file_is_one_file_per_theme_under_the_data_dir(home, theme, name):
    path = paths.theme_file(theme)
    assert path.name == name
    assert path.parent == home / ".local" / "share" / "h2h-advisor" / "themes"


def test_a_long_theme_still_gives_a_short_file_name(home):
    # a free-text theme can be a paragraph; a file name over 255 bytes would fail to write
    path = paths.theme_file("the deep navy and burnt orange of an old harbour at dusk " * 10)
    assert len(path.stem) == 64
