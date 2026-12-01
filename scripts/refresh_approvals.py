"""Rerun a PR's Approvals workflow when its ``loop:approvals`` status is stale (#56).

Usage:
    uv run python scripts/refresh_approvals.py PR [--wait]

``loop:land`` runs it before ``approvals.py land``. An approval recorded with
``approvals.py approve`` (a spec's issue record, or the owner's merge go as an ``owner``
commit status) starts no ``pull_request`` event. So the Approvals workflow keeps the
``loop:approvals`` status it computed before the approval. ``land`` then finds every proof
locally, and GitHub refuses the merge because its required status still says no.

When the head's ``loop:approvals`` is not success but ``approvals.py check merge PR``
passes, this reruns the head's latest Approvals run. A run still in progress may have read
the proofs before the approval, so it is waited for first and rerun if it still says no.
With ``--wait`` it waits for the run and reads the status again. Without ``--wait`` it
exits 3 and says to land again once the run finishes. When the status is success, or the
local proofs do not hold yet, it does nothing, and ``land`` reports the real reason. With
no run to rerun (a draft, whose Approvals job skips), it says so and lets ``land`` go on:
``land`` marks a draft ready, and that event runs the workflow.

Exit codes:
- 0: ``land`` may go ahead.
- 1: the status is still not success after a rerun.
- 3: a run was started or is in progress, and ``--wait`` was not given.

``approvals.py`` itself is vendored from the engineering pack and pinned by hash, so it
cannot carry this fix.
"""

import json
import subprocess
import sys
import time
from collections.abc import Callable

APPROVALS = "loop:approvals"
WORKFLOW = "approvals.yml"
CHECK_MERGE = ["uv", "run", ".agents/skills/engineering-loop/scripts/approvals.py", "check", "merge"]
# A rerun shows as a new attempt after a moment: poll this many times, this many seconds apart.
TRIES, PAUSE = 30, 2.0


def gh(*args: str) -> str:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=True).stdout


def head_of(pr: str) -> str:
    return gh("pr", "view", pr, "--json", "headRefOid", "--jq", ".headRefOid").strip()


def status(head: str) -> tuple[str, str]:
    """The head's ``loop:approvals`` state and description; ``("missing", "")`` without one."""
    for s in json.loads(gh("api", f"repos/{{owner}}/{{repo}}/commits/{head}/status"))["statuses"]:
        if s["context"] == APPROVALS:
            return s["state"], s.get("description") or ""
    return "missing", ""


def proofs_hold(pr: str) -> bool:
    """Whether ``approvals.py check merge`` passes: every proof but the status itself is in place."""
    return subprocess.run([*CHECK_MERGE, pr], check=False, capture_output=True).returncode == 0


def latest_run(head: str) -> dict | None:
    """The head's newest Approvals run whose job ran (a skipped one posts nothing)."""
    out = gh(
        "run",
        "list",
        "--workflow",
        WORKFLOW,
        "--commit",
        head,
        "--json",
        "databaseId,attempt,status,conclusion",
        "--limit",
        "20",
    )
    return next((r for r in json.loads(out) if r["conclusion"] != "skipped"), None)


def rerun(run: dict, sleep: Callable[[float], None]) -> None:
    """Rerun a finished run and return once its new attempt shows."""
    rid = str(run["databaseId"])
    gh("run", "rerun", rid)
    for _ in range(TRIES):
        if json.loads(gh("run", "view", rid, "--json", "attempt"))["attempt"] > run["attempt"]:
            return
        sleep(PAUSE)


def watch(run: dict) -> None:
    # without --exit-status: the status the run posts decides, not how its job exited
    gh("run", "watch", str(run["databaseId"]))


def say(pr: str, text: str) -> None:
    print(f"refresh_approvals: PR #{pr}: {text}", file=sys.stderr)


def main(argv: list[str], sleep: Callable[[float], None] = time.sleep) -> int:
    args = [a for a in argv if a != "--wait"]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    pr, wait = args[0], "--wait" in argv
    head = head_of(pr)
    state, _ = status(head)
    if state == "success" or not proofs_hold(pr):
        return 0
    run = latest_run(head)
    if run is None:
        # a draft's job skips: land marks it ready, and that event computes the status
        say(pr, f"{APPROVALS} is {state} though every proof holds, and {head[:7]} has no Approvals run to rerun")
        return 0
    if run["status"] != "completed":
        if not wait:
            say(
                pr,
                f"{APPROVALS} is {state} though every proof holds; Approvals run {run['databaseId']} is still "
                "running: land again once it finishes",
            )
            return 3
        watch(run)
        state, _ = status(head)
        if state == "success":
            return 0
        run = latest_run(head) or run
    rerun(run, sleep)
    if not wait:
        say(
            pr,
            f"{APPROVALS} was {state} though every proof holds: reran Approvals run {run['databaseId']}; land "
            "again once it finishes",
        )
        return 3
    watch(run)
    after, why = status(head)
    if after == "success":
        say(
            pr,
            f"{APPROVALS} was {state} though every proof holds; success after rerunning Approvals run "
            f"{run['databaseId']}",
        )
        return 0
    say(
        pr,
        f"{APPROVALS} is still {after} after rerunning Approvals run {run['databaseId']}: {why or 'no reason given'}."
        " GitHub refuses the merge until it is success",
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
