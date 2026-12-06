"""The cockpit's HTML: the model (``Advisor.cockpit()``'s envelope) in, one page out.

- ``home``: the projection source, each site's login state and the oldest data shown; the
  to-do list across leagues, today first; one row per league (matchup, the win chance or
  expected categories as is and with the planned moves, adds left, the next move, data age).
- ``league``: one league's scoreboard and build, add plan, sits, claims, long-term
  upgrades, opponent, trade ideas ("not scanned yet" without them), notes, facts, notices,
  each source's age and its own to-do list.

Every link is built from ``base``, the start's ``/s/<token>/`` prefix, so it stays inside it;
a refusal (``message`` without ``base``) links nowhere.
Every value goes through ``_e`` (``html.escape``): names come from other sites' pages.
One inline stylesheet under the response's CSP nonce, system fonts, no script, nothing
from the network. Every page says the moves are the owner's to make by hand.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime
from html import escape
from typing import Any

from h2h_advisor.models import Category, LeagueSettings, Matchup
from h2h_advisor.service import Envelope, SourceAge, TodoItem

TITLE = "h2h-advisor cockpit"
READ_ONLY = (
    "Read-only: this page reads only h2h-advisor's local cache, notes and config. It never opens "
    "Chrome or loads a page from Yahoo, Basketball Monster or ESPN, and changes nothing anywhere. "
    "Every move on it is yours to make by hand on Yahoo."
)
EMPTY = (
    "Nothing is cached yet. Run h2h-advisor refresh in a terminal (or ask Claude for the daily "
    "brief), then reload this page."
)
NO_WEEK = "No week analysis from the cache: the notices below say what is missing."
NOT_SCANNED = (
    "Not scanned yet: ask Claude for trade ideas in this league, or run h2h-advisor refresh in a "
    "terminal, then reload this page."
)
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
STATUS_CLASS = {"locked_win": "good", "likely_win": "good", "likely_loss": "bad", "locked_loss": "bad"}
PERCENT_CATS = frozenset({Category.FG_PCT, Category.FT_PCT})

CSS = """
:root{color-scheme:light dark;--fg:#1d1d1f;--muted:#6e6e73;--bg:#f5f5f7;--card:#fff;--line:#e3e3e8;
--accent:#0a5cd6;--warn:#a34a00;--warn-bg:#fff4e5;--good:#1a7f37;--bad:#c4302b}
@media (prefers-color-scheme:dark){:root{--fg:#f2f2f7;--muted:#a1a1a6;--bg:#111113;--card:#1c1c1f;
--line:#2c2c31;--accent:#5b9cff;--warn:#ffb35c;--warn-bg:#3a2a12;--good:#4ac26b;--bad:#ff6b63}}
*{box-sizing:border-box}
body{margin:0;font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:var(--fg);
background:var(--bg)}
header.top{display:flex;gap:16px;align-items:baseline;flex-wrap:wrap;padding:14px 24px;
border-bottom:1px solid var(--line);background:var(--card)}
header.top .brand{font-weight:650;color:var(--fg);text-decoration:none;font-size:17px}
header.top .ro{color:var(--muted);font-size:13px}
main{max-width:1180px;margin:0 auto;padding:20px 24px 8px}
footer{max-width:1180px;margin:0 auto;padding:12px 24px 32px;color:var(--muted);font-size:13px}
h1{font-size:24px;margin:4px 0}h2{font-size:17px;margin:28px 0 8px}
h3{font-size:12px;margin:14px 0 4px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
a{color:var(--accent)}
.sub{color:var(--muted);margin:0 0 12px}
.strip{display:flex;flex-wrap:wrap;gap:8px 22px;padding:10px 14px;background:var(--card);
border:1px solid var(--line);border-radius:10px}
.strip b{font-weight:600}
.box{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:6px 16px 10px}
table{border-collapse:separate;border-spacing:0;width:100%;background:var(--card);border:1px solid var(--line);
border-radius:10px;overflow:hidden}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600;text-transform:uppercase;letter-spacing:.03em}
tr:last-child td{border-bottom:0}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
ul.notices{list-style:none;padding:0;margin:10px 0}
ul.notices li{background:var(--warn-bg);border-left:3px solid var(--warn);padding:6px 10px;margin:0 0 6px;
border-radius:4px}
ol.todo{padding-left:22px;margin:4px 0 8px}ol.todo li{margin:4px 0}
ul.plain{padding-left:20px;margin:6px 0}ul.plain li{margin:3px 0}
.tag{display:inline-block;font-size:11px;font-weight:600;padding:0 7px;border-radius:9px;margin-left:6px;
border:1px solid currentColor;vertical-align:1px;white-space:nowrap}
.stale{color:var(--warn)}.fresh{color:var(--good)}.contested{color:var(--bad)}.muted{color:var(--muted)}
.good{color:var(--good)}.bad{color:var(--bad)}
.big{font-size:19px;font-weight:650}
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


def _tag(text: str, cls: str) -> str:
    return f'<span class="tag {cls}">{_e(text)}</span>'


def _stat(c: Category, v: float) -> str:
    return f"{v:.3f}" if c in PERCENT_CATS else f"{v:.0f}"


def _cats(cats: Iterable[Category]) -> str:
    return ", ".join(sorted(c.value for c in cats)) or "none"


def _page(title: str, body: str, nonce: str, base: str | None) -> str:
    """A whole page. Its header links home at ``base``, the start's prefix, or nowhere when
    ``base`` is None: a refused request must not be handed the prefix."""
    brand = f'<span class="brand">{TITLE}</span>' if base is None else f'<a class="brand" href="{_e(base)}">{TITLE}</a>'
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<title>{_e(title)}</title><style nonce="{_e(nonce)}">{CSS}</style></head><body>'
        f'<header class="top">{brand}'
        '<span class="ro">Read-only: every move is yours to make by hand on Yahoo</span></header>'
        f"<main>{body}</main><footer>{_e(READ_ONLY)}</footer></body></html>"
    )


def message(title: str, text: str, nonce: str, base: str | None = None) -> str:
    return _page(title, f"<h1>{_e(title)}</h1><p>{_e(text)}</p>", nonce, base)


def _notices(notices: Iterable[str]) -> str:
    items = "".join(f"<li>{_e(n)}</li>" for n in notices)
    return f'<ul class="notices">{items}</ul>' if items else ""


class _Num(str):
    """A prepared table cell or heading that is a number: right-aligned."""

    __slots__ = ()


def _cell(tag: str, text: str) -> str:
    return f'<{tag} class="n">{text}</{tag}>' if isinstance(text, _Num) else f"<{tag}>{text}</{tag}>"


def _table(head: Iterable[str], rows: Iterable[str]) -> str:
    """A table of headings (plain text; ``_Num`` ones right-aligned) and rows from ``_row``."""
    cells = "".join(_cell("th", _Num(_e(h)) if isinstance(h, _Num) else _e(h)) for h in head)
    return f"<table><thead><tr>{cells}</tr></thead><tbody>{''.join(rows)}</tbody></table>"


def _row(*cells: str) -> str:
    """A table row of prepared (escaped) cells; ``_Num`` ones right-aligned."""
    return "<tr>" + "".join(_cell("td", c) for c in cells) + "</tr>"


# -- shared pieces --------------------------------------------------------------------


def _headline(brief: dict[str, Any] | None) -> tuple[str, str, str]:
    """(what is measured, as is, with the planned moves): the win chance in a one-win league,
    expected categories won in a categories one; "with moves" is the plan's own total."""
    data = (brief or {}).get("analysis")
    if data is None:
        return "Outlook", "-", "-"
    plan = brief["potential"] if brief else None
    if data["objective"] == "one_win":
        return "Win chance", _pct(data["matchup_win_prob"]), _pct(plan.matchup_win_prob) if plan else "-"
    return "Expected categories", f"{data['expected_cats_won']:.1f}", f"{plan.expected_cats_won:.1f}" if plan else "-"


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


def _oldest(ages: Iterable[SourceAge]) -> datetime | None:
    return min((a.fetched_at for a in ages if a.fetched_at is not None), default=None)


def _age_cell(ages: list[SourceAge], now: datetime) -> str:
    """Fresh only when some data was read and none of it is stale."""
    stale = sum(1 for a in ages if a.stale)
    if stale:
        flag = _tag(f"{stale} stale", "stale")
    elif ages:
        flag = _tag("fresh", "fresh")
    else:
        flag = _tag("no data", "stale")
    return f"oldest {_e(_ago(_oldest(ages), now))}{flag}"


def _todo_list(items: list[TodoItem], today: date, base: str, with_league: bool) -> str:
    if not items:
        return '<p class="muted">Nothing to do: no planned move or sit.</p>'
    out: list[str] = []
    shown: date | None = None
    for item in items:
        if item.day != shown:
            label = f"Today, {_day(today)}" if item.day == today else _day(item.day)
            out.append(("</ol>" if shown is not None else "") + f'<h3>{_e(label)}</h3><ol class="todo">')
            shown = item.day
        league = f'<a href="{_e(base)}league/{_e(item.league_id)}">{_e(item.league)}</a>: ' if with_league else ""
        contested = _tag("contested: make it first", "contested") if item.contested else ""
        out.append(f"<li>{league}{_e(item.text)}{contested}</li>")
    return "".join(out) + "</ol>"


def _login(site: dict[str, Any]) -> str:
    if not site["used"]:
        return "not used"
    if site["logged_in"] is None:
        return "login not checked yet"
    if site["logged_in"]:
        return "logged in"
    return f"needs login ({site['login_reason']}): run /h2h-advisor:setup"


# -- home -----------------------------------------------------------------------------


def home(model: Envelope, now: datetime, nonce: str, base: str) -> str:
    data = model.data
    leagues: list[dict[str, Any]] = data["leagues"]
    every_age = [*model.ages, *(a for league in leagues for a in league["ages"])]
    stale = sum(1 for a in every_age if a.stale)
    sites = "".join(
        f"<span><b>{_e(SITE_NAMES[name])}:</b> {_e(_login(site))}</span>" for name, site in data["sites"].items()
    )
    body = [
        f'<h1>Every H2H league</h1><p class="sub">{_e(_day(data["today"]))}</p>',
        (
            f'<div class="strip"><span><b>Projections:</b> {_e(SITE_NAMES[data["projections"]])}</span>{sites}'
            f"<span><b>Oldest data shown:</b> {_e(_ago(_oldest(every_age), now))}"
            f"{_tag(f'{stale} stale', 'stale') if stale else ''}</span></div>"
        ),
        _notices(model.notices),
    ]
    if not leagues:
        body.append(f"<h2>No data yet</h2><p>{_e(EMPTY)}</p>")
        return _page(TITLE, "".join(body), nonce, base)
    todo = _todo_list(data["todo"], data["today"], base, with_league=True)
    body.append(f'<h2>To do</h2><div class="box">{todo}</div>')
    rows = []
    for league in leagues:
        brief = league["brief"] or {}
        week = (brief.get("analysis") or {}).get("analysis")
        measured, as_is, with_moves = _headline(brief)
        nxt = league["todo"][0] if league["todo"] else None
        count = len(league["notices"])
        notices = _tag(f"{count} notice{'' if count == 1 else 's'}", "stale") if count else ""
        rows.append(
            _row(
                f'<a href="{_e(base)}league/{_e(league["league_id"])}">{_e(league["name"])}</a>{notices}'
                f'<div class="muted">{_e(league["team"])}</div>',
                _e(_matchup(league)),
                _Num(f'{_e(measured)}<div class="big">{_e(as_is)}</div>'),
                _Num(f'with moves<div class="big">{_e(with_moves)}</div>'),
                _Num(f"{_e('-' if week is None else week.adds_left)}"),
                _e("nothing planned" if nxt is None else f"{_day(nxt.day)}: {nxt.text}"),
                _age_cell(league["ages"], now),
            )
        )
    head = ["League", "Matchup", _Num("As is"), _Num("With moves"), _Num("Adds left"), "Next move", "Data"]
    body.append("<h2>Leagues</h2>" + _table(head, rows))
    return _page(TITLE, "".join(body), nonce, base)


# -- one league -----------------------------------------------------------------------


def _scoreboard(data: dict[str, Any]) -> str:
    rows = [
        _row(
            _e(o.category.value),
            _Num(f"{_stat(o.category, o.my_now)}"),
            _Num(f"{_stat(o.category, o.opp_now)}"),
            _Num(f"{_stat(o.category, o.my_proj)}"),
            _Num(f"{_stat(o.category, o.opp_proj)}"),
            _Num(f"{_pct(o.win_prob)}"),
            f'<span class="{STATUS_CLASS.get(o.status, "")}">{_e(STATUS_WORDS.get(o.status, o.status))}</span>',
        )
        for o in data["analysis"].categories
    ]
    head = [
        "Category",
        _Num("Me now"),
        _Num("Them now"),
        _Num("Me projected"),
        _Num("Them projected"),
        _Num("Win chance"),
        "Status",
    ]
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
    return _table(head, rows) + '<ul class="plain">' + "".join(f"<li>{line}</li>" for line in lines) + "</ul>"


def _plan(brief: dict[str, Any]) -> str:
    plan = brief["potential"]
    if plan is None:
        return '<p class="muted">No plan: the free agents are not in the cache.</p>'
    if plan.objective == "one_win":
        total = f"Win chance {_pct(plan.base_win_prob)} as is, {_pct(plan.matchup_win_prob)} with these moves"
    else:
        total = (
            f"Expected categories {plan.base_expected_cats:.1f} as is, {plan.expected_cats_won:.1f} with these moves"
        )
    total += f"; adds left {plan.adds_left}."
    if not plan.moves:
        return f"<p>{_e(total)}</p><p>None qualify: {_e(plan.reason)}</p>"
    rows = []
    for m in plan.moves:
        flags = [
            _tag("claim: place it now", "stale") if m.claim else "",
            _tag("if still free", "stale") if m.if_free else "",
            _tag("IL park, no drop", "fresh") if m.park else "",
            _tag("contested: make it first", "contested") if m.contested else "",
            _tag("drop costs season value", "bad") if m.ros_cost_flag else "",
        ]
        rows.append(
            _row(
                _e(_day(m.make_on or m.on)),
                _e(_day(m.on)),
                _e(m.add.name) + (f" ({_e(m.add.status)})" if m.add.status else "") + "".join(flags),
                _e(m.drop.name),
                _e(_days(m.usable_days)),
                _Num(f"{m.gain:+.2f}"),
                _Num(f"{m.adds_left_after}"),
            )
        )
    head = ["Make it on", "Counts from", "Add", "Drop", "Plays", _Num("Gain"), _Num("Adds left after")]
    return f"<p>{_e(total)}</p>" + _table(head, rows)


def _sits(brief: dict[str, Any]) -> str:
    sits = brief["sits"]
    if sits is None:
        return f'<p class="muted">None: {_e(brief["sit_reason"] or "no sit pays")}</p>'
    rows = []
    for s in sits.moves:
        instead = ", ".join(p.name for p in sits.starts.get(s.on, []))
        rows.append(
            _row(
                _e(_day(s.make_on or s.on)),
                _e(_day(s.on)),
                _e(s.player.name),
                _e(instead or "-"),
                _Num(f"{s.gain:+.2f}"),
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
        return '<p class="muted">None of the adds named here is on waivers.</p>'
    names = _names(brief)
    items = []
    for key, claim in claims.items():
        clears = claim["waiver_clear"] or "not this week"
        kind = "a FAB bid" if claim["faab"] else "a claim"
        items.append(f"<li>{_e(names.get(key, key))}: on waivers, clears {_e(clears)} ({kind})</li>")
    return f'<ul class="plain">{"".join(items)}</ul>'


def _upgrades(brief: dict[str, Any]) -> str:
    if not brief["upgrades"]:
        return '<p class="muted">None: no free agent beats anyone on the roster for the season.</p>'
    rows = [
        _row(
            _e(u.add.name) + (_tag("contested", "contested") if u.contested else ""),
            _e(u.drop.name),
            _Num(f"{u.ros_value_gain:+.2f}"),
            _e(_days(u.usable_days_this_week)),
        )
        for u in brief["upgrades"]
    ]
    return _table(["Add", "Drop", _Num("Season value gain"), "Plays this week"], rows)


def _opponent(brief: dict[str, Any]) -> str:
    activity = brief.get("opponent_activity")
    if activity is None:
        return '<p class="muted">Their moves are unknown, so their adds are not counted (see the notices).</p>'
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
    return '<ul class="plain">' + "".join(f"<li>{_e(line)}</li>" for line in lines) + "</ul>"


def _trades(trades: dict[str, Any] | None) -> str:
    if trades is None:
        return f"<p>{_e(NOT_SCANNED)}</p>"
    if not trades["proposals"]:
        return f'<p class="muted">{_e(trades["reason"])}</p>'
    rows = [
        _row(
            _e(p.team_name),
            _e(p.give.player.name),
            _e(p.get.player.name),
            _Num(f"{p.my_gain:+.2f}"),
            _Num(f"{p.their_gain:+.2f}"),
            _e("works for both" if p.fit == "works_for_both" else "works for me")
            + "".join(_tag(f, "stale") for f in p.flags),
        )
        for p in trades["proposals"]
    ]
    return _table(["Team", "You give", "You get", _Num("Your gain"), _Num("Their gain"), "Fit"], rows) + (
        '<p class="muted">Only ideas: you propose any trade on Yahoo by hand.</p>'
    )


def _notes(league: dict[str, Any], today: date) -> str:
    lines = []
    for b in league["week_builds"]:
        cats = "; ".join(f"{label} {', '.join(c)}" for label, c in (("punt", b.punt), ("strong", b.strong)) if c)
        lines.append(f"#{b.id} week build: {cats}, until {b.until.isoformat()}{f' ({b.reason})' if b.reason else ''}")
    for n in league["notes"]:
        action = "keep" if n.kind == "keep" else "drop first"
        ends = "ends today" if n.until == today else f"until {n.until.isoformat()}"
        lines.append(f"#{n.id} {action} {n.player}, {ends}{f' ({n.reason})' if n.reason else ''}")
    if not lines:
        return '<p class="muted">No active note or week build.</p>'
    return '<ul class="plain">' + "".join(f"<li>{_e(line)}</li>" for line in lines) + "</ul>"


def _ages(ages: list[SourceAge], now: datetime) -> str:
    rows = [
        _row(
            _e(a.source),
            _e("-" if a.fetched_at is None else f"{a.fetched_at:%Y-%m-%d %H:%M} UTC"),
            _e(_ago(a.fetched_at, now)),
            _tag("stale", "stale") if a.stale else _tag("fresh", "fresh"),
        )
        for a in sorted(ages, key=lambda a: a.source)
    ]
    return _table(["Source", "Fetched at", "Age", "State"], rows)


def league(model: Envelope, league: dict[str, Any], now: datetime, nonce: str, base: str) -> str:
    today = model.data["today"]
    brief = league["brief"] or {}
    measured, as_is, with_moves = _headline(brief)
    body = [
        f'<p><a href="{_e(base)}">&larr; Every league</a></p>',
        f"<h1>{_e(league['name'])}</h1>",
        (
            f'<p class="sub">{_e(league["team"])} &middot; {_e(_matchup(league))} &middot; '
            f"{_e(measured)} {_e(as_is)} as is, {_e(with_moves)} with the planned moves</p>"
        ),
        _notices(league["notices"]),
        f'<h2>To do in this league</h2><div class="box">{_todo_list(league["todo"], today, base, with_league=False)}</div>',
    ]
    if brief.get("analysis") is None:
        body.append(f"<h2>This week</h2><p>{_e(NO_WEEK)}</p>")
    else:
        body += [
            "<h2>Scoreboard</h2>",
            _scoreboard(brief["analysis"]),
            "<h2>Add plan</h2>",
            _plan(brief),
            "<h2>Sits</h2>",
            _sits(brief),
            "<h2>Claims on waivers</h2>",
            _claims(brief),
            "<h2>Long-term upgrades</h2>",
            _upgrades(brief),
            "<h2>Opponent</h2>",
            _opponent(brief),
        ]
    body += [
        "<h2>Trade ideas</h2>",
        _trades(league["trades"]),
        "<h2>Notes and week builds</h2>",
        _notes(league, today),
    ]
    facts = brief.get("facts") or []
    if facts:
        body.append('<h2>Facts</h2><ul class="plain">' + "".join(f"<li>{_e(f)}</li>" for f in facts) + "</ul>")
    body += ["<h2>Data</h2>", _ages(league["ages"], now)]
    return _page(f"{league['name']} - {TITLE}", "".join(body), nonce, base)
