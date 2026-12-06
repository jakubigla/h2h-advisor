"""The cockpit's look from the owner's deck theme: its cached colours and font names, or why not.

The deck kit works a ``[presentation] theme`` out once and caches it at ``paths.theme_file``.
The cockpit reads that file, never works a theme out, and takes from it only what it can
check: six-digit hex colours and font names of letters, digits, spaces and hyphens. Anything
else drops the whole theme, so a broken or edited file never puts CSS of its own into a page.
Fonts are asked for by name only: the page loads nothing, so they show when installed locally.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from h2h_advisor import paths
from h2h_advisor.config import Presentation

HEX = re.compile(r"#[0-9A-Fa-f]{6}")
FONT = re.compile(r"[A-Za-z0-9][A-Za-z0-9 -]{0,39}")
SETUP = "run /h2h-advisor:setup to preview it"

# cockpit colour -> the deck token it takes, by day and by night
LIGHT = {
    "bg": "--card", "ink": "--ink", "muted": "--muted", "rule": "--light-2", "panel": "--light",
    "track": "--light", "band": "--dark", "band-ink": "--light", "band-muted": "--muted-d",
    "tab-on": "--accent", "link": "--accent-2",
}  # fmt: skip
DARK = {
    "bg": "--dark", "ink": "--light", "muted": "--muted-d", "rule": "--rule-d", "panel": "--panel",
    "track": "--track-d", "band": "--panel", "band-ink": "--light", "band-muted": "--muted-d",
    "tab-on": "--accent", "link": "--accent",
}  # fmt: skip


@dataclass(frozen=True)
class Theme:
    light: dict[str, str]
    dark: dict[str, str]
    head_font: str | None
    body_font: str | None


@dataclass(frozen=True)
class Look:
    """The theme to show, or None with ``note`` saying why the owner's theme is not shown."""

    theme: Theme | None = None
    note: str | None = None


def load(presentation: Presentation) -> Look:
    name = presentation.theme
    if name is None:
        return Look()
    try:
        raw = json.loads(paths.theme_file(name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Look(note=f'Your theme "{name}" has no cached colours yet: {SETUP}.')
    except (OSError, ValueError):
        return Look(note=f'Your theme "{name}" could not be read: {SETUP} again.')
    if not isinstance(raw, dict) or raw.get("theme") != name:
        return Look(note=f'The cached colours are for another theme than "{name}": {SETUP}.')
    tokens = raw.get("tokens")
    used = {*LIGHT.values(), *DARK.values()}
    if not isinstance(tokens, dict) or not all(
        isinstance(tokens.get(t), str) and HEX.fullmatch(tokens[t]) for t in used
    ):
        return Look(note=f'Your theme "{name}" has a colour the cockpit cannot use: {SETUP} again.')
    fonts = raw.get("fonts") if isinstance(raw.get("fonts"), dict) else {}
    return Look(
        Theme(
            light={k: tokens[t] for k, t in LIGHT.items()},
            dark={k: tokens[t] for k, t in DARK.items()},
            head_font=_font(fonts.get("head")),
            body_font=_font(fonts.get("body")),
        )
    )


def _font(name: object) -> str | None:
    return name if isinstance(name, str) and FONT.fullmatch(name) else None
