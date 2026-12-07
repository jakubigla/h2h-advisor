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
    note = notes.add(path, "keep", "Backup Big", "55501", "starter is out: more minutes", TODAY)
    assert note.until == TODAY + timedelta(days=DEFAULT_DAYS)
    assert note.created == TODAY and note.id == 1
    assert notes.load(path) == [note]


def test_note_counts_through_its_last_day_then_expires(home):
    path = paths.notes_file()
    notes.add(
        path,
        "drop_first",
        "Bench Wing",
        "55501",
        "useless",
        TODAY,
        until=TODAY + timedelta(days=3),
    )
    assert [n.player for n in notes.active(path, TODAY + timedelta(days=3))] == ["Bench Wing"]
    assert notes.active(path, TODAY + timedelta(days=4)) == []


def test_active_filters_by_league_and_all_applies_everywhere(home):
    path = paths.notes_file()
    notes.add(path, "keep", "Shot Blocker", "55501", "blocks", TODAY)
    notes.add(path, "keep", "Victor Wembanyama", ALL_LEAGUES, "franchise", TODAY)
    assert {n.player for n in notes.active(path, TODAY, "55501")} == {
        "Shot Blocker",
        "Victor Wembanyama",
    }
    assert {n.player for n in notes.active(path, TODAY, "999")} == {"Victor Wembanyama"}


def test_a_new_note_on_the_same_player_and_league_replaces_the_old_one(home):
    path = paths.notes_file()
    notes.add(path, "keep", "Bench Wing", "55501", "upside", TODAY)
    newer = notes.add(path, "drop_first", "bench wing", "55501", "useless after all", TODAY)
    assert notes.load(path) == [newer]
    other_league = notes.add(path, "keep", "Bench Wing", "52201", "fine there", TODAY)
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
    wb = notes.set_week_build(path, "55501", ["TO"], ["AST", "PTS"], "odd opponent", TODAY, WEEK_END)
    assert wb.punt == ("TO",) and wb.strong == ("AST", "PTS") and wb.until == WEEK_END
    assert notes.load_week_builds(path) == [wb]
    assert notes.active_week_builds(path, WEEK_END, "55501") == [wb]
    assert notes.active_week_builds(path, WEEK_END + timedelta(days=1), "55501") == []
    assert notes.active_week_builds(path, TODAY, "52201") == []


def test_expired_week_builds_are_pruned_on_every_write(home):
    path = paths.notes_file()
    old = notes.set_week_build(path, "52201", ["BLK"], [], "", TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    current = notes.set_week_build(path, "55501", ["TO"], [], "", TODAY, WEEK_END)
    assert notes.load_week_builds(path) == [current]
    notes.set_week_build(path, "52201", ["BLK"], [], "", TODAY - timedelta(days=30), TODAY - timedelta(days=1))
    notes.add(path, "keep", "A", "1", "", TODAY)
    assert notes.load_week_builds(path) == [current] and old.id < current.id


def test_a_new_week_build_replaces_the_leagues_old_one_and_keeps_player_notes(home):
    path = paths.notes_file()
    note = notes.add(path, "keep", "Flemings", "55501", "assists", TODAY)
    notes.set_week_build(path, "55501", ["TO"], [], "", TODAY, WEEK_END)
    newer = notes.set_week_build(path, "55501", ["TO", "FT_PCT"], ["PTS"], "", TODAY, WEEK_END)
    other = notes.set_week_build(path, "52201", ["BLK"], [], "", TODAY, WEEK_END)
    assert notes.load_week_builds(path) == [newer, other]
    assert notes.load(path) == [note]
    # ids are shared with notes, so one remove_note id names either
    assert len({note.id, newer.id, other.id}) == 3
    later = notes.add(path, "keep", "Other", "55501", "", TODAY)
    assert notes.load_week_builds(path) == [newer, other] and later.id > other.id


def test_remove_takes_a_week_build_by_id(home):
    path = paths.notes_file()
    wb = notes.set_week_build(path, "55501", ["TO"], [], "", TODAY, WEEK_END)
    assert notes.remove(path, wb.id) == wb
    assert notes.load_week_builds(path) == []


@pytest.mark.parametrize(
    ("punt", "strong", "until", "message"),
    [
        ([], [], WEEK_END, "a category to punt or to call strong, or a target_cats"),
        (["TO"], ["TO"], WEEK_END, "both punt and strong"),
        (["TO"], [], TODAY - timedelta(days=1), "already past"),
    ],
)
def test_bad_week_builds_are_refused(home, punt, strong, until, message):
    with pytest.raises(ValueError, match=message):
        notes.set_week_build(paths.notes_file(), "55501", punt, strong, "", TODAY, until)


def test_a_week_build_keeps_its_target_and_may_hold_only_a_target(home):
    path = paths.notes_file()
    both = notes.set_week_build(path, "55501", ["TO"], ["AST"], "protect the 5-4", TODAY, WEEK_END, target_cats=5)
    only = notes.set_week_build(path, "52201", [], [], "just win the week", TODAY, WEEK_END, target_cats=5)
    assert both.target_cats == only.target_cats == 5 and only.punt == only.strong == ()
    assert notes.load_week_builds(path) == [both, only]
    assert json.loads(path.read_text(encoding="utf-8"))["week_builds"][0]["target_cats"] == 5


def test_a_week_build_written_before_targets_loads_without_one(home):
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    old = {"id": 1, "league": "1", "punt": ["TO"], "strong": [], "reason": "",
           "created": TODAY.isoformat(), "until": WEEK_END.isoformat()}  # fmt: skip
    path.write_text(json.dumps({"notes": [], "week_builds": [old]}), encoding="utf-8")
    assert notes.load_week_builds(path)[0].target_cats is None


@pytest.mark.parametrize("target", [0, -1, True, 4.5, "5"])
def test_a_target_that_is_no_whole_number_of_categories_is_refused(home, target):
    with pytest.raises(ValueError, match="target_cats must be a whole number of categories, at least 1"):
        notes.set_week_build(paths.notes_file(), "55501", ["TO"], [], "", TODAY, WEEK_END, target_cats=target)


@pytest.mark.parametrize("stored", [0, "5", 2.5, False])
def test_a_bad_stored_target_makes_the_file_unreadable(home, stored):
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    item = {"id": 1, "league": "1", "punt": ["TO"], "strong": [], "reason": "",
            "created": TODAY.isoformat(), "until": WEEK_END.isoformat(), "target_cats": stored}  # fmt: skip
    path.write_text(json.dumps({"notes": [], "week_builds": [item]}), encoding="utf-8")
    with pytest.raises(ValueError, match="unreadable notes file"):
        notes.load_week_builds(path)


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


def test_a_write_keeps_item_fields_another_version_wrote(home):
    # a newer server added a field to a note and a week build: an older one's write keeps it
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    dates = {"created": TODAY.isoformat(), "until": WEEK_END.isoformat()}
    note = {"id": 1, "kind": "keep", "player": "A", "league": "1", "reason": "", **dates, "future": True}
    build = {"id": "2", "league": "2", "punt": ["TO"], "strong": [], "reason": "", **dates, "future": {"x": 1}}
    path.write_text(json.dumps({"notes": [note], "week_builds": [build]}), encoding="utf-8")

    def stored() -> dict:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return {x["id"]: x for x in [*raw["notes"], *raw["week_builds"]]}

    other = notes.add(path, "drop_first", "B", "1", "", TODAY)
    notes.set_week_build(path, "3", ["AST"], [], "", TODAY, WEEK_END)
    notes.remove(path, other.id)
    # the rest is kept; the fields this version reads are written its way (the id "2" comes back a number)
    assert stored()[1] == note and stored()[2] == build | {"id": 2, "target_cats": None}
    assert "future" not in stored()[other.id + 1]  # a new item carries only this version's fields

    # the user's last word replaces the item under a new id: nothing of the old one carries over
    renewed = notes.add(path, "drop_first", "A", "1", "changed my mind", TODAY)
    replaced = notes.set_week_build(path, "2", ["PTS"], [], "", TODAY, WEEK_END)
    assert 1 not in stored() and 2 not in stored()
    assert "future" not in stored()[renewed.id] and "future" not in stored()[replaced.id]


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


def test_each_write_uses_its_own_temp_file(home):
    # two sessions writing at once must not share one temp file: a fixed name lets them
    # interleave into invalid JSON, or one rename the other's file away from under it
    path = paths.notes_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".tmp").mkdir()  # the old fixed name, taken
    note = notes.add(path, "keep", "A", "1", "", TODAY)
    assert notes.load(path) == [note]
    assert sorted(p.name for p in path.parent.iterdir()) == ["notes.json", "notes.tmp"]  # no temp file left


def test_a_write_in_the_middle_of_another_breaks_neither(home, monkeypatch):
    # another session writes between this write's temp file and its rename: whatever the temp
    # name, a shared one would be renamed away under us. The last rename wins; the file stays whole.
    path = paths.notes_file()
    rename = type(path).replace
    other_wrote = False

    def other_session_first(self, target):
        nonlocal other_wrote
        if not other_wrote:
            other_wrote = True  # before the write: its own rename comes back through here
            notes.add(path, "keep", "B", "1", "", TODAY)
        return rename(self, target)

    monkeypatch.setattr(type(path), "replace", other_session_first)
    mine = notes.add(path, "keep", "A", "1", "", TODAY)
    assert notes.load(path) == [mine]  # the other write is lost: the known limitation, no worse
    assert [p.name for p in path.parent.iterdir()] == ["notes.json"]


def test_a_failed_write_leaves_the_file_and_no_temp_file(home, monkeypatch):
    path = paths.notes_file()
    note = notes.add(path, "keep", "A", "1", "", TODAY)

    def refuse(self, target):
        raise PermissionError("read-only folder")

    monkeypatch.setattr(type(path), "replace", refuse)
    with pytest.raises(PermissionError):
        notes.add(path, "keep", "B", "1", "", TODAY)
    assert notes.load(path) == [note]
    assert [p.name for p in path.parent.iterdir()] == ["notes.json"]
