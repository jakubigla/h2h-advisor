import json
from datetime import date, timedelta

import pytest

from h2h_advisor import notes, paths
from h2h_advisor.notes import ALL_LEAGUES, DEFAULT_DAYS

TODAY = date(2026, 11, 26)


def test_no_file_means_no_notes(home):
    assert notes.load(paths.notes_file()) == []
    assert notes.active(paths.notes_file(), TODAY) == []


def test_add_defaults_to_two_weeks_and_round_trips(home):
    path = paths.notes_file()
    note = notes.add(path, "keep", "Backup Big", "57243", "starter is out: more minutes", TODAY)
    assert note.until == TODAY + timedelta(days=DEFAULT_DAYS)
    assert note.created == TODAY and note.id == 1
    assert notes.load(path) == [note]


def test_note_counts_through_its_last_day_then_expires(home):
    path = paths.notes_file()
    notes.add(
        path,
        "drop_first",
        "Bench Wing",
        "57243",
        "useless",
        TODAY,
        until=TODAY + timedelta(days=3),
    )
    assert [n.player for n in notes.active(path, TODAY + timedelta(days=3))] == ["Bench Wing"]
    assert notes.active(path, TODAY + timedelta(days=4)) == []


def test_active_filters_by_league_and_all_applies_everywhere(home):
    path = paths.notes_file()
    notes.add(path, "keep", "Shot Blocker", "57243", "blocks", TODAY)
    notes.add(path, "keep", "Victor Wembanyama", ALL_LEAGUES, "franchise", TODAY)
    assert {n.player for n in notes.active(path, TODAY, "57243")} == {
        "Shot Blocker",
        "Victor Wembanyama",
    }
    assert {n.player for n in notes.active(path, TODAY, "999")} == {"Victor Wembanyama"}


def test_a_new_note_on_the_same_player_and_league_replaces_the_old_one(home):
    path = paths.notes_file()
    notes.add(path, "keep", "Bench Wing", "57243", "upside", TODAY)
    newer = notes.add(path, "drop_first", "bench wing", "57243", "useless after all", TODAY)
    assert notes.load(path) == [newer]
    other_league = notes.add(path, "keep", "Bench Wing", "51347", "fine there", TODAY)
    assert notes.load(path) == [newer, other_league]


def test_expired_notes_are_pruned_on_write_and_ids_keep_growing(home):
    path = paths.notes_file()
    old = notes.add(
        path,
        "keep",
        "A",
        "1",
        "",
        TODAY - timedelta(days=30),
        until=TODAY - timedelta(days=1),
    )
    new = notes.add(path, "keep", "B", "1", "", TODAY)
    assert notes.load(path) == [new] and new.id > old.id


def test_remove_by_id(home):
    path = paths.notes_file()
    a = notes.add(path, "keep", "A", "1", "", TODAY)
    b = notes.add(path, "keep", "B", "1", "", TODAY)
    assert notes.remove(path, a.id) == a
    assert notes.load(path) == [b]
    assert notes.remove(path, 99) is None


@pytest.mark.parametrize(
    ("kind", "until", "message"),
    [
        ("never_drop", None, "kind must be"),
        ("keep", TODAY - timedelta(days=1), "already past"),
    ],
)
def test_bad_notes_are_refused(home, kind, until, message):
    with pytest.raises(ValueError, match=message):
        notes.add(paths.notes_file(), kind, "A", "1", "", TODAY, until=until)


def test_blank_player_is_refused(home):
    with pytest.raises(ValueError, match="player"):
        notes.add(paths.notes_file(), "keep", "  ", "1", "", TODAY)


def test_corrupt_file_names_the_path(home):
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match=str(path)):
        notes.load(path)


# -- week builds ---------------------------------------------------------------------


WEEK_END = date(2026, 12, 13)


def test_week_build_round_trips_and_counts_through_its_last_day(home):
    path = paths.notes_file()
    wb = notes.set_week_build(path, "57243", ["TO"], ["AST", "PTS"], "odd opponent", TODAY, WEEK_END)
    assert wb.punt == ("TO",) and wb.strong == ("AST", "PTS") and wb.until == WEEK_END
    assert notes.load_week_builds(path) == [wb]
    assert notes.active_week_builds(path, WEEK_END, "57243") == [wb]
    assert notes.active_week_builds(path, WEEK_END + timedelta(days=1), "57243") == []
    assert notes.active_week_builds(path, TODAY, "51347") == []


def test_expired_week_builds_are_pruned_on_every_write(home):
    path = paths.notes_file()
    old = notes.set_week_build(path, "51347", ["BLK"], [], "", TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    current = notes.set_week_build(path, "57243", ["TO"], [], "", TODAY, WEEK_END)
    assert notes.load_week_builds(path) == [current]
    notes.set_week_build(path, "51347", ["BLK"], [], "", TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    notes.add(path, "keep", "A", "1", "", TODAY)
    assert notes.load_week_builds(path) == [current] and old.id < current.id


def test_a_new_week_build_replaces_the_leagues_old_one_and_keeps_player_notes(home):
    path = paths.notes_file()
    note = notes.add(path, "keep", "Flemings", "57243", "assists", TODAY)
    notes.set_week_build(path, "57243", ["TO"], [], "", TODAY, WEEK_END)
    newer = notes.set_week_build(path, "57243", ["TO", "FT_PCT"], ["PTS"], "", TODAY, WEEK_END)
    other = notes.set_week_build(path, "51347", ["BLK"], [], "", TODAY, WEEK_END)
    assert notes.load_week_builds(path) == [newer, other]
    assert notes.load(path) == [note]
    # ids are shared with notes, so one remove_note id names either
    assert len({note.id, newer.id, other.id}) == 3
    later = notes.add(path, "keep", "Other", "57243", "", TODAY)
    assert notes.load_week_builds(path) == [newer, other] and later.id > other.id


def test_remove_takes_a_week_build_by_id(home):
    path = paths.notes_file()
    wb = notes.set_week_build(path, "57243", ["TO"], [], "", TODAY, WEEK_END)
    assert notes.remove(path, wb.id) == wb
    assert notes.load_week_builds(path) == []


@pytest.mark.parametrize(
    ("punt", "strong", "until", "message"),
    [
        ([], [], WEEK_END, "at least one category"),
        (["TO"], ["TO"], WEEK_END, "both punt and strong"),
        (["TO"], [], TODAY - timedelta(days=1), "already past"),
    ],
)
def test_bad_week_builds_are_refused(home, punt, strong, until, message):
    with pytest.raises(ValueError, match=message):
        notes.set_week_build(paths.notes_file(), "57243", punt, strong, "", TODAY, until)


def test_a_write_keeps_keys_another_version_wrote(home):
    # an older or newer server shares the file: a write never erases what it does not own
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"notes": [], "week_builds": [], "future": [1]}), encoding="utf-8")
    note = notes.add(path, "keep", "A", "1", "", TODAY)
    wb = notes.set_week_build(path, "1", ["TO"], [], "", TODAY, WEEK_END)
    notes.remove(path, note.id)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["future"] == [1]
    assert notes.load(path) == [] and notes.load_week_builds(path) == [wb]


def test_a_notes_file_without_week_builds_still_loads(home):
    path = paths.notes_file()
    notes.add(path, "keep", "A", "1", "", TODAY)
    assert notes.load_week_builds(path) == []


def test_a_notes_file_that_is_not_an_object_names_the_path(home):
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match=str(path)):
        notes.load_week_builds(path)


@pytest.mark.parametrize("key", ["notes", "week_builds"])
def test_an_entry_missing_its_fields_names_the_path(home, key):
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: [{"id": 1}]}), encoding="utf-8")
    loader = notes.load if key == "notes" else notes.load_week_builds
    with pytest.raises(ValueError, match=str(path)):
        loader(path)
