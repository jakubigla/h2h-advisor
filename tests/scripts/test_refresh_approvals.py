import importlib.util
import json
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SCRIPT = ROOT / "scripts" / "refresh_approvals.py"
spec = importlib.util.spec_from_file_location("refresh_approvals", SCRIPT)
refresh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(refresh)

HEAD = "a" * 40


def run(rid, status="completed", conclusion="failure", attempt=1):
    return {"databaseId": rid, "attempt": attempt, "status": status, "conclusion": conclusion}


class FakeGitHub:
    """`gh` for one PR: its head's `loop:approvals` reads `states` in turn (the last one repeats), its
    Approvals runs are `runs`, newest first, and a rerun's new attempt shows after `lag` views."""

    def __init__(self, states, runs, lag=0):
        self.states, self.runs, self.lag = list(states), runs, lag
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        match args:
            case ("pr", "view", "7", "--json", "headRefOid", "--jq", ".headRefOid"):
                return HEAD + "\n"
            case ("api", path):
                assert path == f"repos/{{owner}}/{{repo}}/commits/{HEAD}/status"
                state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
                mine = [{"context": refresh.APPROVALS, "state": state, "description": "waits for the owner's go"}]
                return json.dumps({"statuses": [{"context": "owner", "state": "success"}, *(mine if state else [])]})
            case ("run", "list", "--workflow", "approvals.yml", "--commit", head, *_):
                assert head == HEAD
                return json.dumps(self.runs)
            case ("run", "rerun", rid):
                self.reran = rid
                return ""
            case ("run", "view", rid, "--json", "attempt"):
                old = next(r["attempt"] for r in self.runs if str(r["databaseId"]) == rid)
                self.lag -= 1
                return json.dumps({"attempt": old + (self.lag < 0)})
            case ("run", "watch", rid):
                return ""
        raise AssertionError(f"unexpected gh {args}")

    def did(self, *verb):
        return [c[len(verb)] for c in self.calls if c[: len(verb)] == verb]


@pytest.fixture
def world(monkeypatch):
    def make(states, runs=(), proofs=True, lag=0):
        fake = FakeGitHub(states, list(runs), lag)
        monkeypatch.setattr(refresh, "gh", fake)
        monkeypatch.setattr(refresh, "proofs_hold", lambda pr: proofs)
        return fake

    return make


def test_a_stale_status_is_rerun_and_waited_for_before_land(world, capsys):
    # the newest run's job skipped (it posts nothing): the one before it is the run to rerun
    gh = world(["failure", "success"], [run(3, conclusion="skipped"), run(2)], lag=1)
    sleeps = []
    assert refresh.main(["7", "--wait"], sleep=sleeps.append) == 0
    assert gh.did("run", "rerun") == ["2"]
    assert sleeps == [refresh.PAUSE]  # waited for the new attempt to show before watching
    assert gh.did("run", "watch") == ["2"]
    assert gh.calls.index(("run", "watch", "2")) > gh.calls.index(("run", "rerun", "2"))
    assert "success after rerunning Approvals run 2" in capsys.readouterr().err


def test_without_wait_it_reruns_and_says_to_land_again(world, capsys):
    gh = world(["pending"], [run(2, conclusion="success")])
    assert refresh.main(["7"], sleep=lambda s: None) == 3
    assert gh.did("run", "rerun") == ["2"]
    assert gh.did("run", "watch") == []
    assert "land again once it finishes" in capsys.readouterr().err


def test_a_status_still_failing_after_the_rerun_is_said_plainly(world, capsys):
    world(["failure"], [run(2)])
    assert refresh.main(["7", "--wait"], sleep=lambda s: None) == 1
    err = capsys.readouterr().err
    assert "still failure after rerunning Approvals run 2: waits for the owner's go" in err
    assert "GitHub refuses the merge" in err


def test_a_missing_status_counts_as_stale(world):
    gh = world([None, "success"], [run(2)])
    assert refresh.main(["7", "--wait"], sleep=lambda s: None) == 0
    assert gh.did("run", "rerun") == ["2"]


@pytest.mark.parametrize(("state", "proofs"), [("success", True), ("failure", False), ("pending", False)])
def test_nothing_is_rerun_when_the_status_is_green_or_a_proof_is_missing(world, state, proofs):
    # a missing proof is land's to report; a rerun would only post the same answer
    gh = world([state], [run(2)], proofs=proofs)
    assert refresh.main(["7", "--wait"], sleep=lambda s: None) == 0
    assert gh.did("run") == []


@pytest.mark.parametrize("runs", [[run(3, conclusion="skipped")], []])
def test_a_draft_with_no_run_to_rerun_goes_on_to_land(world, capsys, runs):
    # a draft's Approvals job skips; land marks it ready, and that event computes the status
    gh = world(["failure"], runs)
    assert refresh.main(["7", "--wait"]) == 0
    assert gh.did("run", "rerun") == [] and gh.did("run", "watch") == []
    assert "has no Approvals run to rerun" in capsys.readouterr().err


def test_a_run_in_progress_is_waited_for_not_rerun(world):
    gh = world(["pending", "success"], [run(4, status="in_progress", conclusion="")])
    assert refresh.main(["7", "--wait"], sleep=lambda s: None) == 0
    assert gh.did("run", "watch") == ["4"]
    assert gh.did("run", "rerun") == []


def test_a_run_in_progress_that_read_the_proofs_too_early_is_rerun(world):
    gh = world(["pending", "failure", "success"], [run(4, status="in_progress", conclusion="")])
    assert refresh.main(["7", "--wait"], sleep=lambda s: None) == 0
    assert gh.did("run", "rerun") == ["4"]
    assert gh.did("run", "watch") == ["4", "4"]


def test_a_run_in_progress_without_wait_says_to_land_again(world, capsys):
    gh = world(["pending"], [run(4, status="queued", conclusion="")])
    assert refresh.main(["7"]) == 3
    assert gh.did("run", "rerun") == [] and gh.did("run", "watch") == []
    assert "still running" in capsys.readouterr().err


def test_a_new_attempt_that_never_shows_is_watched_after_the_last_try(world):
    gh = world(["failure", "success"], [run(2)], lag=10**6)
    sleeps = []
    assert refresh.main(["7", "--wait"], sleep=sleeps.append) == 0
    assert len(sleeps) == refresh.TRIES
    assert gh.did("run", "watch") == ["2"]


@pytest.mark.parametrize("argv", [[], ["--wait"], ["7", "8"]])
def test_usage(argv, capsys):
    assert refresh.main(argv) == 2
    assert "Usage:" in capsys.readouterr().err


def test_proofs_hold_is_check_merges_exit_code(monkeypatch):
    seen = []

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 3 if cmd[-1] == "8" else 0)

    monkeypatch.setattr(refresh.subprocess, "run", fake_run)
    assert refresh.proofs_hold("7") is True
    assert refresh.proofs_hold("8") is False  # 3: it still waits for something
    assert seen[0] == [*refresh.CHECK_MERGE, "7"]
    assert (ROOT / refresh.CHECK_MERGE[2]).is_file()


def test_gh_runs_the_gh_cli(monkeypatch):
    def fake_run(cmd, **kwargs):
        assert kwargs["check"] is True
        return subprocess.CompletedProcess(cmd, 0, stdout="out")

    monkeypatch.setattr(refresh.subprocess, "run", fake_run)
    assert refresh.gh("pr", "view") == "out"


def test_loop_land_refreshes_the_status_before_it_lands():
    task = tomllib.loads((ROOT / "mise.toml").read_text())["tasks"]["loop:land"]["run"]
    refresh_at = next(i for i, line in enumerate(task) if "scripts/refresh_approvals.py" in line)
    land_at = next(i for i, line in enumerate(task) if "approvals.py land" in line)
    assert refresh_at < land_at
    assert '"${usage_pr}"' in task[refresh_at] and "--wait" in task[refresh_at]
