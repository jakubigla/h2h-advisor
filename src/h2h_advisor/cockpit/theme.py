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
    """The theme to show (None: the default look), and ``note``, one quiet line saying why the
    owner's theme is not shown, or not whole, and how to get it."""

    theme: Theme | None = None
    note: str | None = None


NO_THEME = "No theme set: /h2h-advisor:setup can give the cockpit your deck theme's colours."
READABLE = 4.5  # WCAG contrast for body text


def load(presentation: Presentation) -> Look:
    name = presentation.theme
    if name is None:
        return Look(note=NO_THEME)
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
    dark = {k: tokens[t] for k, t in DARK.items()}
    # the kit never checks its accent on its dark grounds: the page and the panels (a league's to-do)
    if min(contrast(dark["link"], dark["bg"]), contrast(dark["link"], dark["panel"])) < READABLE:
        dark["link"] = dark["ink"]
    fonts = raw.get("fonts") if isinstance(raw.get("fonts"), dict) else {}
    head, body = _font(fonts.get("head")), _font(fonts.get("body"))
    given = [f for f in (fonts.get("head"), fonts.get("body")) if f is not None]
    dropped = len(given) > sum(f is not None for f in (head, body))
    note = f'Your theme "{name}" names a font the cockpit cannot use, so it uses the system font: {SETUP} again.'
    return Look(Theme({k: tokens[t] for k, t in LIGHT.items()}, dark, head, body), note if dropped else None)


def _font(name: object) -> str | None:
    return name if isinstance(name, str) and FONT.fullmatch(name) else None


def contrast(a: str, b: str) -> float:
    """WCAG contrast ratio of two ``#rrggbb`` colours, 1 to 21."""

    def luminance(colour: str) -> float:
        channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)
