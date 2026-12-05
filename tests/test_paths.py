import sys
from pathlib import Path

import pytest

from h2h_advisor import paths


@pytest.fixture
def no_override(tmp_path, monkeypatch):
    """Unset H2H_ADVISOR_HOME, with HOME at a temp dir: were the guard ever broken, nothing reaches the real home."""
    monkeypatch.delenv("H2H_ADVISOR_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_home_is_the_override_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("H2H_ADVISOR_HOME", str(tmp_path))

    assert paths.home() == tmp_path
    assert paths.notes_file() == tmp_path / ".local" / "share" / "h2h-advisor" / "notes.json"


def test_under_pytest_the_real_home_is_refused(no_override, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    with pytest.raises(paths.RealHomeInTests, match="H2H_ADVISOR_HOME"):
        paths.notes_file()


def test_an_empty_override_is_no_override(no_override, monkeypatch):
    monkeypatch.setenv("H2H_ADVISOR_HOME", "")

    with pytest.raises(paths.RealHomeInTests):
        paths.cache_db()


def test_a_running_test_is_refused_the_real_home_even_with_pytest_unimported(no_override, monkeypatch):
    monkeypatch.delitem(sys.modules, "pytest")

    with pytest.raises(paths.RealHomeInTests):
        paths.config_file()


def test_outside_pytest_home_is_the_users_home(no_override, monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.delitem(sys.modules, "pytest")

    assert paths.home() == Path(no_override)
