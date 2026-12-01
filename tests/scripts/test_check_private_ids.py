import importlib.util
import runpy
import sys
from pathlib import Path

import pytest

from h2h_advisor import paths

SCRIPT = Path(__file__).parents[2] / "scripts" / "check_private_ids.py"
spec = importlib.util.spec_from_file_location("check_private_ids", SCRIPT)
check_private_ids = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_private_ids)

# Made-up ids: two Yahoo leagues, one pinned to a BBM league.
CONFIG = """
[global]
never_drop = ["Victor Wembanyama"]

[league."11111"]
never_drop = []
bbm_league_id = "4567"

[league."22222"]
stream_slots = 2
"""


@pytest.fixture
def config(home):
    path = paths.config_file()
    path.parent.mkdir(parents=True)
    path.write_text(CONFIG, encoding="utf-8")
    return path


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_no_config_checks_nothing(home, tmp_path, capsys):
    page = write(tmp_path / "page.html", '<a href="/nba/11111/6">')
    assert check_private_ids.main([str(page)]) == 0
    assert capsys.readouterr().err == ""


def test_configured_ids_are_reported_by_file_and_line_never_by_value(config, tmp_path, capsys):
    page = write(tmp_path / "page.html", '<p>ok</p>\n<a href="/nba/11111/6">\n')
    notes = write(tmp_path / "notes.md", "bbm_league_id = 4567\n")
    named = write(tmp_path / "team_22222.html", "<p>nothing inside</p>")
    clean = write(tmp_path / "clean.txt", "111112 24567 2222\n")
    assert check_private_ids.main([str(page), str(notes), str(named), str(clean)]) == 1
    err = capsys.readouterr().err
    assert f"{page}:2: a configured league id" in err
    assert f"{notes}:1: a configured league id" in err
    assert f"{tmp_path}/team_<league id>.html: a configured league id in the file name" in err
    assert "clean.txt" not in err  # numbers that only contain an id are not it
    for league_id in ("11111", "22222", "4567"):
        assert league_id not in err.replace(str(tmp_path), "")


def test_uv_lock_and_unreadable_paths_are_skipped(config, tmp_path, capsys):
    lock = write(tmp_path / "uv.lock", 'hash = "sha256:ab11111cd"\nx = 11111\n')
    folder = tmp_path / "a_dir"
    folder.mkdir()
    assert check_private_ids.main([str(lock), str(folder)]) == 0
    assert capsys.readouterr().err == ""


def test_a_config_that_does_not_parse_fails_without_showing_it(home, tmp_path, capsys):
    path = paths.config_file()
    path.parent.mkdir(parents=True)
    path.write_text('[league."11111"\n', encoding="utf-8")
    assert check_private_ids.main([str(write(tmp_path / "x.txt", "x"))]) == 2
    err = capsys.readouterr().err
    assert "TOMLDecodeError" in err and "11111" not in err


def test_runs_as_a_script_on_its_arguments(config, tmp_path, monkeypatch):
    page = write(tmp_path / "page.html", "league 22222")
    monkeypatch.setattr(sys, "argv", [str(SCRIPT), str(page)])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert exit_info.value.code == 1
