"""What the cockpit shows: ``Advisor.cockpit()`` on a cache-only Advisor, kept for a minute.

Every page load would otherwise analyse every league again, so a built model is reused
for ``KEEP_S`` and rebuilt on the first load after that.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime

from h2h_advisor import paths
from h2h_advisor.cache import Cache
from h2h_advisor.cockpit import theme
from h2h_advisor.config import load_config
from h2h_advisor.service import Advisor, Envelope

KEEP_S = 60.0


def now() -> datetime:
    return datetime.now(UTC)


def build() -> Envelope:
    """Every league's view from the cache, the notes and the config as they are now, the
    look (``theme.Look``) the config's theme gives the pages, and the cache limits
    (``ttl_s``) the pages word data ages by."""
    config = load_config()
    model = Advisor.cached(config, Cache(paths.cache_db()), now).cockpit()
    model.data["look"] = theme.load(config.presentation)
    model.data["ttl_s"] = dict(config.ttl_s)
    return model


class Kept:
    """The last model ``build`` gave, reused for ``keep_s`` seconds; one build at a time."""

    def __init__(
        self,
        build: Callable[[], Envelope] = build,
        keep_s: float = KEEP_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._build = build
        self._keep_s = keep_s
        self._clock = clock
        self._lock = threading.Lock()
        self._model: Envelope | None = None
        self._built = 0.0

    def get(self) -> Envelope:
        with self._lock:
            at = self._clock()
            if self._model is None or at - self._built >= self._keep_s:
                self._model = self._build()
                self._built = at
            return self._model
