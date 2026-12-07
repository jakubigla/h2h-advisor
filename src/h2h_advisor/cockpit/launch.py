"""Start or reuse the cockpit server: ``h2h-advisor cockpit`` and the ``open_cockpit`` tool.

A server is reused when the pid its state file names is alive, the server on the port it
names proves it holds the recorded token (``answers``), and it runs this package's version.
One of another version (left running across an update) is stopped, since it can never show
this version's snapshot. Otherwise a new one is started detached (its own session, so it outlives the caller) and waited for until it answers.
Nothing here loads a page from any site: the only request is the ping to 127.0.0.1, and it
carries a nonce, never the token.
"""

from __future__ import annotations

import contextlib
import fcntl
import hmac
import os
import secrets
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from h2h_advisor import paths
from h2h_advisor.cockpit import model
from h2h_advisor.cockpit.server import HOST, ServerState, proof, read_state

START_WAIT_S = 15.0


@dataclass(frozen=True)
class Opened:
    url: str
    reused: bool


def answers(state: ServerState, timeout: float = 2.0) -> bool:
    """True when the server on the recorded port proves it holds the recorded token: it
    answers a fresh nonce with its HMAC, so a stranger on that port learns nothing."""
    nonce = secrets.token_hex(16)
    req = urllib.request.Request(
        f"http://{HOST}:{state.port}/ping?nonce={nonce}", headers={"Host": f"{HOST}:{state.port}"}
    )
    # Straight to 127.0.0.1: no proxy from the environment.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status == 200 and hmac.compare_digest(r.read(), proof(state.token, nonce).encode())
    except OSError:
        return False


def alive(pid: int) -> bool:
    """True when ``pid`` is a live process of this user."""
    if pid <= 0:  # 0 and below name process groups, not one process
        return False
    try:
        os.kill(pid, 0)
    except OSError:  # gone, or another user's
        return False
    return True


def stop_server(pid: int) -> None:
    """Ask the server ``pid`` to stop (SIGTERM: it removes its state file); gone already is fine."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGTERM)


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
    stop: Callable[[int], None] = stop_server,
) -> Opened:
    """The URL of a running cockpit server of this version, started when none answers."""
    path = paths.cockpit_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # one launcher at a time starts a server
        state = read_state(path)
        if state is not None and alive(state.pid) and answers(state):
            if state.version == model.version():
                return Opened(state.url, reused=True)
            stop(state.pid)  # proven ours, but of another version: it can't read this one's snapshot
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
