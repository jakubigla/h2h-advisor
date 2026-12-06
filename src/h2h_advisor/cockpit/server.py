"""The cockpit's on-demand server (ADR 0002): standard library ``http.server`` on 127.0.0.1.

- It binds 127.0.0.1 on a free port. ``/open?token=<token>`` sets an HttpOnly, SameSite=Strict
  cookie and redirects to ``/``; every other request needs that cookie and a Host of
  ``127.0.0.1:<port>`` or ``localhost:<port>``, else 403, as is a request a browser marks
  cross-site (``Sec-Fetch-Site``).
- GET and HEAD only; any other method is 405. Pages: ``/`` (every league) and
  ``/league/<id>`` (one league; 404 for one the cache does not list).
- The model is ``model.Kept``: the cache-only Advisor's cockpit, rebuilt at most once a minute.
- Its state (pid, port, token, started) goes to ``paths.cockpit_file()`` (mode 0600); it exits
  after ``IDLE_S`` without a request, or on SIGTERM, and removes the file either way.
- ``/ping?nonce=<n>`` needs no cookie: it answers ``proof(token, n)``, an HMAC, so the launcher
  learns the server holds the token without sending it.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from h2h_advisor import paths
from h2h_advisor.cockpit import model, render

HOST = "127.0.0.1"
IDLE_S = 2 * 3600
CONN_TIMEOUT_S = 30.0  # a connection that sends nothing is dropped
COOKIE = "h2h_cockpit"
LEAGUE_PATH = re.compile(r"/league/([0-9]{1,20})")
ALLOWED = "GET, HEAD"


@dataclass(frozen=True)
class ServerState:
    """What the launcher needs to reuse a running server."""

    pid: int
    port: int
    token: str
    started: str  # ISO-8601

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/open?token={self.token}"


def write_state(path: Path, state: ServerState) -> None:
    """Write the state file, readable by the owner only, replacing it in one step."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(asdict(state), f)
    os.replace(tmp, path)


def read_state(path: Path) -> ServerState | None:
    try:
        raw = json.loads(path.read_text())
        return ServerState(int(raw["pid"]), int(raw["port"]), str(raw["token"]), str(raw["started"]))
    except (OSError, ValueError, KeyError, TypeError):
        return None


class CockpitServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        token: str,
        kept: model.Kept | None = None,
        now: Callable[[], datetime] = model.now,
        conn_timeout: float = CONN_TIMEOUT_S,
    ) -> None:
        super().__init__((HOST, 0), Handler)  # a free port
        self.token = token
        self.conn_timeout = conn_timeout
        self.kept = kept or model.Kept()
        self.now = now
        self.last_request = time.monotonic()

    @property
    def port(self) -> int:
        return self.server_address[1]

    def hosts(self) -> frozenset[str]:
        return frozenset({f"{HOST}:{self.port}", f"localhost:{self.port}"})


class Handler(BaseHTTPRequestHandler):
    server: CockpitServer
    head_only = False

    def setup(self) -> None:
        self.timeout = self.server.conn_timeout  # read by StreamRequestHandler.setup
        super().setup()

    def log_message(self, format: str, *args: object) -> None:
        """Quiet: the request line of ``/open`` carries the token."""

    # -- access ----------------------------------------------------------------------------

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.server.hosts()

    def _same_site(self) -> bool:
        """False for a request the browser says another site started."""
        return self.headers.get("Sec-Fetch-Site", "none") in ("none", "same-origin")

    def _cookie_ok(self) -> bool:
        got = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)  # a malformed header reads as none
        return got is not None and hmac.compare_digest(got.value.encode(), self.server.token.encode())

    def _send(
        self,
        status: HTTPStatus,
        body: str | bytes,
        *,
        nonce: str = "",
        type_: str = "text/html; charset=utf-8",
        headers: dict[str, str] | None = None,
    ) -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        style = f"'nonce-{nonce}'" if nonce else "'none'"
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; style-src {style}; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if not self.head_only:
            self.wfile.write(data)

    def _message(self, status: HTTPStatus, title: str, text: str, headers: dict[str, str] | None = None) -> None:
        nonce = _nonce()
        self._send(status, render.message(title, text, nonce), nonce=nonce, headers=headers)

    def _refuse(self) -> None:
        self._message(HTTPStatus.FORBIDDEN, "Not allowed", FORBIDDEN)

    # -- routes ----------------------------------------------------------------------------

    def do_HEAD(self) -> None:
        self.head_only = True
        self.do_GET()

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if not (self._host_ok() and self._same_site()):
            self._refuse()
            return
        if url.path == "/open":
            self._open(url.query)
            return
        if url.path == "/ping":
            self._ping(url.query)
            return
        if not self._cookie_ok():
            self._refuse()
            return
        self.server.last_request = time.monotonic()
        match = LEAGUE_PATH.fullmatch(url.path)
        if url.path != "/" and match is None:
            self._message(HTTPStatus.NOT_FOUND, "Not found", NOT_FOUND)
            return
        try:
            cockpit = self.server.kept.get()
        except Exception as exc:  # noqa: BLE001 - a broken config or cache is a page, not a dropped request
            self._message(HTTPStatus.INTERNAL_SERVER_ERROR, "Cannot read the data", f"{UNREADABLE} ({exc})")
            return
        now, nonce = self.server.now(), _nonce()
        if match is None:
            self._send(HTTPStatus.OK, render.home(cockpit, now, nonce), nonce=nonce)
            return
        league = next((lg for lg in cockpit.data["leagues"] if lg["league_id"] == match.group(1)), None)
        if league is None:
            self._message(HTTPStatus.NOT_FOUND, "Not found", NO_LEAGUE)
            return
        self._send(HTTPStatus.OK, render.league(cockpit, league, now, nonce), nonce=nonce)

    def _open(self, query: str) -> None:
        token = parse_qs(query).get("token", [""])[0]
        if not hmac.compare_digest(token.encode(), self.server.token.encode()):
            self._refuse()
            return
        self.server.last_request = time.monotonic()
        cookie = f"{COOKIE}={self.server.token}; HttpOnly; SameSite=Strict; Path=/"
        self._send(HTTPStatus.SEE_OTHER, b"", headers={"Location": "/", "Set-Cookie": cookie})

    def _ping(self, query: str) -> None:
        nonce = parse_qs(query).get("nonce", [""])[0]
        if not nonce:
            self._refuse()
            return
        self._send(HTTPStatus.OK, proof(self.server.token, nonce), type_="text/plain")

    def _not_allowed(self) -> None:
        self._message(HTTPStatus.METHOD_NOT_ALLOWED, "Not allowed", READ_ONLY_METHODS, {"Allow": ALLOWED})

    def __getattr__(self, name: str) -> Callable[[], None]:
        """Any other method a client names (``do_<METHOD>``, a made-up one too) is 405, not the
        standard library's bare 501."""
        if name.startswith("do_"):
            return self._not_allowed
        raise AttributeError(name)


FORBIDDEN = "Open the cockpit with h2h-advisor cockpit in a terminal, or by asking Claude to open it."
NOT_FOUND = "There is no page here."
NO_LEAGUE = "The cache lists no league by that id. Run h2h-advisor refresh, then reload."
UNREADABLE = "The cockpit could not read h2h-advisor's config or cache"
READ_ONLY_METHODS = "The cockpit only reads: it answers GET and HEAD, and changes nothing."


def _nonce() -> str:
    return secrets.token_urlsafe(16)


def proof(token: str, nonce: str) -> str:
    """What ``/ping`` answers to ``nonce``: only a holder of ``token`` can give it."""
    return hmac.new(token.encode(), nonce.encode(), hashlib.sha256).hexdigest()


def _stop(signum: int, frame: object) -> None:
    raise SystemExit(0)  # unwinds through main's finally, which removes the state file


def serve_until_idle(httpd: CockpitServer, idle_s: float, poll_s: float = 5.0) -> None:
    """Serve until ``idle_s`` pass without a request, then stop and close the socket."""
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    thread.start()
    try:
        while time.monotonic() - httpd.last_request < idle_s:
            time.sleep(poll_s)
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def main(idle_s: float = IDLE_S) -> int:
    """The detached server process: bind, record the state file, serve until idle."""
    signal.signal(signal.SIGTERM, _stop)  # a logout or a kill still removes the state file
    httpd = CockpitServer(secrets.token_urlsafe(32))
    state = ServerState(os.getpid(), httpd.port, httpd.token, datetime.now(UTC).isoformat())
    path = paths.cockpit_file()
    try:
        write_state(path, state)
        serve_until_idle(httpd, idle_s, poll_s=min(5.0, idle_s / 4))
    finally:
        if read_state(path) == state:  # a newer server may have taken the file
            with contextlib.suppress(OSError):
                path.unlink()
    return 0
