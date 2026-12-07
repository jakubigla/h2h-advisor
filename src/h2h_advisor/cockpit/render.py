"""The cockpit's HTML: the model (``Advisor.cockpit()``'s envelope) in, one page out.

- ``home``: headed by the moves to make, with the projection source, each site's login and
  the live data's age; a row per league (matchup, an outlook meter from as is to with the
  planned moves, adds left, the next move, data age); the to-do list across leagues by day,
  today first; each league's data age.
- ``league``: one league's figures, its scoreboard (a win-chance bar per category around
  50%) beside its own to-do list, then the add plan, sits, claims, long-term upgrades,
  opponent, trade ideas ("not scanned yet" without them), notes, facts and each source's age.

A data age is the oldest *live* source's (``SOURCES``: what moves during a matchup, such as
rosters), so a weekly history cached for days never reads as an old refresh. Ages and tags
are judged when the page is served, not when the refresh generated the snapshot: a source is
"due for refresh" when its age now is past its cache limit (the config's ``ttl_s``, in
``model.data["ttl_s"]``), whatever the refresh's ``stale`` flag said; else "not loaded" when
the refresh saw it stale (never fetched, its site needs login, or its last load failed); else
"fresh".

Every page has a league switcher. Every link is built from ``base``, the start's
``/s/<token>/`` prefix, so it stays inside it; a refusal (``message`` without ``base``)
links nowhere. Every value goes through ``_e`` (``html.escape``): names come from other
sites' pages. One inline stylesheet under the response's CSP nonce and no ``style``
attribute, since the CSP allows only that sheet: a meter's or bar's position is an ``at-N``
(left N%) or ``w-N`` (width N%) class whose rule the page's sheet carries. No script,
nothing from the network: the owner's theme (``model.data["look"]``, a ``theme.Look``) gives
colours and asks for fonts by local name only. Every page says the moves are the owner's to
make by hand.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from html import escape
from typing import Any

from h2h_advisor.analysis.streamers import AddPlan
from h2h_advisor.cockpit.theme import Look
from h2h_advisor.models import Category, LeagueSettings, Matchup
from h2h_advisor.service import Envelope, SourceAge, TodoItem

TITLE = "h2h-advisor cockpit"
READ_ONLY = (
    "Read-only: this page shows what the last refresh generated from h2h-advisor's local cache, "
    "notes and config. It never opens Chrome or loads a page from Yahoo, Basketball Monster or "
    "ESPN, and changes nothing anywhere. "
    "Every move on it is yours to make by hand on Yahoo."
)
EMPTY = (
    "Nothing was cached when the cockpit was generated. Run /h2h-advisor:refresh in Claude Code "
    "or h2h-advisor refresh in a terminal, then reload this page."
)
NOT_GENERATED_HINT = (
    "The cockpit shows only what a refresh generated: run /h2h-advisor:refresh in Claude Code "
    "or h2h-advisor refresh in a terminal, then reload this page."
)
NO_WEEK = "No week analysis from the cache: the notices below say what is missing."
NOT_SCANNED = "Not scanned yet: run /h2h-advisor:refresh (h2h-advisor refresh in a terminal), then reload this page."
SITE_NAMES = {"yahoo": "Yahoo", "bbm": "Basketball Monster"}
OBJECTIVES = {"one_win": "one win: a majority of categories", "categories": "every category counts"}
BUILD_SOURCES = {"pinned": "season, from config", "inferred": "season, inferred", "week": "this week's", "none": "none"}
STATUS_WORDS = {
    "locked_win": "locked win",
    "likely_win": "likely win",
    "swing": "swing",
    "tied": "tied",
    "likely_loss": "likely loss",
    "locked_loss": "locked loss",
}
STATUS_CLASS = {"locked_win": "win", "likely_win": "win", "likely_loss": "lose", "locked_loss": "lose"}
PERCENT_CATS = frozenset({Category.FG_PCT, Category.FT_PCT})

SANS = '-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif'
# the default look by day and by night; a theme replaces all but the win, loss and warning colours
LIGHT = {
    "bg": "#ffffff", "ink": "#14171c", "muted": "#5b6472", "rule": "#e4e6ea", "panel": "#f4f6fb",
    "track": "#eef0f3", "band": "#12161d", "band-ink": "#ffffff", "band-muted": "#aeb6c4",
    "tab-on": "#ffffff", "link": "#1f4fd1", "win": "#1f4fd1", "lose": "#c2410c",
    "warn-bg": "#fdebdc", "warn-ink": "#8a3405", "note-bg": "#fdf3ea", "note-line": "#f3d3b8", "note-ink": "#6b2c06",
}  # fmt: skip
DARK = {
    "bg": "#0f1217", "ink": "#eef0f3", "muted": "#a3abb8", "rule": "#262b33", "panel": "#171b22",
    "track": "#1e232b", "band": "#07090c", "band-ink": "#ffffff", "band-muted": "#a3abb8",
    "tab-on": "#ffffff", "link": "#8fb0ff", "win": "#8fb0ff", "lose": "#ff9a5c",
    "warn-bg": "#4a2a12", "warn-ink": "#ffb37a", "note-bg": "#3a2410", "note-line": "#7a4a20", "note-ink": "#ffd2ae",
}  # fmt: skip

CSS = """
*{box-sizing:border-box;min-width:0}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 var(--body-font);overflow-x:clip}
h1,h2{font-family:var(--head-font)}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:1288px;margin-left:auto;margin-right:auto;padding:0 max(4vw,16px)}
header.band{background:var(--band);color:var(--band-ink)}
.top{display:flex;flex-wrap:wrap;gap:4px 24px;align-items:center;justify-content:space-between;min-height:48px}
.brand{color:var(--band-ink);font-weight:700;font-size:17px}.brand span{font-weight:400;color:var(--band-muted)}
a.brand:hover{text-decoration:none}
.ro{color:var(--band-muted);font-size:13px}
nav.tabs{display:flex;flex-wrap:wrap;gap:0 28px}
.tab{color:var(--band-muted);font-size:14px;font-weight:600;padding:10px 0 8px;border-bottom:3px solid transparent;white-space:nowrap}
.tab:hover{color:var(--band-ink);text-decoration:none}
.tab.on{color:var(--band-ink);border-bottom-color:var(--tab-on)}
main{padding-bottom:48px}
section{margin-top:36px}
.hero{display:flex;flex-wrap:wrap;gap:20px 48px;align-items:flex-end;justify-content:space-between;margin-top:32px}
.hero .title{flex:1 1 420px}
h1{margin:0;font-size:40px;line-height:1.08;letter-spacing:-.02em;font-weight:750}
h2{margin:0 0 10px;font-size:22px;letter-spacing:-.01em}
.date,.sub{margin:0 0 6px;color:var(--muted)}.sub{margin:6px 0 10px}
dl.facts{margin:0;display:flex;flex-wrap:wrap;gap:6px 32px}
dl.facts dt{color:var(--muted);font-size:13px}dl.facts dd{margin:0;font-weight:600}
.fig{font-size:32px;font-weight:750;letter-spacing:-.02em;line-height:1.15}
.num{font-variant-numeric:tabular-nums;white-space:nowrap}
.muted{color:var(--muted)}.small{font-size:13px}
.win{color:var(--win)}.lose{color:var(--lose)}
.tag{display:inline-block;font-size:12px;font-weight:600;line-height:20px;padding:0 8px;border-radius:10px;margin-left:6px;white-space:nowrap;vertical-align:1px}
.tag.warn{background:var(--warn-bg);color:var(--warn-ink)}
.tag.ok{background:color-mix(in srgb,var(--link) 14%,var(--bg));color:var(--ink)}
.tag.mute{background:var(--panel);color:var(--ink)}
ul.notices{list-style:none;padding:0;margin:0;display:flex;flex-direction:column;gap:6px}
section.notes{margin-top:20px}
ul.notices li{padding:10px 14px;background:var(--note-bg);border:1px solid var(--note-line);border-radius:8px;color:var(--note-ink)}
.lhead{display:flex;flex-wrap:wrap;gap:8px 24px;padding-bottom:8px;color:var(--muted);font-size:13px}
.lrow{display:flex;flex-wrap:wrap;gap:12px 24px;padding:18px 0;align-items:center;border-top:1px solid var(--rule)}
.c-name{flex:2 1 220px}.c-meter{flex:3 1 300px}.c-adds{flex:0 0 72px;text-align:right}.c-next{flex:2 1 240px}
.lg{font-size:19px;font-weight:700;overflow-wrap:anywhere}
.mhead{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 10px;margin-bottom:8px}
.mhead .with{font-size:26px;font-weight:750;letter-spacing:-.02em}
.meter{position:relative;height:14px}
.meter i{position:absolute;display:block}
.meter .track{left:0;right:0;top:5px;height:4px;border-radius:2px;background:var(--track)}
.meter .mid{top:0;width:1px;height:14px;background:var(--muted)}
.meter .span{top:4px;height:6px;border-radius:3px;background:currentColor}
.meter .dot{top:0;width:14px;height:14px;margin-left:-7px;border-radius:7px;background:currentColor}
.meter .dot.asis{background:var(--bg);border:2px solid currentColor;width:12px;height:12px;margin-left:-6px;top:1px}
.scale{display:flex;justify-content:space-between;margin-top:2px}
.split{display:flex;flex-wrap:wrap;gap:32px 56px;align-items:flex-start}
.split>.main{flex:999 1 600px}.split>aside{flex:1 1 300px}
aside.panel{background:var(--panel);border-radius:10px;padding:20px 22px}
.day{display:flex;gap:20px;padding:14px 0;border-top:1px solid var(--rule)}
.dlabel{flex:0 0 132px}.dlabel .fig{font-size:20px}.dlabel.today{color:var(--link)}
ol.todo{flex:1 1 0;margin:0;padding:0;list-style:none;display:flex;flex-direction:column;gap:10px}
ol.todo a{font-weight:600}
aside .day{display:block;padding:10px 0}aside .dlabel .fig{font-size:15px;font-weight:650;letter-spacing:0}
ul.lines{list-style:none;margin:0;padding:0;border-top:1px solid var(--rule)}
ul.lines li{padding:8px 0;border-bottom:1px solid var(--rule)}
.ages{display:flex;flex-wrap:wrap;gap:2px 12px;justify-content:space-between;padding:8px 0;border-top:1px solid var(--rule);overflow-wrap:anywhere}
.ages>.num{margin-left:auto}
.grid2,.grid3{display:grid;gap:40px 56px}
.grid2{grid-template-columns:repeat(auto-fit,minmax(min(100%,440px),1fr))}
.grid3{grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr))}
.scroll{overflow-x:auto}
table{width:100%;border-collapse:collapse}
th{font-size:13px;font-weight:500;color:var(--muted);text-align:left;padding:6px 10px 6px 0;border-bottom:1px solid color-mix(in srgb,var(--ink) 25%,var(--bg))}
td{padding:9px 10px 9px 0;border-bottom:1px solid var(--rule);vertical-align:top}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.b{font-weight:650}
.barcell{display:flex;align-items:center;gap:8px;min-width:180px}
.bar{position:relative;flex:1 1 0;height:16px;background:var(--track);border-radius:3px}
.bar i{position:absolute;display:block}
.bar .mid{top:-3px;bottom:-3px;width:1px;background:var(--muted)}
.bar .fill{top:3px;height:10px;border-radius:2px;background:currentColor}
.barcell .num{flex:0 0 40px;text-align:right;font-weight:600}
footer{border-top:1px solid var(--rule);padding:16px 0 32px;color:var(--muted);font-size:13px}
footer p{margin:0 0 4px}
@media(max-width:600px){h1{font-size:32px}.fig{font-size:26px}.c-adds{text-align:left}.day{flex-direction:column;gap:4px}.dlabel{flex:none}.lhead{display:none}}
"""


# -- formatting ----------------------------------------------------------------------


def _e(value: object) -> str:
    return escape("" if value is None else str(value))


def _day(d: date) -> str:
    return f"{d:%a} {d.day} {d:%b}"


def _days(days: Iterable[date]) -> str:
    return ", ".join(f"{d:%a}" for d in sorted(days)) or "none"


def _pct(p: float) -> str:
    return f"{p:.0%}"


def _ago(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "never fetched"
    seconds = max(0, int((now - at).total_seconds()))
    if seconds < 90:
        return "just now"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} min ago"
    if seconds < 36 * 3600:
        return f"{round(seconds / 3600)} h ago"
    return f"{round(seconds / 86400)} d ago"


def _tag(text: str, cls: str, title: str = "") -> str:
    tip = f' title="{_e(title)}"' if title else ""
    return f'<span class="tag {cls}"{tip}>{_e(text)}</span>'


def _stat(c: Category, v: float) -> str:
    return f"{v:.3f}" if c in PERCENT_CATS else f"{v:.0f}"


def _cats(cats: Iterable[Category]) -> str:
    return ", ".join(sorted(c.value for c in cats)) or "none"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _at(share: float) -> int:
    """A share of a track (0 to 1) as a whole percent inside it."""
    return max(0, min(100, round(share * 100)))


# -- the page -------------------------------------------------------------------------


def _vars(colours: dict[str, str]) -> str:
    return ";".join(f"--{k}:{v}" for k, v in colours.items())


def _sheet(body: str, look: Look | None) -> str:
    """The page's one stylesheet: its colours (the theme's, else the default), its fonts, the
    rules, and a rule for each ``at-N``/``w-N`` position class the body uses."""
    theme = look.theme if look else None
    light, dark = dict(LIGHT), dict(DARK)
    if theme is not None:
        light.update(theme.light)
        dark.update(theme.dark)
    head = f'"{theme.head_font}",{SANS}' if theme and theme.head_font else SANS
    text = f'"{theme.body_font}",{SANS}' if theme and theme.body_font else SANS
    used = sorted(
        {tok for classes in re.findall(r'class="([^"]*)"', body) for tok in classes.split() if re.fullmatch(r"(at|w)-\d{1,3}", tok)}
    )  # fmt: skip
    positions = "".join(f".{tok}{{{'left' if tok.startswith('at') else 'width'}:{tok.split('-')[1]}%}}" for tok in used)
    return (
        f":root{{color-scheme:light dark;{_vars(light)};--head-font:{head};--body-font:{text}}}"
        f"@media(prefers-color-scheme:dark){{:root{{{_vars(dark)}}}}}{CSS}{positions}"
    )


def _tabs(model: Envelope, base: str, current: str | None) -> str:
    """The league switcher: every league, the current page marked (``current`` a league id,
    or None for home)."""
    pages = [(base, "All leagues", None), *((f"{base}league/{lg['league_id']}", lg["name"], lg["league_id"])
                                           for lg in model.data["leagues"])]  # fmt: skip
    links = []
    for href, name, lid in pages:
        on = lid == current
        mark = ' class="tab on" aria-current="page"' if on else ' class="tab"'
        links.append(f'<a{mark} href="{_e(href)}">{_e(name)}</a>')
    return f'<nav class="wrap tabs" aria-label="Leagues">{"".join(links)}</nav>'


def _page(title: str, body: str, nonce: str, base: str | None, tabs: str = "", look: Look | None = None) -> str:
    """A whole page. Its header links home at ``base``, the start's prefix, or nowhere when
    ``base`` is None: a refused request must not be handed the prefix."""
    brand = "h2h-advisor <span>cockpit</span>"
    brand = f'<span class="brand">{brand}</span>' if base is None else f'<a class="brand" href="{_e(base)}">{brand}</a>'
    note = f"<p>{_e(look.note)}</p>" if look and look.note else ""
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{_e(title)}</title><style nonce="{_e(nonce)}">{_sheet(body, look)}</style></head><body>'
        f'<header class="band"><div class="wrap top">{brand}'
        '<span class="ro">Read-only: every move is yours to make by hand on Yahoo</span></div>'
        f"{tabs}</header><main>{body}</main>"
        f'<footer><div class="wrap"><p>{_e(READ_ONLY)}</p>{note}</div></footer></body></html>'
    )


def not_generated(reason: str, nonce: str, base: str) -> str:
    """The page served while no usable snapshot exists: why, and how to generate one."""
    return message("Nothing to show yet", f"{reason} {NOT_GENERATED_HINT}", nonce, base)


def message(title: str, text: str, nonce: str, base: str | None = None) -> str:
    return _page(title, f'<section class="wrap"><h1>{_e(title)}</h1><p>{_e(text)}</p></section>', nonce, base)


def _notices(notices: Iterable[str]) -> str:
    items = "".join(f"<li>{_e(n)}</li>" for n in notices)
    return f'<section class="wrap notes"><ul class="notices">{items}</ul></section>' if items else ""


class _Num(str):
    """A prepared table cell or heading that is a number: right-aligned."""

    __slots__ = ()


def _cell(tag: str, text: str) -> str:
    return f'<{tag} class="n">{text}</{tag}>' if isinstance(text, _Num) else f"<{tag}>{text}</{tag}>"


def _table(head: Iterable[str], rows: Iterable[str]) -> str:
    """A table of headings (plain text; ``_Num`` ones right-aligned) and rows from ``_row``,
    in a box that scrolls sideways on a narrow screen."""
    cells = "".join(_cell("th", _Num(_e(h)) if isinstance(h, _Num) else _e(h)) for h in head)
    return f'<div class="scroll"><table><thead><tr>{cells}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'


def _row(*cells: str) -> str:
    """A table row of prepared (escaped) cells; ``_Num`` ones right-aligned."""
    return "<tr>" + "".join(_cell("td", c) for c in cells) + "</tr>"


def _lines(lines: Iterable[str], muted: bool = False) -> str:
    """Prepared (escaped) lines as a ruled list."""
    cls = ' class="muted"' if muted else ""
    return '<ul class="lines">' + "".join(f"<li{cls}>{line}</li>" for line in lines) + "</ul>"


def _section(heading: str, content: str) -> str:
    return f"<div><h2>{_e(heading)}</h2>{content}</div>"


# -- shared pieces --------------------------------------------------------------------


@dataclass(frozen=True)
class _Outlook:
    """The week's outlook on one scale: the win chance in a one-win league, expected
    categories won in a categories one, and the chance of the week build's target when the
    plan was ranked by one (``potential.target_cats``)."""

    measured: str
    as_is: float
    with_moves: float | None  # the plan's own total; None without a plan
    top: float  # the scale's end: 1 for a chance, the number of categories otherwise

    @property
    def percent(self) -> bool:
        return self.top == 1

    def text(self, value: float | None) -> str:
        if value is None:
            return "-"
        return _pct(value) if self.percent else f"{value:.1f}"

    @property
    def lean(self) -> str:
        """ "win" or "lose": where the outlook ends, with the plan's moves when there is a plan."""
        end = self.as_is if self.with_moves is None else self.with_moves
        return "win" if end >= self.top / 2 else "lose"

    def scale(self) -> tuple[str, str, str]:
        return ("0%", "50%", "100%") if self.percent else ("0", f"{self.top / 2:g}", f"{self.top:g}")


def _outlook(brief: dict[str, Any] | None) -> _Outlook | None:
    data = (brief or {}).get("analysis")
    if data is None:
        return None
    plan = brief["potential"] if brief else None
    if plan is not None and plan.target_cats is not None:
        return _Outlook(f"Chance of {plan.target_cats}+ categories", plan.base_target_prob, plan.target_prob, 1)
    if data["objective"] == "one_win":
        return _Outlook("Win chance", data["matchup_win_prob"], plan.matchup_win_prob if plan else None, 1)
    n = len(data["analysis"].categories) or 1
    return _Outlook("Expected categories", data["expected_cats_won"], plan.expected_cats_won if plan else None, n)


def _headline(brief: dict[str, Any] | None) -> tuple[str, str, str]:
    """(what is measured, as is, with the planned moves); "with moves" is the plan's own total."""
    o = _outlook(brief)
    return ("Outlook", "-", "-") if o is None else (o.measured, o.text(o.as_is), o.text(o.with_moves))


def _leaning(brief: dict[str, Any] | None) -> str:
    """ "win" or "lose" (``_Outlook.lean``); "" without a week analysis."""
    o = _outlook(brief)
    return "" if o is None else o.lean


def _meter(brief: dict[str, Any] | None) -> str:
    """The outlook on one track (``_Outlook``'s scale); a line at half, a hollow dot as is,
    a filled one with the plan's moves and the span between them."""
    o = _outlook(brief)
    if o is None:
        return '<span class="small muted">Outlook: no week analysis in the cache</span>'
    a = _at(o.as_is / o.top)
    b = None if o.with_moves is None else _at(o.with_moves / o.top)
    marks = ['<i class="track"></i><i class="mid at-50"></i>']
    if b is not None:
        marks.append(f'<i class="span at-{min(a, b)} w-{abs(b - a)}"></i>')
    marks.append(f'<i class="dot asis at-{a}"></i>')
    if b is not None:
        marks.append(f'<i class="dot moves at-{b}"></i>')
    measured, as_is, with_moves = o.measured, o.text(o.as_is), o.text(o.with_moves)
    low, half, top = o.scale()
    return (
        f'<div class="mhead"><span class="small muted">{_e(measured)}</span>'
        f'<span class="num muted">{_e(as_is)}</span><span class="muted">to</span>'
        f'<span class="num with {o.lean}">{_e(with_moves)}</span></div>'
        f'<div class="meter {o.lean}" role="img" aria-label="{_e(measured)} {_e(as_is)} as is, {_e(with_moves)} '
        f'with the planned moves">{"".join(marks)}</div>'
        f'<div class="scale small muted"><span>{low}</span><span>{half}</span><span>{top}</span></div>'
    )


def _matchup(league: dict[str, Any]) -> str:
    """'Week 6 vs Rivals' and the objective, as far as the cache knows them."""
    settings: LeagueSettings | None = league["settings"]
    matchup: Matchup | None = league["matchup"]
    if matchup is None:
        return "matchup not in the cache"
    week = f"Week {matchup.week}"
    if settings is not None:
        objective = OBJECTIVES[settings.scoring_type]
        week += f" ({_day(settings.week_start)} - {_day(settings.week_end)}), {objective}"
    return f"{week}, vs {matchup.opponent_name}"


# Every source label the service makes, by prefix: the config's ``ttl_s`` key its cache
# limit comes from (None: cached until it fails), and whether it is live, moving during a
# matchup. Slow ones (the league list, settings, season moves, the matchup history, season
# projections, the schedule, recent minutes) are cached for hours or days by design, so
# their age says nothing about how fresh the matchup's data is. A label not listed is live.
SOURCES: tuple[tuple[str, str | None, bool], ...] = (
    ("yahoo:leagues", "settings", False),
    ("yahoo:settings:", "settings", False),
    ("yahoo:moves:", "standings", False),
    ("yahoo:history:", None, False),
    ("bbm:ros", "bbm_ros", False),
    ("espn:schedule", "espn_schedule", False),
    ("espn:minutes", "espn_minutes", False),
    ("yahoo:week:", "matchup", True),
    ("yahoo:matchup:", "matchup", True),
    ("yahoo:roster:", "roster", True),
    ("yahoo:adds:", "adds", True),
    ("yahoo:free_agents:", "free_agents", True),
    ("yahoo:waivers:", "free_agents", True),
    ("yahoo:taken:", "free_agents", True),
    ("bbm:league:", "free_agents", True),
    ("bbm:day:", "bbm_day", True),
)
REFRESH_HINT = "/h2h-advisor:refresh in Claude Code, or h2h-advisor refresh in a terminal, reloads it."
NOT_LOADED_HINT = (
    "Not loaded: never fetched, its site needs login, or its last load failed (the notices say which). "
    "/h2h-advisor:refresh tries again; a login notice names /h2h-advisor:login."
)
NO_LIVE_DATA = "no live data read"


def _source(age: SourceAge) -> tuple[str | None, bool]:
    """The source's ``ttl_s`` key and whether it is live."""
    return next(((key, live) for prefix, key, live in SOURCES if age.source.startswith(prefix)), (None, True))


def _live(age: SourceAge) -> bool:
    return _source(age)[1]


def _span(seconds: int) -> str:
    """A cache limit in words, exactly, in its largest whole unit: 20 min, 1 h, 7 d, 90 min, 90 s."""
    for unit, name in ((86400, "d"), (3600, "h"), (60, "min")):
        if seconds >= unit and seconds % unit == 0:
            return f"{seconds // unit} {name}"
    return f"{seconds} s"


@dataclass(frozen=True)
class _Limits:
    """What a page needs to word data ages: now, the cache limits, the projection source."""

    now: datetime
    ttl_s: Mapping[str, int]
    bbm: bool

    @classmethod
    def of(cls, model: Envelope, now: datetime) -> _Limits:
        return cls(now, model.data["ttl_s"], model.data["projections"] == "bbm")

    def due(self, age: SourceAge) -> bool:
        """Past its cache limit now, when the page is served: a source fresh when the refresh
        generated the snapshot comes due as the snapshot ages."""
        key = _source(age)[0]
        return (
            age.fetched_at is not None
            and key is not None
            and (self.now - age.fetched_at).total_seconds() > self.ttl_s[key]
        )

    def due_hint(self) -> str:
        """The summary tag's tooltip, with the live sources' limits from the config."""
        named = [("rosters", "roster"), ("the matchup", "matchup"), ("free agents and waivers", "free_agents")]
        named += [("the opponent's adds", "adds")] + ([("day projections", "bbm_day")] if self.bbm else [])
        limits = ", ".join(f"{what} {_span(self.ttl_s[key])}" for what, key in named)
        return f"Older than its cache limit ({limits}): {REFRESH_HINT}"

    def source_hint(self, age: SourceAge) -> str:
        key = _source(age)[0]
        return f"Older than its {_span(self.ttl_s[key])} cache limit: {REFRESH_HINT}" if key else ""


def _oldest(ages: Iterable[SourceAge]) -> datetime | None:
    return min((a.fetched_at for a in ages if a.fetched_at is not None), default=None)


def _stale_tags(ages: list[SourceAge], limits: _Limits) -> str:
    """How many sources are due for refresh and how many were not loaded, each tag explained."""
    due = sum(1 for a in ages if limits.due(a))
    missing = sum(1 for a in ages if a.stale and not limits.due(a))
    tags = [_tag(f"{due} due for refresh", "warn", limits.due_hint())] if due else []
    tags += [_tag(f"{missing} not loaded", "warn", NOT_LOADED_HINT)] if missing else []
    return "".join(tags)


def _age_flag(ages: list[SourceAge], limits: _Limits) -> str:
    """Fresh only when some data was read and none of it is due or not loaded now."""
    return _stale_tags(ages, limits) or (_tag("fresh", "ok") if ages else _tag("no data", "warn"))


def _age_text(ages: list[SourceAge], now: datetime) -> str:
    """The live data's age (the oldest live source's); "oldest" over every source only when
    none is live, such as the league list's."""
    live = [a for a in ages if _live(a)]
    return _e(f"live {_ago(_oldest(live), now)}" if live else f"oldest {_ago(_oldest(ages), now)}")


def _age_cell(ages: list[SourceAge], limits: _Limits) -> str:
    return _age_text(ages, limits.now) + _age_flag(ages, limits)


def _live_fact(ages: list[SourceAge], limits: _Limits) -> str:
    """The home page's "Live data": the oldest live source's age across the leagues, or
    plainly none; no "fresh" here, so a league that read nothing never looks fresh."""
    live = [a for a in ages if _live(a)]
    text = _e(f"live {_ago(_oldest(live), limits.now)}") if live else _e(NO_LIVE_DATA)
    return text + _stale_tags(ages, limits)


def _todo_list(items: list[TodoItem], today: date, base: str, with_league: bool) -> str:
    """The to-do list by day, today first: a hanging day label, then that day's moves."""
    if not items:
        return '<p class="muted">Nothing to do: no planned move or sit.</p>'
    days: dict[date, list[TodoItem]] = {}
    for item in items:
        days.setdefault(item.day, []).append(item)
    out = []
    for day, moves in days.items():
        is_today = day == today
        label = '<div class="small">Today</div>' if is_today else ""
        lis = []
        for item in moves:
            href = f"{base}league/{item.league_id}"
            league = f'<a href="{_e(href)}">{_e(item.league)}</a> ' if with_league else ""
            contested = _tag("contested: make it first", "warn") if item.contested else ""
            lis.append(f"<li>{league}{_e(item.text)}{contested}</li>")
        out.append(
            f'<div class="day"><div class="dlabel{" today" if is_today else ""}">{label}'
            f'<div class="fig num">{_e(_day(day))}</div></div><ol class="todo">{"".join(lis)}</ol></div>'
        )
    return "".join(out)


def _login(site: dict[str, Any]) -> str:
    if not site["used"]:
        return "not used"
    if site["logged_in"] is None:
        return "login not checked yet"
    if site["logged_in"]:
        return "logged in"
    return f"needs login ({site['login_reason']}): run /h2h-advisor:setup"


def _fact(term: str, value: str) -> str:
    return f"<div><dt>{_e(term)}</dt><dd>{value}</dd></div>"


def _generated_fact(generated_at: datetime | None, now: datetime) -> list[str]:
    """When the shown snapshot was generated: the page is as of then, until the next refresh."""
    if generated_at is None:
        return []
    return [_fact("Generated", _e(_ago(generated_at, now)))]


# -- home -----------------------------------------------------------------------------


def _home_headline(items: list[TodoItem], leagues: int) -> str:
    if not items:
        return f"Nothing to do in {'your league' if leagues == 1 else 'any league'}"
    across = len({t.league_id for t in items})
    return f"{_plural(len(items), 'move')} to make {'in' if across == 1 else 'across'} {_plural(across, 'league')}"


def _league_row(league: dict[str, Any], base: str, limits: _Limits) -> str:
    brief = league["brief"] or {}
    week = (brief.get("analysis") or {}).get("analysis")
    nxt = league["todo"][0] if league["todo"] else None
    count = len(league["notices"])
    notices = _tag(_plural(count, "notice"), "warn") if count else ""
    href = f"{base}league/{league['league_id']}"
    nxt_day = "" if nxt is None else f'<div class="small muted">{_e(_day(nxt.day))}</div>'
    return (
        '<div class="lrow">'
        f'<div class="c-name"><a class="lg" href="{_e(href)}">{_e(league["name"])}</a>{notices}'
        f'<div class="muted">{_e(league["team"])}</div><div class="small muted">{_e(_matchup(league))}</div></div>'
        f'<div class="c-meter">{_meter(league["brief"])}</div>'
        f'<div class="c-adds"><div class="fig num">{_e("-" if week is None else week.adds_left)}</div>'
        '<div class="small muted">adds left</div></div>'
        f'<div class="c-next">{nxt_day}<div>{_e("nothing planned" if nxt is None else nxt.text)}</div>'
        f'<div class="small muted">Data: {_age_cell(league["ages"], limits)}</div></div>'
        "</div>"
    )


def home(model: Envelope, now: datetime, nonce: str, base: str, generated_at: datetime | None = None) -> str:
    data = model.data
    leagues: list[dict[str, Any]] = data["leagues"]
    every_age = [*model.ages, *(a for league in leagues for a in league["ages"])]
    limits = _Limits.of(model, now)
    today: date = data["today"]
    facts = [
        _fact("Projections", _e(SITE_NAMES[data["projections"]])),
        *(_fact(SITE_NAMES[name], _e(_login(site))) for name, site in data["sites"].items()),
        _fact("Live data", _live_fact(every_age, limits)),
        *_generated_fact(generated_at, now),
    ]
    headline = _home_headline(data["todo"], len(leagues)) if leagues else "No data yet"
    hero = (
        f'<section class="wrap hero"><div class="title"><p class="date">{_e(f"{today:%A} {today.day} {today:%B}")}</p>'
        f'<h1>{_e(headline)}</h1></div><dl class="facts">{"".join(facts)}</dl></section>'
    )
    body = [hero, _notices(model.notices)]
    if not leagues:
        body.append(f'<section class="wrap"><p>{_e(EMPTY)}</p></section>')
        return _page(TITLE, "".join(body), nonce, base, _tabs(model, base, None), data.get("look"))
    body.append(
        '<section class="wrap"><div class="lhead"><span class="c-name">League and matchup</span>'
        '<span class="c-meter">Outlook: as is, then with the planned moves</span>'
        '<span class="c-adds">Adds left</span><span class="c-next">Next move</span></div>'
        + "".join(_league_row(league, base, limits) for league in leagues)
        + "</section>"
    )
    ages = [_e("League list") + f'<span class="num muted">{_age_cell(model.ages, limits)}</span>']
    ages += [_e(lg["name"]) + f'<span class="num muted">{_age_cell(lg["ages"], limits)}</span>' for lg in leagues]
    body.append(
        '<section class="wrap split"><div class="main"><h2>To do</h2>'
        '<p class="sub">Claims go in today; adds and sits on the day named.</p>'
        f"{_todo_list(data['todo'], today, base, with_league=True)}</div>"
        '<aside><h2>Data</h2><p class="sub">What this page read from the local cache.</p>'
        + "".join(f'<div class="ages">{line}</div>' for line in ages)
        + "</aside></section>"
    )
    return _page(TITLE, "".join(body), nonce, base, _tabs(model, base, None), data.get("look"))


# -- one league -----------------------------------------------------------------------


def _bar(p: float) -> str:
    """A category's win chance as a bar from the line at 50%: right when winning, left when not."""
    at = _at(p)
    lean = "win" if p >= 0.5 else "lose"  # as the meter reads half, on the unrounded chance
    return (
        f'<div class="barcell {lean}"><div class="bar"><i class="mid at-50"></i>'
        f'<i class="fill at-{min(at, 50)} w-{abs(at - 50)}"></i></div><span class="num">{_pct(p)}</span></div>'
    )


def _scoreboard(data: dict[str, Any]) -> str:
    rows = [
        _row(
            f'<span class="b">{_e(o.category.value)}</span>',
            _Num(f"{_stat(o.category, o.my_now)}"),
            _Num(f"{_stat(o.category, o.opp_now)}"),
            _Num(f"{_stat(o.category, o.my_proj)}"),
            _Num(f"{_stat(o.category, o.opp_proj)}"),
            _bar(o.win_prob),
            f'<span class="b {STATUS_CLASS.get(o.status, "")}">{_e(STATUS_WORDS.get(o.status, o.status))}</span>',
        )
        for o in data["analysis"].categories
    ]
    head = ["Category", _Num("Me now"), _Num("Them now"), _Num("Me projected"), _Num("Them projected"),
            "Win chance (line at 50%)", "Status"]  # fmt: skip
    build = data["build"]
    lines = [
        (
            f"<b>Build ({_e(BUILD_SOURCES[build.source])}):</b> punt {_e(_cats(build.punt))}; "
            f"strong {_e(_cats(build.strong))}"
        ),
    ]
    if data["at_risk_strong"]:
        lines.append(f"<b>Strong but not safe this week:</b> {_e(_cats(data['at_risk_strong']))}")
    if "targets" in data:
        lines.append(f"<b>Categories to win (a majority):</b> {_e(_cats(data['targets']))}")
    return _table(head, rows) + _lines(lines)


def _gain(plan: AddPlan, gain: float) -> str:
    """A move's gain in its plan's unit: points of the target's chance, else as the engine gives it."""
    return f"{gain * 100:+.0f} pts" if plan.target_cats is not None else f"{gain:+.2f}"


def _plan(brief: dict[str, Any]) -> str:
    plan = brief["potential"]
    if plan is None:
        return '<p class="muted">No plan: the free agents are not in the cache.</p>'
    if plan.target_cats is not None:
        total = (
            f"Chance of {plan.target_cats}+ categories {_pct(plan.base_target_prob)} as is, "
            f"{_pct(plan.target_prob)} with these moves (the week build's target; expected categories "
            f"{plan.base_expected_cats:.1f} as is, {plan.expected_cats_won:.1f} with them)"
        )
    elif plan.objective == "one_win":
        total = f"Win chance {_pct(plan.base_win_prob)} as is, {_pct(plan.matchup_win_prob)} with these moves"
    else:
        total = (
            f"Expected categories {plan.base_expected_cats:.1f} as is, {plan.expected_cats_won:.1f} with these moves"
        )
    total += f"; adds left {plan.adds_left}."
    if not plan.moves:
        return f'<p class="sub">{_e(total)}</p>{_lines([_e(f"None qualify: {plan.reason}")])}'
    rows = []
    for m in plan.moves:
        flags = [
            _tag("claim: place it now", "warn") if m.claim else "",
            _tag("if still free", "mute") if m.if_free else "",
            _tag("IL park, no drop", "ok") if m.park else "",
            _tag("contested: make it first", "warn") if m.contested else "",
            _tag("drop costs season value", "warn") if m.ros_cost_flag else "",
        ]
        rows.append(
            _row(
                _e(_day(m.make_on or m.on)),
                _e(_day(m.on)),
                f'<span class="b">{_e(m.add.name)}</span>'
                + (f" ({_e(m.add.status)})" if m.add.status else "")
                + "".join(flags),
                _e(m.drop.name),
                _e(_days(m.usable_days)),
                _Num(f'<span class="b win">{_gain(plan, m.gain)}</span>'),
                _Num(f"{m.adds_left_after}"),
            )
        )
    head = ["Make it on", "Counts from", "Add", "Drop", "Plays", _Num("Gain"), _Num("Adds left after")]
    return f'<p class="sub">{_e(total)}</p>' + _table(head, rows)


def _sits(brief: dict[str, Any]) -> str:
    sits = brief["sits"]
    if sits is None:
        return _lines([_e(f"None: {brief['sit_reason'] or 'no sit pays'}")], muted=True)
    rows = []
    for s in sits.moves:
        instead = ", ".join(p.name for p in sits.starts.get(s.on, []))
        rows.append(
            _row(
                _e(_day(s.make_on or s.on)),
                _e(_day(s.on)),
                _e(s.player.name),
                _e(instead or "-"),
                _Num(f'<span class="b win">{s.gain:+.2f}</span>'),
            )
        )
    return _table(["Bench on", "For the game of", "Player", "Start in his place", _Num("Gain")], rows)


def _names(brief: dict[str, Any]) -> dict[str, str]:
    """Player key -> name, for the adds the brief names."""
    names: dict[str, str] = {}
    plan = brief["potential"]
    for m in plan.moves if plan else []:
        names[m.add.key] = m.add.name
    for option in brief["streamers"]:
        names[option.add.key] = option.add.name
        if option.follow_up is not None:
            names[option.follow_up.add.key] = option.follow_up.add.name
    for u in brief["upgrades"]:
        names[u.add.key] = u.add.name
    return names


def _claims(brief: dict[str, Any]) -> str:
    claims: dict[str, dict[str, Any]] = brief["claims"]
    if not claims:
        return _lines(["None of the adds named here is on waivers."], muted=True)
    names = _names(brief)
    items = []
    for key, claim in claims.items():
        clears = claim["waiver_clear"] or "not this week"
        kind = "a FAB bid" if claim["faab"] else "a claim"
        items.append(_e(f"{names.get(key, key)}: on waivers, clears {clears} ({kind})"))
    return _lines(items)


def _upgrades(brief: dict[str, Any]) -> str:
    if not brief["upgrades"]:
        return _lines(["None: no free agent beats anyone on the roster for the season."], muted=True)
    rows = [
        _row(
            _e(u.add.name) + (_tag("contested", "warn") if u.contested else ""),
            _e(u.drop.name),
            _Num(f'<span class="b win">{u.ros_value_gain:+.2f}</span>'),
            _e(_days(u.usable_days_this_week)),
        )
        for u in brief["upgrades"]
    ]
    return _table(["Add", "Drop", _Num("Season value gain"), "Plays this week"], rows)


def _opponent(brief: dict[str, Any]) -> str:
    activity = brief.get("opponent_activity")
    if activity is None:
        return _lines(["Their moves are unknown, so their adds are not counted (see the notices)."], muted=True)
    used = "unknown" if activity.adds_used is None else str(activity.adds_used)
    if activity.adds_used is not None and not activity.adds_complete:
        used = f"at least {used}"
    lines = [
        f"{activity.moves} moves this season, {activity.adds_per_week:.1f} adds a week",
        f"Adds this week: {used} used, {activity.adds_left} left; the model expects {activity.expected_adds}",
        f"Win chance against their roster as it stands: {_pct(activity.matchup_win_prob_as_rostered)}",
    ]
    lines += [
        f"Likely to add {a.add.name} for {a.drop.name} (plays {_days(a.games)}): modelled, not made"
        for a in activity.adds
    ]
    return _lines(_e(line) for line in lines)


def _trades(trades: dict[str, Any] | None) -> str:
    if trades is None:
        return _lines([_e(NOT_SCANNED)])
    if not trades["proposals"]:
        return _lines([_e(trades["reason"])], muted=True)
    rows = [
        _row(
            _e(p.team_name),
            _e(p.give.player.name),
            _e(p.get.player.name),
            _Num(f'<span class="b win">{p.my_gain:+.2f}</span>'),
            _Num(f"{p.their_gain:+.2f}"),
            _e("works for both" if p.fit == "works_for_both" else "works for me")
            + "".join(_tag(f, "mute") for f in p.flags),
        )
        for p in trades["proposals"]
    ]
    return _table(["Team", "You give", "You get", _Num("Your gain"), _Num("Their gain"), "Fit"], rows) + (
        '<p class="sub small">Only ideas: you propose any trade on Yahoo by hand.</p>'
    )


def _notes(league: dict[str, Any], today: date) -> str:
    lines = []
    for b in league["week_builds"]:
        parts = [f"{label} {', '.join(c)}" for label, c in (("punt", b.punt), ("strong", b.strong)) if c]
        parts += [f"plans ranked by the chance of {b.target_cats}+ categories"] if b.target_cats is not None else []
        cats = "; ".join(parts)
        lines.append(f"#{b.id} week build: {cats}, until {b.until.isoformat()}{f' ({b.reason})' if b.reason else ''}")
    for n in league["notes"]:
        action = "keep" if n.kind == "keep" else "drop first"
        ends = "ends today" if n.until == today else f"until {n.until.isoformat()}"
        lines.append(f"#{n.id} {action} {n.player}, {ends}{f' ({n.reason})' if n.reason else ''}")
    if not lines:
        return _lines(["No active note or week build."], muted=True)
    return _lines(_e(line) for line in lines)


def _source_state(age: SourceAge, limits: _Limits) -> str:
    if limits.due(age):
        return _tag("due for refresh", "warn", limits.source_hint(age))
    if age.stale:
        return _tag("not loaded", "warn", NOT_LOADED_HINT)
    return _tag("fresh", "ok")


def _sources_table(ages: list[SourceAge], limits: _Limits) -> str:
    rows = [
        _row(
            _e(a.source),
            _e("-" if a.fetched_at is None else f"{a.fetched_at:%Y-%m-%d %H:%M} UTC"),
            _e(_ago(a.fetched_at, limits.now)),
            "live" if _live(a) else "slow",
            _source_state(a, limits),
        )
        for a in sorted(ages, key=lambda a: a.source)
    ]
    return _table(["Source", "Fetched at", "Age", "Kind", "State"], rows)


def league(
    model: Envelope,
    league: dict[str, Any],
    now: datetime,
    nonce: str,
    base: str,
    generated_at: datetime | None = None,
) -> str:
    today = model.data["today"]
    brief = league["brief"] or {}
    measured, as_is, with_moves = _headline(brief)
    week = (brief.get("analysis") or {}).get("analysis")
    lean = _leaning(brief)
    figures = [
        _fact(
            measured,
            f'<span class="num muted">{_e(as_is)}</span> <span class="small muted">as is, then</span> '
            f'<span class="num fig {lean}">{_e(with_moves)}</span> <span class="small muted">with moves</span>',
        ),
        _fact("Adds left", f'<span class="num fig">{_e("-" if week is None else week.adds_left)}</span>'),
        _fact("Data", _age_cell(league["ages"], _Limits.of(model, now))),
        *_generated_fact(generated_at, now),
    ]
    hero = (
        f'<section class="wrap hero"><div class="title"><h1>{_e(league["name"])}</h1>'
        f'<p class="sub">{_e(league["team"])}: {_e(_matchup(league))}</p></div>'
        f'<dl class="facts">{"".join(figures)}</dl></section>'
    )
    body = [hero, _notices(league["notices"])]
    board = _scoreboard(brief["analysis"]) if brief.get("analysis") else f"<p>{_e(NO_WEEK)}</p>"
    body.append(
        f'<section class="wrap split"><div class="main"><h2>{"Scoreboard" if week else "This week"}</h2>{board}</div>'
        '<aside class="panel"><h2>To do in this league</h2>'
        f"{_todo_list(league['todo'], today, base, with_league=False)}</aside></section>"
    )
    if brief.get("analysis") is not None:
        body.append(f'<section class="wrap"><h2>Add plan</h2>{_plan(brief)}</section>')
        body.append(
            '<section class="wrap grid2">'
            + _section("Sits", _sits(brief))
            + _section("Claims on waivers", _claims(brief))
            + _section("Long-term upgrades", _upgrades(brief))
            + _section("Opponent", _opponent(brief))
            + "</section>"
        )
    body.append(f'<section class="wrap"><h2>Trade ideas</h2>{_trades(league["trades"])}</section>')
    facts = brief.get("facts") or []
    tail = [_section("Notes and week builds", _notes(league, today))]
    if facts:
        tail.append(_section("Facts", _lines(_e(f) for f in facts)))
    body.append(f'<section class="wrap grid3">{"".join(tail)}</section>')
    body.append(
        '<section class="wrap"><h2>Data</h2><p class="sub">Live sources move during the matchup; slow ones are '
        "cached for hours or days by design. Due for refresh: older than its cache limit; not loaded: never "
        "fetched, its site needs login, or its last load failed.</p>"
        f"{_sources_table(league['ages'], _Limits.of(model, now))}</section>"
    )
    tabs = _tabs(model, base, league["league_id"])
    return _page(f"{league['name']} - {TITLE}", "".join(body), nonce, base, tabs, model.data.get("look"))
