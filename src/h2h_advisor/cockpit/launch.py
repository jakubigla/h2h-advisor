"""Start or reuse the cockpit server: ``h2h-advisor cockpit`` and the ``open_cockpit`` tool.

A server that answers on the port its state file names is reused. Otherwise a new one is
started detached (its own session, so it outlives the caller) and waited for until it
answers. Nothing here loads a page from any site: the only request is the ping to 127.0.0.1.
"""

from __future__ import annotations

import fcntl
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from h2h_advisor import paths
from h2h_advisor.cockpit.server import COOKIE, HOST, PING, ServerState, read_state

START_WAIT_S = 15.0


@dataclass(frozen=True)
class Opened:
    url: str
    reused: bool


def answers(state: ServerState, timeout: float = 2.0) -> bool:
    """True when the server the state file names is up and is the cockpit."""
    req = urllib.request.Request(
        f"http://{HOST}:{state.port}/ping",
        headers={"Cookie": f"{COOKIE}={state.token}", "Host": f"{HOST}:{state.port}"},
    )
    # Straight to 127.0.0.1: no proxy from the environment.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status == 200 and r.read() == PING
    except OSError:
        return False


def start_server() -> int:
    """Start the server process detached; its pid."""
    log = paths.cockpit_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.fchmod(fd, 0o600)  # a log from before may have been created wider
    with os.fdopen(fd, "ab") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "h2h_advisor.cockpit"],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=out,
            start_new_session=True,
            close_fds=True,
        )
    return proc.pid


def ensure(
    start: Callable[[], int] = start_server,
    wait_s: float = START_WAIT_S,
    sleep: Callable[[float], None] = time.sleep,
) -> Opened:
    """The URL of a running cockpit server, started when none answers."""
    path = paths.cockpit_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one launcher at a time starts a server
        state = read_state(path)
        if state is not None and answers(state):
            return Opened(state.url, reused=True)
        pid = start()
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            state = read_state(path)
            if state is not None and state.pid == pid and answers(state):
                return Opened(state.url, reused=False)
            sleep(0.1)
    raise RuntimeError(f"the cockpit server did not start; see {paths.cockpit_log()}")


def open_cockpit(open_browser: bool = True, start: Callable[[], int] = start_server) -> dict[str, Any]:
    """Start or reuse the server, open it in the default browser unless told not to, and
    return its URL. Never raises: a failure is an ``error``."""
    try:
        opened = ensure(start)
        shown = bool(webbrowser.open(opened.url)) if open_browser else False
    except Exception as exc:  # noqa: BLE001 - the tool and the command report one line
        return {"error": str(exc)}
    return {"url": opened.url, "reused": opened.reused, "opened": shown}
