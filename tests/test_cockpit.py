"""The cockpit: its pages rendered from a model, and its server on 127.0.0.1.

The model is built by hand here (the service tests build it from the cache): every
section's states, and hostile text where a page of another site could put it. The server
runs for real on 127.0.0.1 in a thread; nothing touches a live site.
"""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import pickle
import re
import runpy
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from h2h_advisor import paths
from h2h_advisor.analysis.build import Build
from h2h_advisor.analysis.opponent import OpponentAdd
from h2h_advisor.analysis.outlook import CatOutlook, WeekAnalysis
from h2h_advisor.analysis.sits import Sit, SitPlan
from h2h_advisor.analysis.streamers import AddPlan, LongTermUpgrade, PlannedMove, StreamerOption
from h2h_advisor.analysis.trades import Candidate, Proposal
from h2h_advisor.cockpit import launch, model, render, server, theme
from h2h_advisor.config import Config, Presentation
from h2h_advisor.models import NINE_CAT, Category, LeagueSettings, Matchup, Player, StatLine
from h2h_advisor.notes import Note, WeekBuild
from h2h_advisor.service import CACHE_ONLY_NOTICE, Envelope, OpponentActivity, SourceAge, TodoItem

NOW = datetime(2026, 11, 25, 17, 0, tzinfo=UTC)
WED, THU, FRI, SAT = (date(2026, 11, d) for d in (25, 26, 27, 28))
A, B = "52201", "55501"
EVIL = '<script>alert("x")</script>'
EVIL_ESCAPED = "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;"
TOKEN = "t0ken-for-tests"
BASE = f"/s/{TOKEN}/"  # every page and link of this start lives under it


def player(name: str, team: str = "LAL", status: str | None = None) -> Player:
    return Player(f"{name}|{team}", name, team, ("PG",), status)


HOT, WING, WAIVER, STAR = player("Hot Pickup", "GSW"), player("Bench Wing"), player("Waiver Guy", "CHI"), player("Star")


def settings(lid: str, name: str, scoring: str = "categories") -> LeagueSettings:
    return LeagueSettings(lid, name, NINE_CAT, {"G": 1, "BN": 2}, 4, date(2026, 11, 23), date(2026, 11, 29), 6,
                          "today", scoring_type=scoring)  # fmt: skip


def matchup(lid: str, opponent: str = "Rivals") -> Matchup:
    return Matchup(lid, 6, "4", opponent, StatLine(), StatLine(), 1)


def analysis(objective: str = "categories") -> dict:
    cats = [
        CatOutlook(Category.FG_PCT, 0.471, 0.462, 0.468, 0.459, 0.62, "swing"),
        CatOutlook(Category.PTS, 300, 320, 540, 562, 0.31, "likely_loss"),
        CatOutlook(Category.REB, 120, 100, 230, 200, 0.97, "locked_win"),
    ]
    week = WeekAnalysis(cats, 4.7, StatLine(), StatLine(), 2, [WED, THU, FRI], 0.23, objective)
    data = {
        "analysis": week,
        "objective": objective,
        "expected_cats_won": 4.7,
        "matchup_win_prob": 0.23,
        "build": Build(strong=frozenset({Category.PTS}), punt=frozenset({Category.FT_PCT}), source="week"),
        "at_risk_strong": [Category.PTS],
    }
    if objective == "one_win":
        data["targets"] = [Category.REB, Category.FG_PCT]
    return data


def move(on: date, add: Player, drop: Player, **kw) -> PlannedMove:
    return PlannedMove(on, add, drop, [on, SAT], {on: "Util"}, [on], 0.42, 1, **kw)


def full_brief(objective: str = "categories") -> dict:
    plan = AddPlan(
        0.23, 4.7, 0.41, 5.5, 2, 1,
        [move(FRI, HOT, WING, make_on=THU, contested=True, ros_cost_flag=True),
         move(SAT, WAIVER, WING, claim=True), move(SAT, player("Free Later"), WING, if_free=True),
         move(WED, player("Parked Add"), player("Hurt Guy", status="O"), park=True)],
        objective="one_win" if objective == "one_win" else "categories",
    )  # fmt: skip
    follow = StreamerOption(HOT, WING, [SAT], [SAT], {}, 1, [], 0.1, {}, 0, "categories", 0.1)
    option = StreamerOption(
        player("Streamer"), WING, [THU], [THU], {}, 1, [], 0.2, {}, 1, "categories", 0.2, follow_up=follow
    )
    return {
        "name": "Hoops League",
        "analysis": analysis(objective),
        "facts": ["Usable games left: me 20, opponent 18 (+2)"],
        "potential": plan,
        "sits": SitPlan([Sit(SAT, STAR, "G", 0.05, {}, make_on=FRI)], {SAT: [WING]}, "categories", 4.7, 4.8, 0.2, 0.3),
        "sit_reason": None,
        "streamers": [option],
        "streamer_reason": None,
        "upgrades": [LongTermUpgrade(player("Long Haul"), WING, 0.61, {}, [THU, SAT], contested=True)],
        "claims": {WAIVER.key: {"waiver_clear": "2026-11-27", "faab": True}, "Gone|NYK": {"waiver_clear": None,
                   "faab": False}},
        "opponent_activity": OpponentActivity(40, 3.1, 2, 2, False, 1, [OpponentAdd(player("Their Add"), player("Their Drop"),
                                                                                    [THU, FRI])], 0.29),
    }  # fmt: skip


def proposal(team_name: str = "Third Team") -> Proposal:
    give = Candidate(player("My Guard"), "9", "My Team", 40, 1.1, {})
    get = Candidate(player("Their Big"), "5", team_name, 42, 1.0, {})
    return Proposal("5", team_name, give, get, 0.31, 0.12, "works_for_both", {}, {}, frozenset(), flags=("injured",))


def todo(lid: str, name: str, day: date, text: str, contested: bool = False) -> TodoItem:
    return TodoItem(day, day, lid, name, "add", text, contested)


def league_view(lid: str = A, name: str = "Hoops League", **over) -> dict:
    view = {
        "league_id": lid,
        "name": name,
        "team": "My Team",
        "settings": settings(lid, name),
        "matchup": matchup(lid),
        "brief": full_brief(),
        "trades": {"proposals": [proposal()], "reason": None},
        "notes": [
            Note(3, "keep", "Bench Wing", lid, "starter out", WED, WED),
            Note(4, "drop_first", "Spare Guard", "all", "", WED, date(2026, 12, 6)),
        ],
        "week_builds": [WeekBuild(2, lid, ("TO",), ("AST",), "their bigs", WED, date(2026, 11, 29))],
        "todo": [todo(lid, name, WED, "Add Hot Pickup, dropping Bench Wing", contested=True)],
        "ages": [
            SourceAge(f"yahoo:matchup:{lid}", NOW - timedelta(minutes=12), False),
            SourceAge(f"yahoo:roster:{lid}:9", NOW - timedelta(hours=3), True),
            SourceAge("espn:schedule", None, True),
            SourceAge("espn:minutes", NOW - timedelta(seconds=10), False),
        ],
        "notices": [CACHE_ONLY_NOTICE],
    }
    return {**view, **over}


SITES = {
    "yahoo": {"used": True, "logged_in": True, "login_reason": None},
    "bbm": {"used": False, "reason": 'projections = "yahoo": Basketball Monster is never read'},
}


def cockpit(
    leagues: list[dict], notices: list[str] | None = None, sites: dict | None = None, projections: str = "yahoo"
) -> Envelope:
    items = sorted((t for lg in leagues for t in lg["todo"]), key=lambda t: t.day)
    data = {"today": WED, "projections": projections, "sites": sites or SITES, "leagues": leagues, "todo": items}
    data["ttl_s"] = Config().ttl_s
    return Envelope(data, [SourceAge("yahoo:leagues", NOW - timedelta(days=2), False)], notices or [])


def one_win_league() -> dict:
    return league_view(
        B, "Big Men League",
        settings=settings(B, "Big Men League", "one_win"),
        brief=full_brief("one_win"),
        todo=[todo(B, "Big Men League", SAT, "Place a FAB bid for Waiver Guy")],
        notices=[],
        ages=[SourceAge(f"yahoo:matchup:{B}", NOW - timedelta(minutes=20), False)],
    )  # fmt: skip


# -- the pages ------------------------------------------------------------------------


def test_home_lists_every_league_with_its_numbers_to_do_list_and_data_age():
    page = render.home(cockpit([league_view(), one_win_league()], ["the league list is old"]), NOW, "n0nce", BASE)

    assert '<style nonce="n0nce">' in page and "<script" not in page
    assert '<p class="date">Wednesday 25 November</p><h1>2 moves to make across 2 leagues</h1>' in page
    assert "<dt>Projections</dt><dd>Yahoo</dd>" in page and "<dt>Yahoo</dt><dd>logged in</dd>" in page
    assert "<dt>Basketball Monster</dt><dd>not used</dd>" in page
    assert '<dt>Live data</dt><dd>live 3 h ago<span class="tag warn" title=' in page
    assert ">1 due for refresh</span>" in page and ">1 not loaded</span>" in page
    assert "the league list is old" in page
    # to do: today first, each naming its league with a link to it
    todo_ = page[page.index("<h2>To do</h2>") :]
    assert todo_.index('<div class="small">Today</div><div class="fig num">Wed 25 Nov</div>') < todo_.index(
        "Sat 28 Nov"
    )
    assert f'<a href="{BASE}league/52201">Hoops League</a> Add Hot Pickup, dropping Bench Wing' in page
    assert "contested: make it first" in page
    assert f'<a href="{BASE}league/55501">Big Men League</a> Place a FAB bid for Waiver Guy' in page
    # one row per league: matchup, as is and with the plan's moves, adds left, next move, data
    assert "Week 6 (Mon 23 Nov - Sun 29 Nov), every category counts, vs Rivals" in page
    assert "Expected categories" in page and ">4.7<" in page and ">5.5<" in page
    assert "one win: a majority of categories" in page and ">23%<" in page and ">41%<" in page
    assert '<div class="small muted">Wed 25 Nov</div><div>Add Hot Pickup, dropping Bench Wing</div>' in page
    assert 'Data: live 3 h ago<span class="tag warn" title=' in page
    assert 'Data: live 20 min ago<span class="tag ok">fresh</span>' in page
    assert ">1 notice<" in page
    assert render.READ_ONLY.replace("'", "&#x27;") in page and "yours to make by hand on Yahoo" in page


def test_every_link_on_a_page_stays_inside_the_starts_prefix():
    model_ = cockpit([league_view(), one_win_league()])
    for page in (render.home(model_, NOW, "n", BASE), render.league(model_, league_view(), NOW, "n", BASE)):
        links = re.findall(r'href="([^"]*)"', page)
        assert links and all(link.startswith(BASE) for link in links), links
        assert f'href="{BASE}"' in page  # home, from the header
    assert f'href="{BASE}league/{A}"' in render.home(model_, NOW, "n", BASE)
    assert render.message("Not found", "x", "n", BASE).count(f'href="{BASE}"') == 1
    assert "href=" not in render.message("Not allowed", "x", "n")  # a refusal links nowhere


def test_home_counts_a_leagues_notices_in_its_badge():
    two = league_view(notices=[CACHE_ONLY_NOTICE, "the free agents are missing"])
    page = render.home(cockpit([two, one_win_league()]), NOW, "n0nce", BASE)
    assert ">2 notices<" in page and ">1 notice<" not in page and ">0 notices<" not in page


def test_a_league_page_holds_every_advisor_of_that_league():
    page = render.league(cockpit([league_view()]), league_view(), NOW, "n0nce", BASE)

    for text in (
        # scoreboard and build
        "0.471", "0.462", ">540<", ">562<", ">62%<", "likely loss", "locked win",
        "Build (this week&#x27;s):</b> punt FT_PCT; strong PTS", "Strong but not safe this week:</b> PTS",
        # the dated plan
        "Expected categories 4.7 as is, 5.5 with these moves; adds left 2.",
        "Thu 26 Nov", "claim: place it now", "if still free", "IL park, no drop", "drop costs season value",
        "Hurt Guy", "+0.42", "Fri, Sat",
        # sits, claims, upgrades, opponent
        "Star", "Bench Wing", "+0.05",
        "Waiver Guy: on waivers, clears 2026-11-27 (a FAB bid)", "Gone|NYK: on waivers, clears not this week (a claim)",
        "Long Haul", "+0.61",
        "40 moves this season, 3.1 adds a week", "Adds this week: at least 2 used, 2 left; the model expects 1",
        "Win chance against their roster as it stands: 29%",
        "Likely to add Their Add for Their Drop (plays Thu, Fri): modelled, not made",
        # trades, notes, facts, data, to do, notices
        "Third Team", "My Guard", "Their Big", "+0.31", "+0.12", "works for both", "injured",
        "you propose any trade on Yahoo by hand",
        "#2 week build: punt TO; strong AST, until 2026-11-29 (their bigs)",
        "#3 keep Bench Wing, ends today (starter out)", "#4 drop first Spare Guard, until 2026-12-06",
        "Usable games left: me 20, opponent 18 (+2)",
        "yahoo:roster:52201:9", "2026-11-25 14:00 UTC", "never fetched", "just now",
        "To do in this league", "Add Hot Pickup, dropping Bench Wing",
        "h2h-advisor refresh",
    ):  # fmt: skip
        assert text in page, text
    assert "Hoops League</a>:" not in page  # its own to-do list does not repeat the league


def test_a_one_win_league_page_gives_the_win_chance_and_the_categories_to_win():
    league = one_win_league()
    page = render.league(cockpit([league]), league, NOW, "n", BASE)
    assert "Win chance 23% as is, 41% with these moves" in page
    assert "Categories to win (a majority):</b> FG_PCT, REB" in page
    assert (
        '<dt>Win chance</dt><dd><span class="num muted">23%</span> <span class="small muted">as is, then</span> '
        '<span class="num fig lose">41%</span> <span class="small muted">with moves</span></dd>' in page
    )


def test_hostile_text_from_a_page_is_escaped_everywhere():
    evil = player(EVIL)
    brief = full_brief()
    brief["potential"] = replace(brief["potential"], moves=[move(FRI, evil, WING)])
    brief["facts"] = [f"Your notes: keep {EVIL}"]
    league = league_view(
        name=EVIL,
        team=EVIL,
        matchup=matchup(A, opponent=EVIL),
        brief=brief,
        trades={"proposals": [proposal(EVIL)], "reason": None},
        notices=[f"could not read {EVIL}"],
        todo=[todo(A, EVIL, WED, f"Add {EVIL}")],
    )
    model_ = cockpit([league], [EVIL])
    for page in (render.home(model_, NOW, "n", BASE), render.league(model_, league, NOW, "n", BASE)):
        assert EVIL not in page
        assert EVIL_ESCAPED in page
    assert render.message(EVIL, EVIL, "n").count(EVIL_ESCAPED) == 3  # title, heading, text


def test_an_empty_cache_says_so_and_names_the_refresh_command():
    sites = {
        "yahoo": {"used": True, "logged_in": None, "login_reason": None},
        **{k: v for k, v in SITES.items() if k != "yahoo"},
    }
    page = render.home(cockpit([], [CACHE_ONLY_NOTICE, "no cached data for yahoo:leagues"], sites), NOW, "n", BASE)
    assert "Nothing was cached when the cockpit was generated. Run /h2h-advisor:refresh" in page
    assert "no cached data for yahoo:leagues" in page
    assert "login not checked yet" in page
    assert "To do" not in page


def test_a_league_with_nothing_cached_shows_its_notices_and_no_trades_scanned():
    league = league_view(brief=None, trades=None, settings=None, matchup=None, todo=[],
                         ages=[SourceAge("yahoo:settings:52201", None, True)],
                         notices=["no cached data for yahoo:settings:52201"])  # fmt: skip
    sites = {**SITES, "yahoo": {"used": True, "logged_in": False, "login_reason": "redirected to login"}}
    model_ = cockpit([league], sites=sites)
    home, page = render.home(model_, NOW, "n", BASE), render.league(model_, league, NOW, "n", BASE)
    assert "matchup not in the cache" in home and "nothing planned" in home and "never fetched" in home
    assert "needs login (redirected to login): run /h2h-advisor:setup" in home
    assert "Nothing to do: no planned move or sit." in home
    assert render.NO_WEEK in page and "Not scanned yet: run /h2h-advisor:refresh" in page
    assert "no cached data for yahoo:settings:52201" in page
    assert "No active note or week build." in render.league(
        model_, {**league, "notes": [], "week_builds": []}, NOW, "n", BASE
    )


def test_a_league_whose_build_failed_before_any_read_is_never_shown_fresh():
    failed = league_view(brief=None, trades=None, settings=None, matchup=None, todo=[], ages=[],
                         notices=["Hoops League: odd cache"])  # fmt: skip
    home = render.home(cockpit([failed]), NOW, "n", BASE)
    assert 'oldest never fetched<span class="tag warn">no data</span>' in home
    assert home.count('class="tag ok"') == 1  # only the league list's own age, 2 d ago
    assert 'Hoops League<span class="num muted">oldest never fetched<span class="tag warn">no data' in home


def test_a_league_page_explains_every_empty_section():
    brief = full_brief()
    brief.update(
        potential=AddPlan(0.4, 4.6, 0.4, 4.6, 0, 4, [], reason="no adds left", objective="categories"),
        sits=None,
        sit_reason="every start is worth his games",
        claims={},
        upgrades=[],
        opponent_activity=None,
        facts=[],
    )
    league = league_view(brief=brief, settings=None, trades={"proposals": [], "reason": "none qualify: no swap"})
    page = render.league(cockpit([league]), league, NOW, "n", BASE)
    for text in (
        "Expected categories 4.6 as is, 4.6 with these moves; adds left 0.",
        "None qualify: no adds left",
        "None: every start is worth his games",
        "None of the adds named here is on waivers.",
        "None: no free agent beats anyone on the roster for the season.",
        "Their moves are unknown, so their adds are not counted",
        "none qualify: no swap",
        "Week 6, vs Rivals",
    ):
        assert text in page, text
    assert "<h2>Facts</h2>" not in page
    brief.update(potential=None, sits=None, sit_reason=None, opponent_activity=replace(
        full_brief()["opponent_activity"], adds_used=None, adds=[]))  # fmt: skip
    page = render.league(cockpit([league]), league, NOW, "n", BASE)
    assert "No plan: the free agents are not in the cache." in page and "None: no sit pays" in page
    assert "Adds this week: unknown used" in page
    assert ">-<" in render.home(cockpit([league]), NOW, "n", BASE)  # no plan: nothing "with moves"
    complete = replace(full_brief()["opponent_activity"], adds_complete=True)
    brief.update(opponent_activity=complete)
    assert "Adds this week: 2 used" in render.league(cockpit([league]), league, NOW, "n", BASE)


def test_the_home_headline_counts_the_moves_and_the_leagues_they_are_in():
    one = league_view(todo=[todo(A, "Hoops League", WED, "Add Hot Pickup")])
    two = league_view(todo=[todo(A, "Hoops League", WED, "a"), todo(A, "Hoops League", THU, "b")])
    none_ = league_view(todo=[])
    for leagues, headline in (
        ([one], "1 move to make in 1 league"),
        ([two], "2 moves to make in 1 league"),
        ([two, one_win_league()], "3 moves to make across 2 leagues"),
        ([none_], "Nothing to do in your league"),
        ([none_, {**one_win_league(), "todo": []}], "Nothing to do in any league"),
    ):
        assert f"<h1>{headline}</h1>" in render.home(cockpit(leagues), NOW, "n", BASE), headline


def test_a_one_win_meter_runs_from_the_win_chance_as_is_to_the_one_with_the_moves():
    page = render.home(cockpit([one_win_league()]), NOW, "n", BASE)
    assert '<div class="meter lose" role="img"' in page  # 41% with the moves: under half
    for marks in ('<i class="mid at-50">', '<i class="span at-23 w-18">', '<i class="dot asis at-23">',
                  '<i class="dot moves at-41">'):  # fmt: skip
        assert marks in page, marks
    assert "<span>0%</span><span>50%</span><span>100%</span>" in page
    for rule in (".at-23{left:23%}", ".at-41{left:41%}", ".at-50{left:50%}", ".w-18{width:18%}"):
        assert rule in page, rule
    assert ".at-24{" not in page  # only the positions the page uses


def test_a_categories_meter_runs_out_of_the_leagues_number_of_categories():
    brief = full_brief()
    brief["analysis"] = {**brief["analysis"], "expected_cats_won": 1.2}
    brief["potential"] = replace(brief["potential"], expected_cats_won=1.8)
    page = render.home(cockpit([league_view(brief=brief)]), NOW, "n", BASE)
    assert '<div class="meter win" role="img"' in page  # 1.8 of 3: over half
    assert '<i class="span at-40 w-20">' in page and '<i class="dot moves at-60">' in page
    assert "<span>0</span><span>1.5</span><span>3</span>" in page
    no_plan = {**brief, "potential": None}
    page = render.home(cockpit([league_view(brief=no_plan)]), NOW, "n", BASE)
    assert '<i class="dot asis at-40">' in page and "dot moves" not in page and 'class="span' not in page
    assert '<div class="meter lose"' in page  # 1.2 of 3 as is, no plan
    page = render.home(cockpit([league_view(brief=None)]), NOW, "n", BASE)
    assert "Outlook: no week analysis in the cache" in page and 'class="meter' not in page


def test_a_meter_stays_on_its_track_and_reads_exactly_half_as_winning():
    off_the_end = full_brief()  # 4.7 and 5.5 expected categories out of the 3 the fixture has
    page = render.home(cockpit([league_view(brief=off_the_end)]), NOW, "n", BASE)
    assert '<i class="dot asis at-100">' in page and '<i class="dot moves at-100">' in page
    assert "at-157" not in page and "at-183" not in page

    def meter(brief: dict) -> str:
        return re.search(r'<div class="meter (\w+)"', render.home(cockpit([league_view(brief=brief)]), NOW, "n", BASE))[
            1
        ]

    one_win = full_brief("one_win")
    assert meter({**one_win, "potential": replace(one_win["potential"], matchup_win_prob=0.5)}) == "win"
    assert meter({**one_win, "potential": None}) == "lose"  # 23% as is, no plan
    cats = full_brief()
    assert meter({**cats, "potential": replace(cats["potential"], expected_cats_won=1.5)}) == "win"  # half of 3


def test_each_category_bar_runs_from_50_percent_toward_its_win_chance():
    brief = full_brief()
    analysis_ = brief["analysis"]["analysis"]
    cats = [replace(analysis_.categories[0], win_prob=0.70), replace(analysis_.categories[1], win_prob=0.30)]
    brief["analysis"] = {**brief["analysis"], "analysis": replace(analysis_, categories=cats)}
    league = league_view(brief=brief)
    page = render.league(cockpit([league]), league, NOW, "n", BASE)
    assert '<div class="barcell win"><div class="bar"><i class="mid at-50"></i><i class="fill at-50 w-20">' in page
    assert '<div class="barcell lose"><div class="bar"><i class="mid at-50"></i><i class="fill at-30 w-20">' in page
    assert ".at-30{left:30%}" in page and ".w-20{width:20%}" in page


@pytest.mark.parametrize(("p", "lean"), [(0.5, "win"), (0.497, "lose"), (0.503, "win")])
def test_a_bar_reads_half_as_the_meter_does_on_the_unrounded_chance(p, lean):
    brief = full_brief()
    analysis_ = brief["analysis"]["analysis"]
    week = replace(analysis_, categories=[replace(analysis_.categories[0], win_prob=p)])
    brief["analysis"] = {**brief["analysis"], "analysis": week}
    league = league_view(brief=brief)
    page = render.league(cockpit([league]), league, NOW, "n", BASE)
    assert f'<div class="barcell {lean}">' in page and '<i class="fill at-50 w-0">' in page


def test_every_page_has_a_league_switcher_with_its_own_page_marked():
    model_ = cockpit([league_view(), one_win_league()])
    home, page = render.home(model_, NOW, "n", BASE), render.league(model_, one_win_league(), NOW, "n", BASE)
    assert f'<a class="tab on" aria-current="page" href="{BASE}">All leagues</a>' in home
    assert f'<a class="tab" href="{BASE}league/{A}">Hoops League</a>' in home
    assert f'<a class="tab" href="{BASE}">All leagues</a>' in page
    assert f'<a class="tab on" aria-current="page" href="{BASE}league/{B}">Big Men League</a>' in page
    assert f'<a class="tab" href="{BASE}league/{A}">Hoops League</a>' in page
    assert "<nav" not in render.message("Not allowed", "x", "n")  # a refusal names no league


def test_a_data_row_wraps_its_age_under_a_long_league_name_and_stays_on_the_page():
    page = render.home(cockpit([league_view()]), NOW, "n", BASE)
    assert ".ages{display:flex;flex-wrap:wrap;" in page and "var(--rule);overflow-wrap:anywhere}\n.ages>" in page
    assert ".ages>.num{margin-left:auto}" in page  # a wrapped age stays right-aligned
    assert ".lg{font-size:19px;font-weight:700;overflow-wrap:anywhere}" in page  # a league row too
    assert '<div class="ages">Hoops League<span class="num muted">' in page


def test_no_page_uses_a_style_attribute_which_the_policy_would_block():
    model_ = cockpit([league_view(), one_win_league()])
    for page in (
        render.home(model_, NOW, "n", BASE),
        render.league(model_, league_view(), NOW, "n", BASE),
        render.home(cockpit([]), NOW, "n", BASE),
        render.message("Not found", "x", "n", BASE),
    ):
        assert " style=" not in page and page.count("<style") == 1


# -- the owner's theme ----------------------------------------------------------------

TOKENS = {
    "--dark": "#0A2A1C", "--panel": "#123B29", "--accent": "#FFC200", "--accent-2": "#00653A",
    "--light": "#F7F3E6", "--light-2": "#EDE5CC", "--card": "#FCFAF2", "--ink": "#0D2418",
    "--muted": "#3F5246", "--muted-d": "#B3CABB", "--track-d": "#1C4A35", "--rule-d": "#24503D",
}  # fmt: skip


def write_theme(name: str, **over) -> None:
    raw = {"theme": name, "tokens": TOKENS, "fonts": {"head": "Oswald", "body": "Barlow"}, **over}
    path = paths.theme_file(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(raw))


def themed(look: theme.Look) -> str:
    model_ = cockpit([league_view()])
    model_.data["look"] = look
    return render.home(model_, NOW, "n", BASE)


def test_a_cached_theme_colours_the_cockpit_by_day_and_by_night_and_asks_for_its_fonts():
    write_theme("Forest and Gold")
    look = theme.load(Presentation("deck", "Forest and Gold"))
    assert look.note is None and look.theme is not None
    assert look.theme.light["link"] == "#00653A" and look.theme.dark["link"] == "#FFC200"
    assert look.theme.light["band"] == "#0A2A1C" and look.theme.dark["bg"] == "#0A2A1C"
    page = themed(look)
    day, night = page.split("@media(prefers-color-scheme:dark)", 1)
    assert "--bg:#FCFAF2" in day and "--link:#00653A" in day and "--band:#0A2A1C" in day
    assert "--bg:#0A2A1C" in night and "--link:#FFC200" in night and "--panel:#123B29" in night
    assert "--rule:#EDE5CC" in day and "--band:#123B29" in night and "--rule:#24503D" in night
    assert "--win:#1f4fd1" in day and "--lose:#c2410c" in day  # never the theme's
    assert '--head-font:"Oswald",-apple-system' in page and '--body-font:"Barlow",-apple-system' in page
    assert "http" not in page.split("</style>")[0]  # no font or anything else is fetched
    assert theme.load(Presentation("deck", "Forest and Gold")).note is None  # it reads, never writes


def test_every_page_but_a_refusal_takes_the_theme():
    write_theme("Forest and Gold")
    model_ = cockpit([league_view()])
    model_.data["look"] = theme.load(Presentation("deck", "Forest and Gold"))
    empty = cockpit([])
    empty.data["look"] = model_.data["look"]
    for page in (render.league(model_, league_view(), NOW, "n", BASE), render.home(empty, NOW, "n", BASE)):
        assert "--link:#00653A" in page and "--bg:#0A2A1C" in page
    assert "--link:#1f4fd1" in render.message("Not found", "x", "n", BASE)  # no model, the default look


def test_a_dark_accent_too_dim_to_read_on_the_dark_ground_gives_dark_links_the_light_ink():
    write_theme("Red and Black", tokens={**TOKENS, "--accent": "#CE1141", "--dark": "#1A1A1A"})
    dark = theme.load(Presentation("deck", "Red and Black")).theme.dark
    assert theme.contrast("#CE1141", "#1A1A1A") < theme.READABLE
    assert dark["link"] == "#F7F3E6" and dark["tab-on"] == "#CE1141"  # the underline keeps the accent
    assert round(theme.contrast("#FFFFFF", "#000000"), 2) == 21.0 and theme.contrast("#777777", "#777777") == 1.0
    assert round(theme.contrast("#FFC200", "#0A2A1C"), 1) > theme.READABLE  # gold on green stays gold
    red = {**TOKENS, "--accent": "#E03A3E", "--dark": "#0B0B0B", "--panel": "#222222"}
    assert theme.contrast("#E03A3E", "#0B0B0B") >= theme.READABLE > theme.contrast("#E03A3E", "#222222")
    write_theme("Red and Black", tokens=red)  # readable on the page, not on a panel
    assert theme.load(Presentation("deck", "Red and Black")).theme.dark["link"] == "#F7F3E6"
    blue = {**TOKENS, "--accent": "#0077CC", "--dark": "#040404", "--panel": "#000000"}
    assert theme.contrast("#0077CC", "#000000") >= theme.READABLE > theme.contrast("#0077CC", "#040404")
    write_theme("Blue on Black", tokens=blue)  # readable on a panel, not on the page (#173)
    assert theme.load(Presentation("deck", "Blue on Black")).theme.dark["link"] == "#F7F3E6"


def test_no_theme_gives_the_default_look_and_says_how_to_get_one():
    look = theme.load(Presentation())
    assert look == theme.Look(note=theme.NO_THEME)
    page = themed(look)
    assert "--link:#1f4fd1" in page and f"--head-font:{render.SANS}" in page
    assert "No theme set: /h2h-advisor:setup can give the cockpit your deck theme&#x27;s colours." in page


@pytest.mark.parametrize(
    ("write", "note"),
    [
        (None, 'Your theme "Forest and Gold" has no cached colours yet: run /h2h-advisor:setup to preview it.'),
        ({"theme": "Old Theme"}, 'The cached colours are for another theme than "Forest and Gold"'),
        ({"tokens": {**TOKENS, "--accent-2": "red;}body{x:y"}}, "has a colour the cockpit cannot use"),
        ({"tokens": {**TOKENS, "--ink": "#12345"}}, "has a colour the cockpit cannot use"),
        ({"tokens": {k: v for k, v in TOKENS.items() if k != "--rule-d"}}, "has a colour the cockpit cannot use"),
        ({"tokens": ["#000000"]}, "has a colour the cockpit cannot use"),
        ("not json", 'Your theme "Forest and Gold" could not be read'),
        ("[1, 2]", "The cached colours are for another theme"),
    ],
)
def test_a_theme_the_cockpit_cannot_use_gives_the_default_look_and_says_why(write, note):
    if isinstance(write, str):
        path = paths.theme_file("Forest and Gold")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(write)
    elif write is not None:
        write_theme("Forest and Gold", **write)
    look = theme.load(Presentation("deck", "Forest and Gold"))
    assert look.theme is None and note in (look.note or "")
    page = themed(look)
    assert "--link:#1f4fd1" in page and "body{x" not in page and "#12345;" not in page
    assert "h2h-advisor:setup" in page.split("<footer>")[1]


def test_a_hostile_font_name_falls_back_to_the_system_font_and_keeps_the_colours():
    write_theme("Forest and Gold", fonts={"head": 'Oswald";}*{x:y', "body": ["Barlow"]})
    look = theme.load(Presentation("deck", "Forest and Gold"))
    assert look.theme is not None and look.theme.head_font is None and look.theme.body_font is None
    page = themed(look)
    assert "--link:#00653A" in page and "x:y" not in page and f"--head-font:{render.SANS}" in page
    assert "names a font the cockpit cannot use, so it uses the system font" in page.split("<footer>")[1]
    write_theme("Forest and Gold", fonts={"head": "Oswald", "body": "Barl;ow"})
    look = theme.load(Presentation("deck", "Forest and Gold"))
    assert look.theme.head_font == "Oswald" and look.theme.body_font is None and look.note is not None
    for fonts in ("Oswald", {}, {"head": "Oswald"}):  # not a table, or none named: nothing dropped
        write_theme("Forest and Gold", fonts=fonts)
        assert theme.load(Presentation("deck", "Forest and Gold")).note is None, fonts


def test_the_theme_note_escapes_the_theme_name_from_the_config():
    page = themed(theme.load(Presentation("deck", EVIL)))
    assert EVIL not in page and EVIL_ESCAPED in page


# -- the snapshot a refresh generates -------------------------------------------------


def snapshot_of(env: Envelope, at: datetime = NOW) -> model.Snapshot:
    """A ``Snapshot`` of ``env`` saved as a refresh would, in a file of its own inside the
    test's home (a pytest temp folder, so nothing is left behind)."""
    folder = paths.home() / "snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{len(list(folder.iterdir()))}.pickle"
    model.save(model.Generated(env, at), path)
    return model.Snapshot(path)


def no_build():
    raise AssertionError("the cockpit server never builds: only h2h-advisor refresh generates")


def test_generate_builds_and_saves_what_a_snapshot_then_serves(monkeypatch):
    monkeypatch.setattr(model, "build", lambda: cockpit([league_view()]))
    monkeypatch.setattr(model, "now", lambda: NOW)
    generated = model.generate()  # what h2h-advisor refresh ends with
    path = paths.cockpit_model()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert model.load(path) == (generated, "")
    monkeypatch.setattr(model, "build", no_build)
    snap = model.Snapshot()  # the server's default: the real path (this test's home)
    assert snap.get() == generated and generated.generated_at == NOW


def test_a_snapshot_is_read_once_and_again_only_when_its_file_changes(monkeypatch):
    snap = snapshot_of(cockpit([league_view()]))
    reads = []
    real_load = model.load
    monkeypatch.setattr(model, "load", lambda path: (reads.append(path), real_load(path))[1])
    first = snap.get()
    assert snap.get() is first and len(reads) == 1  # unchanged file: a stat, no read
    model.save(model.Generated(cockpit([one_win_league()]), NOW + timedelta(hours=1)), snap.path)
    stamp = snap.path.stat().st_mtime_ns + 1_000_000_000
    os.utime(snap.path, ns=(stamp, stamp))  # a later refresh, even within the same clock tick
    second = snap.get()
    assert len(reads) == 2 and second.model.data["leagues"][0]["name"] == "Big Men League"


def _nothing(path, monkeypatch):
    pass


def _not_a_pickle(path, monkeypatch):
    path.write_bytes(b"not a pickle")


def _other_version(path, monkeypatch):
    model.save(model.Generated(cockpit([]), NOW), path)
    monkeypatch.setattr(model, "version", lambda: "0.0.0-other")


def _not_generated(path, monkeypatch):
    path.write_bytes(pickle.dumps({"version": model.version(), "generated": "no"}))


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (_nothing, model.NOT_GENERATED),
        (_not_a_pickle, model.UNREADABLE),
        (_other_version, model.OTHER_VERSION),
        (_not_generated, model.UNREADABLE),
    ],
)
def test_a_missing_foreign_or_broken_snapshot_is_none_with_its_reason(tmp_path, monkeypatch, setup, reason):
    path = tmp_path / "cockpit-model.pickle"
    setup(path, monkeypatch)
    snap = model.Snapshot(path)
    assert snap.get() is None and snap.reason == reason


def test_a_save_that_fails_part_way_keeps_the_last_snapshot_and_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "cockpit-model.pickle"
    first = model.Generated(cockpit([league_view()]), NOW)
    model.save(first, path)

    def dies_part_way(obj, f, protocol):  # a full disk, or a value that won't pickle
        f.write(b"half a snapshot")
        raise pickle.PicklingError("cannot pickle")

    monkeypatch.setattr(model.pickle, "dump", dies_part_way)
    with pytest.raises(pickle.PicklingError):
        model.save(model.Generated(cockpit([one_win_league()]), NOW + timedelta(hours=1)), path)
    assert model.load(path) == (first, "")  # the refresh's notice is true: the last one stays
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cockpit-model.pickle"]


def test_an_interrupted_save_leaves_no_temp_file_either(tmp_path, monkeypatch):
    def interrupted(obj, f, protocol):
        raise KeyboardInterrupt

    monkeypatch.setattr(model.pickle, "dump", interrupted)
    with pytest.raises(KeyboardInterrupt):
        model.save(model.Generated(cockpit([]), NOW), tmp_path / "cockpit-model.pickle")
    assert list(tmp_path.iterdir()) == []


def test_the_pages_say_when_their_snapshot_was_generated():
    page = render.home(cockpit([league_view()]), NOW, "n", BASE, NOW - timedelta(minutes=3))
    assert "<dt>Generated</dt><dd>3 min ago</dd>" in page
    page = render.league(cockpit([league_view()]), league_view(), NOW, "n", BASE, NOW - timedelta(hours=2))
    assert "<dt>Generated</dt><dd>2 h ago</dd>" in page
    assert "<dt>Generated</dt>" not in render.home(cockpit([league_view()]), NOW, "n", BASE)


def test_the_model_of_an_empty_home_has_no_league_and_loads_nothing():
    env = model.build()  # what a refresh generates on a Mac with nothing cached
    assert env.data["leagues"] == [] and env.data["projections"] == "yahoo"
    assert "no cached data for yahoo:leagues" in env.notices
    assert env.data["look"] == theme.Look(note=theme.NO_THEME)  # no theme in the config
    assert env.data["ttl_s"] == Config().ttl_s


def test_a_ttl_s_override_in_the_config_file_reaches_the_cockpit_model():
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().write_text("[ttl_s]\nroster = 600\n", encoding="utf-8")
    assert model.build().data["ttl_s"] == {**Config().ttl_s, "roster": 600}
    assert model.now().tzinfo is UTC


# -- the server -----------------------------------------------------------------------


class Running:
    def __init__(self, httpd: server.CockpitServer) -> None:
        self.httpd = httpd
        self.port = httpd.port
        self.host = f"127.0.0.1:{httpd.port}"

    def request(self, method: str, path: str, *, host: str | None = None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or self.host)
        for k, v in (headers or {}).items():
            conn.putheader(k, v)
        conn.endheaders()
        response = conn.getresponse()
        body = response.read()
        conn.close()
        return response, body.decode()


def serve(httpd: server.CockpitServer) -> threading.Thread:
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return thread


@pytest.fixture
def running(monkeypatch):
    monkeypatch.setattr(model, "build", no_build)  # a request must never build
    snap = snapshot_of(cockpit([league_view(), one_win_league()]))
    loads = []
    real_load = model.load
    monkeypatch.setattr(model, "load", lambda path: (loads.append(1), real_load(path))[1])
    httpd = server.CockpitServer(TOKEN, snap, now=lambda: NOW)
    thread = serve(httpd)
    up = Running(httpd)
    up.loads = loads
    yield up
    httpd.shutdown()
    httpd.server_close()
    thread.join()


def test_the_starts_prefix_serves_home_and_a_league_whose_links_stay_inside_it(running):
    assert server.prefix(TOKEN) == BASE == running.httpd.prefix
    response, body = running.request("GET", BASE)
    assert response.status == 200 and "Hoops League" in body and "Big Men League" in body
    links = re.findall(r'href="([^"]*)"', body)
    assert f"{BASE}league/{B}" in links and all(link.startswith(BASE) for link in links)
    response, body = running.request("GET", f"{BASE}league/{B}?from=home")
    assert response.status == 200 and "Categories to win" in body
    links = re.findall(r'href="([^"]*)"', body)
    assert BASE in links and all(link.startswith(BASE) for link in links)
    assert running.loads == [1]  # the snapshot is read once; every page after it only renders


@pytest.mark.parametrize(
    "path",
    [
        "/",  # no prefix
        f"/league/{A}",
        "/elsewhere",
        "/s/",
        "/s/other-token/",  # another start's secret
        f"/s/other-token/league/{A}",
        f"/s/{TOKEN}",  # the secret without its closing slash
        f"/s/{TOKEN}league/{A}",
        f"/s/{TOKEN}x/",  # the secret with more after it
        f"/s/{TOKEN[:-1]}/",
        f"/s/{TOKEN.upper()}/",
        f"/x/{TOKEN}/",
        f"/S/{TOKEN}/",
        f"/league/{A}/s/{TOKEN}/",  # the secret, but not at the start
        f"/open?token={TOKEN}",  # the old way in is gone
        f"/?token={TOKEN}",
    ],
)
def test_a_missing_or_wrong_prefix_is_refused(running, path):
    response, body = running.request("GET", path)
    assert response.status == 403
    assert "h2h-advisor cockpit" in body and "Hoops League" not in body and TOKEN not in body
    assert running.loads == []


def test_the_prefix_is_compared_in_constant_time(running, monkeypatch):
    compared, real = [], server.hmac.compare_digest

    def spy(a, b):
        compared.append((a, b))
        return real(a, b)

    monkeypatch.setattr(server.hmac, "compare_digest", spy)
    assert running.request("GET", BASE)[0].status == 200
    assert running.request("GET", "/s/other-token-xyz/")[0].status == 403
    assert compared == [(BASE.encode(), BASE.encode()), (b"/s/other-token-xyz/", BASE.encode())]


def test_no_response_sets_a_cookie_and_the_old_cookie_opens_nothing(running):
    old = {"Cookie": f"h2h_cockpit={TOKEN}"}
    for path, status in (("/", 403), (f"/league/{A}", 403), (f"/open?token={TOKEN}", 403), (BASE, 200),
                         (f"{BASE}league/{A}", 200), (f"{BASE}league/999", 404), (f"{BASE}elsewhere", 404),
                         ("/ping?nonce=abc", 200), ("/ping", 403)):  # fmt: skip
        for method in ("GET", "HEAD"):
            response, _ = running.request(method, path, headers=old)
            assert response.status == status, (method, path)
            assert response.getheader("Set-Cookie") is None, (method, path)
    assert running.request("POST", BASE)[0].getheader("Set-Cookie") is None
    assert not hasattr(server, "COOKIE")


def test_pages_answer_with_a_strict_policy(running):
    response, body = running.request("GET", BASE)
    csp = response.getheader("Content-Security-Policy")
    assert "default-src 'none'" in csp and "style-src 'nonce-" in csp and "frame-ancestors 'none'" in csp
    assert response.getheader("Cache-Control") == "no-store"
    assert response.getheader("Referrer-Policy") == "no-referrer"  # no link a page starts carries the path
    response, body = running.request("GET", f"{BASE}league/999")
    assert response.status == 404 and f'href="{BASE}"' in body
    response, body = running.request("GET", f"{BASE}elsewhere")
    assert response.status == 404 and f'href="{BASE}"' in body  # a 404 inside the prefix links home
    assert running.request("GET", BASE, host=f"localhost:{running.port}")[0].status == 200
    response, body = running.request("HEAD", BASE)
    assert response.status == 200 and body == "" and int(response.getheader("Content-Length")) > 0
    # what a HEAD sends on the wire: the headers and no body (http.client never reads one)
    with socket.create_connection(("127.0.0.1", running.port), timeout=5) as raw:
        raw.sendall(f"HEAD {BASE} HTTP/1.0\r\nHost: {running.host}\r\n\r\n".encode())
        received = b""
        while chunk := raw.recv(65536):
            received += chunk
    head, _, rest = received.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.0 200") and rest == b""
    # the ping proves the token without the prefix; it needs a nonce and keeps no one's request up
    response, body = running.request("GET", "/ping?nonce=abc")
    assert response.status == 200 and body == server.proof(TOKEN, "abc") and TOKEN not in body
    assert running.request("GET", "/ping")[0].status == 403
    assert running.request("GET", "/ping?nonce=abc", host="evil.example")[0].status == 403


@pytest.mark.parametrize(
    ("host", "headers"),
    [
        ("evil.example", None),  # DNS rebinding: another Host
        ("127.0.0.1:1", None),  # another port
        (None, {"Sec-Fetch-Site": "cross-site"}),  # started by another site
        (None, {"Sec-Fetch-Site": "same-site"}),
    ],
)
def test_the_right_prefix_from_another_host_or_another_site_is_refused(running, host, headers):
    response, body = running.request("GET", BASE, host=host, headers=headers)
    assert response.status == 403
    assert "h2h-advisor cockpit" in body and "Hoops League" not in body and TOKEN not in body
    assert running.loads == []


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "PROPFIND", "FOO"])
def test_any_method_but_get_and_head_is_not_allowed(running, method):
    response, body = running.request(method, BASE)
    assert response.status == 405
    assert response.getheader("Allow") == "GET, HEAD"
    assert response.getheader("Cache-Control") == "no-store"
    assert response.getheader("Content-Security-Policy").startswith("default-src 'none';")
    assert "changes nothing" in body and TOKEN not in body
    assert running.loads == []


def test_a_handler_has_no_other_attribute_it_was_not_given():
    with pytest.raises(AttributeError, match="elsewhere"):
        server.Handler.__getattr__(object.__new__(server.Handler), "elsewhere")


def test_the_server_logs_no_request_line_so_the_token_never_reaches_its_log(running, capfd):
    running.request("GET", BASE)
    running.request("GET", f"{BASE}league/{A}")
    running.request("GET", f"{BASE}league/999")
    running.request("GET", f"/s/{TOKEN}x/")
    running.request("POST", BASE)
    running.request("GET", BASE, host="evil.example")
    with socket.create_connection(("127.0.0.1", running.port), timeout=5) as raw:  # a malformed request line
        raw.sendall(f"GET {BASE} HTTP/9\r\n\r\n".encode())
        while raw.recv(65536):
            pass
    out, err = capfd.readouterr()
    assert TOKEN not in out + err and "GET /" not in out + err


def test_a_connection_that_sends_nothing_is_dropped():
    assert server.CockpitServer.__init__.__defaults__[-1] == server.CONN_TIMEOUT_S == 30
    httpd = server.CockpitServer(TOKEN, snapshot_of(cockpit([])), conn_timeout=0.2)
    thread = serve(httpd)
    try:
        with socket.create_connection(("127.0.0.1", httpd.port), timeout=5) as idle:
            started = time.monotonic()
            assert idle.recv(1024) == b""  # closed by the server, not timed out here
            assert time.monotonic() - started < 4
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_with_no_snapshot_the_server_says_nothing_was_generated_and_how_to_generate_it(tmp_path, monkeypatch):
    monkeypatch.setattr(model, "build", no_build)
    httpd = server.CockpitServer(TOKEN, model.Snapshot(tmp_path / "none.pickle"), now=lambda: NOW)
    thread = serve(httpd)
    try:
        for path in (BASE, f"{BASE}league/{A}"):
            response, body = Running(httpd).request("GET", path)
            assert response.status == 200
            assert "Nothing to show yet" in body and model.NOT_GENERATED in body
            assert "/h2h-advisor:refresh" in body and f'href="{BASE}"' in body
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_a_page_load_never_analyses_and_shows_when_its_snapshot_was_generated(monkeypatch):
    from h2h_advisor.service import Advisor

    monkeypatch.setattr(model, "build", no_build)
    monkeypatch.setattr(Advisor, "cockpit", lambda self: no_build())
    httpd = server.CockpitServer(
        TOKEN, snapshot_of(cockpit([league_view()]), NOW - timedelta(minutes=5)), now=lambda: NOW
    )
    thread = serve(httpd)
    try:
        for path in (BASE, f"{BASE}league/{A}"):
            response, body = Running(httpd).request("GET", path)
            assert response.status == 200 and "Hoops League" in body
            assert "<dt>Generated</dt><dd>5 min ago</dd>" in body
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_the_server_stops_after_its_idle_time():
    httpd = server.CockpitServer(TOKEN, snapshot_of(cockpit([])))
    port = httpd.port
    started = time.monotonic()
    server.serve_until_idle(httpd, idle_s=0.3, poll_s=0.05)
    assert time.monotonic() - started < 5
    with pytest.raises(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
        pass


@pytest.mark.parametrize("path", [BASE, f"{BASE}league/{A}"])
def test_the_owners_requests_keep_the_server_up_and_refused_ones_do_not(path):
    httpd = server.CockpitServer(TOKEN, snapshot_of(cockpit([])))
    up = Running(httpd)
    thread = threading.Thread(target=server.serve_until_idle, args=(httpd, 0.6, 0.05), daemon=True)
    thread.start()
    for _ in range(6):  # 1.2 s of requests, twice the idle time
        time.sleep(0.2)
        assert up.request("GET", path)[0].status in (200, 404)
        up.request("GET", "/")  # refused: no prefix
    assert thread.is_alive()
    for _ in range(8):  # only refused requests and pings from here: they do not keep it up
        time.sleep(0.2)
        with contextlib.suppress(OSError):
            up.request("GET", "/")
            up.request("GET", "/s/other-token/")
            up.request("GET", "/ping?nonce=n")
    assert not thread.is_alive()  # gone 1.6 s after the last owner's request, while pings came


def test_reloads_of_another_versions_snapshot_do_not_keep_the_server_up(monkeypatch):
    httpd = server.CockpitServer(TOKEN, snapshot_of(cockpit([league_view()])))
    monkeypatch.setattr(model, "version", lambda: "0.0.0-left-running")  # updated since it started
    up = Running(httpd)
    thread = threading.Thread(target=server.serve_until_idle, args=(httpd, 0.6, 0.05), daemon=True)
    thread.start()
    bodies = []
    for _ in range(8):  # 1.6 s of reloads, past the idle time
        time.sleep(0.2)
        with contextlib.suppress(OSError):
            bodies.append(up.request("GET", BASE)[1])
    assert not thread.is_alive()
    assert model.OTHER_VERSION.replace("'", "&#x27;") in bodies[0] and "/h2h-advisor:cockpit" in bodies[0]


def test_the_server_process_records_its_state_owner_only_and_removes_it_on_exit(monkeypatch):
    handlers = []
    monkeypatch.setattr(server.signal, "signal", lambda sig, handler: handlers.append((sig, handler)))
    done = threading.Thread(target=server.main, kwargs={"idle_s": 1.0}, daemon=True)
    done.start()
    path = paths.cockpit_file()
    deadline = time.monotonic() + 5
    while server.read_state(path) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    state = server.read_state(path)
    assert state is not None and state.pid == os.getpid() and state.version == model.version()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert state.url == f"http://127.0.0.1:{state.port}/s/{state.token}/"
    assert launch.answers(state)
    done.join(timeout=10)
    assert not done.is_alive() and not path.exists()
    assert not launch.answers(state)
    assert handlers == [(signal.SIGTERM, server._stop)]


def test_a_terminated_server_process_removes_its_state_file():
    proc = subprocess.Popen([sys.executable, "-m", "h2h_advisor.cockpit"])  # the tests' home, from the env
    path = paths.cockpit_file()
    try:
        deadline = time.monotonic() + 15
        while server.read_state(path) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        state = server.read_state(path)
        assert state is not None and state.pid == proc.pid and launch.answers(state)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
        assert not path.exists()
    finally:
        proc.kill()
        proc.wait()


def test_sigterm_unwinds_the_server_so_it_removes_its_state_file(monkeypatch):
    seen = []

    def serve(httpd, idle_s, poll_s):
        seen.append(server.read_state(paths.cockpit_file()))
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(5)  # the handler raises here, in the main thread
        httpd.server_close()

    monkeypatch.setattr(server, "serve_until_idle", serve)
    before = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit) as stopped:
            server.main()
    finally:
        signal.signal(signal.SIGTERM, before)
    assert stopped.value.code == 0
    assert seen[0] is not None and seen[0].pid == os.getpid()
    assert not paths.cockpit_file().exists()


def test_a_state_file_that_is_not_the_servers_reads_as_none(tmp_path):
    bad = tmp_path / "cockpit.json"
    bad.write_text('{"pid": "x"}')
    assert server.read_state(bad) is None
    assert server.read_state(tmp_path / "missing.json") is None


def test_a_state_file_from_before_the_version_field_reads_as_no_version(tmp_path):
    old = tmp_path / "cockpit.json"
    old.write_text('{"pid": 7, "port": 8, "token": "t", "started": "s"}')
    assert server.read_state(old) == server.ServerState(7, 8, "t", "s", "")


def test_module_entry_point_runs_the_server(monkeypatch):
    monkeypatch.setattr(server, "main", lambda: 7)
    with pytest.raises(SystemExit) as exit_:
        runpy.run_module("h2h_advisor.cockpit", run_name="__main__")
    assert exit_.value.code == 7


# -- the launcher ---------------------------------------------------------------------


def _start_in_thread(started: list, version: str | None = None):
    """A ``start`` for ``launch.ensure``: a server in this process, its state recorded, of this
    package's version unless told another."""

    def start() -> int:
        httpd = server.CockpitServer(TOKEN, snapshot_of(cockpit([])))
        started.append((httpd, serve(httpd)))
        pid = os.getpid()  # alive, as a started server's pid is
        state = server.ServerState(
            pid, httpd.port, TOKEN, NOW.isoformat(), model.version() if version is None else version
        )
        server.write_state(paths.cockpit_file(), state)
        return pid

    return start


@pytest.fixture
def started():
    servers: list = []
    yield servers
    for httpd, thread in servers:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


def test_the_launcher_reuses_a_live_server_and_replaces_a_dead_one(started):
    with socket.socket() as probe:  # a port nothing listens on any more
        probe.bind(("127.0.0.1", 0))
        dead = probe.getsockname()[1]
    server.write_state(paths.cockpit_file(), server.ServerState(1, dead, "old", NOW.isoformat()))

    first = launch.ensure(_start_in_thread(started))
    assert first.reused is False and len(started) == 1
    assert first.url == f"http://127.0.0.1:{started[0][0].port}{BASE}"

    again = launch.ensure(_start_in_thread(started))
    assert again == launch.Opened(first.url, reused=True) and len(started) == 1


@pytest.mark.parametrize("old", ["0.0.0-before-the-update", ""])  # "" : a server older than the field
def test_the_launcher_replaces_a_live_server_of_another_version(started, old):
    _start_in_thread(started, version=old)()  # left running across an update
    stopped = []
    opened = launch.ensure(_start_in_thread(started), stop=stopped.append)
    assert opened.reused is False and len(started) == 2 and stopped == [os.getpid()]
    assert server.read_state(paths.cockpit_file()).version == model.version()
    assert launch.ensure(_start_in_thread(started), stop=stopped.append).reused is True
    assert stopped == [os.getpid()] and len(started) == 2


def test_stopping_a_server_terminates_its_process_and_a_gone_one_is_fine():
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        launch.stop_server(proc.pid)
        assert proc.wait(timeout=10) == -signal.SIGTERM
        launch.stop_server(proc.pid)  # gone (and reaped): no error
    finally:
        proc.kill()
        proc.wait()


def test_open_cockpit_opens_the_browser_unless_told_not_to(started, monkeypatch):
    opened = []
    monkeypatch.setattr(launch.webbrowser, "open", lambda url: opened.append(url) or True)
    result = launch.open_cockpit(start=_start_in_thread(started))
    assert result == {"url": opened[0], "reused": False, "opened": True}
    assert launch.open_cockpit(open_browser=False, start=_start_in_thread(started)) == {
        "url": opened[0],
        "reused": True,
        "opened": False,
    }
    assert len(opened) == 1


def test_a_live_server_that_is_not_the_one_started_is_not_taken_for_it(started):
    live = _start_in_thread(started)

    def start_another() -> int:  # the state file names a live server, but not this start's
        live()
        return 1

    with pytest.raises(RuntimeError, match="did not start"):
        launch.ensure(start_another, wait_s=0.3, sleep=lambda s: time.sleep(0.01))


def test_another_server_on_the_recorded_port_is_not_the_cockpit():
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"something else")

        def log_message(self, *args):
            pass

    other = HTTPServer(("127.0.0.1", 0), Other)
    thread = threading.Thread(target=other.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        assert not launch.answers(server.ServerState(1, other.server_address[1], TOKEN, NOW.isoformat()))
    finally:
        other.shutdown()
        other.server_close()
        thread.join()


def test_a_stranger_answering_on_the_recorded_port_is_not_adopted_and_never_sees_the_token(started):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    seen = []

    class Stranger(BaseHTTPRequestHandler):  # answers what the old ping answered: a constant
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"h2h-advisor-cockpit")

        def log_message(self, *args):
            pass

    stranger = HTTPServer(("127.0.0.1", 0), Stranger)
    thread = threading.Thread(target=stranger.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    try:
        old = server.ServerState(os.getpid(), stranger.server_address[1], "old-token", NOW.isoformat())
        server.write_state(paths.cockpit_file(), old)  # a live pid, and a port that answers
        opened = launch.ensure(_start_in_thread(started))
    finally:
        stranger.shutdown()
        stranger.server_close()
        thread.join()
    assert opened.reused is False and len(started) == 1
    assert seen and all("old-token" not in path and "Cookie" not in headers for path, headers in seen)


def test_a_recorded_pid_that_is_not_alive_is_never_reused(started, monkeypatch):
    first = launch.ensure(_start_in_thread(started))
    monkeypatch.setattr(launch, "alive", lambda pid: False)  # the server answers, but its pid is gone
    again = launch.ensure(_start_in_thread(started))
    assert again.reused is False and len(started) == 2 and again.url != first.url


def test_alive_is_a_live_process_of_this_user(monkeypatch):
    assert launch.alive(os.getpid())
    assert not launch.alive(0) and not launch.alive(-1)  # process groups, not a process
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    assert not launch.alive(gone.pid)

    def denied(pid, sig):
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(launch.os, "kill", denied)  # another user's process
    assert not launch.alive(os.getpid())


def test_the_launchers_ping_goes_straight_to_the_server_whatever_proxy_the_environment_names(started, monkeypatch):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    proxied = []

    class Proxy(BaseHTTPRequestHandler):  # records what reaches it, answers nothing useful
        def do_GET(self):
            proxied.append(self.path)
            self.send_response(502)
            self.end_headers()

        def log_message(self, *args):
            pass

    proxy = HTTPServer(("127.0.0.1", 0), Proxy)
    thread = threading.Thread(target=proxy.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, f"http://127.0.0.1:{proxy.server_address[1]}")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    try:
        _start_in_thread(started)()
        assert launch.answers(server.read_state(paths.cockpit_file()))
    finally:
        proxy.shutdown()
        proxy.server_close()
        thread.join()
    assert proxied == []


def test_two_launchers_at_once_start_one_server(started):
    start = _start_in_thread(started)

    def slow_start() -> int:  # long enough for the other launcher to look for a server meanwhile
        time.sleep(0.3)
        return start()

    opened: list[launch.Opened] = []
    launchers = [threading.Thread(target=lambda: opened.append(launch.ensure(slow_start))) for _ in range(2)]
    for t in launchers:
        t.start()
    for t in launchers:
        t.join(timeout=20)
    assert len(started) == 1
    assert sorted(o.reused for o in opened) == [False, True] and opened[0].url == opened[1].url


def test_a_server_that_never_answers_is_an_error(monkeypatch):
    with pytest.raises(RuntimeError, match="did not start") as failed:
        launch.ensure(lambda: 99, wait_s=0.2, sleep=lambda s: time.sleep(0.01))

    def ensure(start):
        raise failed.value

    monkeypatch.setattr(launch, "ensure", ensure)
    result = launch.open_cockpit(start=lambda: 99)
    assert set(result) == {"error"} and "cockpit.log" in result["error"]


def test_the_launcher_starts_the_server_module_detached(monkeypatch):
    seen = {}

    class Proc:
        pid = 31337

    def popen(argv, **kwargs):
        seen.update(argv=argv, **kwargs)
        return Proc()

    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    log = paths.cockpit_log()
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("from before\n")
    log.chmod(0o644)
    assert launch.start_server() == 31337
    assert stat.S_IMODE(log.stat().st_mode) == 0o600  # the log is the owner's only
    assert log.read_text() == "from before\n"  # appended to, not replaced
    assert seen["argv"][1:] == ["-m", "h2h_advisor.cockpit"]
    assert seen["start_new_session"] is True and seen["stdin"] is launch.subprocess.DEVNULL
    assert paths.cockpit_log().exists()


def test_a_data_age_is_the_live_datas_and_a_week_old_history_does_not_make_it_old():
    ages = [
        SourceAge(f"yahoo:roster:{A}:9", NOW - timedelta(minutes=30), True),
        SourceAge(f"yahoo:matchup:{A}", NOW - timedelta(minutes=25), True),
        SourceAge(f"yahoo:waivers:{A}", NOW - timedelta(minutes=31), False),
        SourceAge(f"yahoo:history:{A}", NOW - timedelta(days=7), False),
        SourceAge(f"yahoo:settings:{A}", NOW - timedelta(days=6), False),
    ]
    model_ = cockpit([league_view(ages=ages)])
    home, page = render.home(model_, NOW, "n", BASE), render.league(model_, model_.data["leagues"][0], NOW, "n", BASE)
    assert "Data: live 31 min ago" in home and "7 d ago" not in home.split("<h2>Data</h2>")[0]
    assert "<dt>Live data</dt><dd>live 31 min ago" in home
    assert ">2 due for refresh</span>" in home and "not loaded" not in home and "stale</span>" not in home
    hint = (
        "Older than its cache limit (rosters 20 min, the matchup 20 min, free agents and waivers 1 h, "
        "the opponent&#x27;s adds 2 h): /h2h-advisor:refresh in Claude Code, or h2h-advisor refresh in a "
        "terminal, reloads it."
    )
    assert f'title="{hint}">2 due for refresh' in home  # Yahoo mode: no day projections named
    # the league page: live and slow sources named, each due one with its own limit
    assert "<th>Kind</th>" in page and ">slow<" in page and ">live<" in page
    assert page.count('title="Older than its 20 min cache limit: /h2h-advisor:refresh') == 2
    assert "Due for refresh: older than its cache limit; not loaded: never fetched" in page


def test_the_due_tooltip_takes_its_limits_from_the_config_and_names_day_projections_in_bbm_mode():
    ages = [SourceAge(f"yahoo:roster:{A}:9", NOW - timedelta(minutes=15), True)]
    model_ = cockpit([league_view(ages=ages)], projections="bbm")
    model_.data["ttl_s"] = {**model_.data["ttl_s"], "roster": 600}
    home = render.home(model_, NOW, "n", BASE)
    assert "(rosters 10 min, the matchup 20 min, free agents and waivers 1 h, the opponent&#x27;s adds 2 h, " \
        "day projections 3 h)" in home  # fmt: skip
    assert ">1 due for refresh</span>" in home
    page = render.league(model_, model_.data["leagues"][0], NOW, "n", BASE)
    assert 'title="Older than its 10 min cache limit: /h2h-advisor:refresh' in page


def test_a_source_stale_for_want_of_a_load_reads_not_loaded_not_due():
    ages = [
        SourceAge(f"yahoo:roster:{A}:9", NOW - timedelta(minutes=5), True),  # within 20 min: login or failed load
        SourceAge("espn:schedule", None, True),  # never fetched
        SourceAge(f"yahoo:history:{A}", NOW - timedelta(days=7), True),  # no cache limit: a week failed
    ]
    model_ = cockpit([league_view(ages=ages)])
    home, page = render.home(model_, NOW, "n", BASE), render.league(model_, model_.data["leagues"][0], NOW, "n", BASE)
    tip = render.NOT_LOADED_HINT
    assert f'title="{tip}">3 not loaded</span>' in home and "due for refresh</span>" not in home
    assert page.count(f'title="{tip}">not loaded</span>') == 3 and "/h2h-advisor:login" in tip


def test_the_live_data_fact_says_plainly_when_no_live_source_was_read():
    model_ = cockpit([league_view(ages=[SourceAge(f"yahoo:history:{A}", NOW - timedelta(days=7), False)])])
    home = render.home(model_, NOW, "n", BASE)
    assert "<dt>Live data</dt><dd>no live data read</dd>" in home
    assert "Data: oldest 7 d ago" in home  # a league row still gives its oldest
    assert "<dt>Live data</dt><dd>no live data read</dd>" in render.home(cockpit([]), NOW, "n", BASE)


# Every source label the service makes, with its cache limit's ttl_s key and whether it is live.
SOURCE_LABELS = [
    ("yahoo:leagues", "settings", False),
    (f"yahoo:settings:{A}", "settings", False),
    (f"yahoo:moves:{A}", "standings", False),
    (f"yahoo:history:{A}", None, False),
    ("bbm:ros", "bbm_ros", False),
    ("espn:schedule", "espn_schedule", False),
    ("espn:minutes", "espn_minutes", False),
    (f"yahoo:week:{A}", "matchup", True),
    (f"yahoo:matchup:{A}", "matchup", True),
    (f"yahoo:matchup:{A}:7", "matchup", True),
    (f"yahoo:roster:{A}:9", "roster", True),
    (f"yahoo:adds:{A}:3", "adds", True),
    (f"yahoo:free_agents:{A}", "free_agents", True),
    (f"yahoo:waivers:{A}", "free_agents", True),
    (f"yahoo:taken:{A}", "free_agents", True),
    ("bbm:league:30101", "free_agents", True),
    ("bbm:day:2026-11-25", "bbm_day", True),
]


@pytest.mark.parametrize(("label", "key", "live"), SOURCE_LABELS)
def test_every_source_label_has_its_kind_and_cache_limit(label, key, live):
    assert render._source(SourceAge(label, NOW, False)) == (key, live)
    assert key is None or key in Config().ttl_s


def test_the_source_table_holds_exactly_the_labelled_sources():
    assert len(render.SOURCES) == len({p for p, _, _ in render.SOURCES}) == 16


def test_a_source_fresh_at_the_refresh_is_due_once_past_its_limit_when_the_page_is_served():
    # R8: a roster fetched 2 min before the refresh, its page served 6 h after it
    generated = NOW - timedelta(hours=6)
    ages = [SourceAge(f"yahoo:roster:{A}:9", generated - timedelta(minutes=2), False)]
    env = cockpit([league_view(ages=ages)])
    home = render.home(env, NOW, "n", BASE, generated)
    assert "Data: live 6 h ago<span" in home and "1 due for refresh</span>" in home
    assert 'live 6 h ago<span class="tag ok">fresh' not in home and "not loaded</span>" not in home
    page = render.league(env, league_view(ages=ages), NOW, "n", BASE, generated)
    assert ">due for refresh</span>" in page and "Older than its 20 min cache limit" in page
    assert 'class="tag ok">fresh</span>' not in page


def test_a_source_within_its_limit_when_the_page_is_served_reads_fresh():
    generated = NOW - timedelta(minutes=15)
    ages = [SourceAge(f"yahoo:roster:{A}:9", generated - timedelta(minutes=2), False)]  # 17 min now
    env = cockpit([league_view(ages=ages)])
    home = render.home(env, NOW, "n", BASE, generated)
    assert 'Data: live 17 min ago<span class="tag ok">fresh</span>' in home
    assert "due for refresh</span>" not in home and "not loaded</span>" not in home
    page = render.league(env, league_view(ages=ages), NOW, "n", BASE, generated)
    assert 'class="tag ok">fresh</span>' in page and "due for refresh</span>" not in page


def test_a_source_the_refresh_could_not_load_reads_not_loaded_until_past_its_limit():
    ages = [SourceAge(f"yahoo:roster:{A}:9", NOW - timedelta(minutes=5), True)]  # a load failed
    page = render.league(cockpit([league_view(ages=ages)]), league_view(ages=ages), NOW, "n", BASE)
    assert ">not loaded</span>" in page and "due for refresh</span>" not in page
    later = NOW + timedelta(minutes=30)
    page = render.league(cockpit([league_view(ages=ages)]), league_view(ages=ages), later, "n", BASE)
    assert ">due for refresh</span>" in page and ">not loaded</span>" not in page


@pytest.mark.parametrize(
    ("seconds", "words"),
    [(45, "45 s"), (90, "90 s"), (600, "10 min"), (5400, "90 min"), (3600, "1 h"), (10800, "3 h"), (172800, "2 d")],
)
def test_a_cache_limit_is_worded_exactly_in_its_largest_whole_unit(seconds, words):
    assert render._span(seconds) == words


def test_a_limit_that_is_no_whole_hour_reads_in_minutes_in_both_tooltips():
    ages = [SourceAge(f"yahoo:roster:{A}:9", NOW - timedelta(hours=2), True)]
    model_ = cockpit([league_view(ages=ages)])
    model_.data["ttl_s"] = {**model_.data["ttl_s"], "roster": 5400, "free_agents": 90}
    home = render.home(model_, NOW, "n", BASE)
    assert "(rosters 90 min, the matchup 20 min, free agents and waivers 90 s," in home
    page = render.league(model_, model_.data["leagues"][0], NOW, "n", BASE)
    assert 'title="Older than its 90 min cache limit: /h2h-advisor:refresh' in page


def test_a_plan_ranked_by_a_target_shows_the_targets_chance_on_the_meter_and_figures():
    brief = full_brief()
    brief["potential"] = replace(
        brief["potential"], objective="target", target_cats=5, base_target_prob=0.934, target_prob=0.987
    )
    build = WeekBuild(2, A, (), (), "protect the 5-4", WED, date(2026, 11, 29), target_cats=5)
    view = league_view(brief=brief, week_builds=[build])
    model_ = cockpit([view])
    home, page = render.home(model_, NOW, "n", BASE), render.league(model_, view, NOW, "n", BASE)
    assert '<span class="small muted">Chance of 5+ categories</span><span class="num muted">93%</span>' in home
    assert '<span class="num with win">99%</span>' in home
    assert 'class="dot asis at-93"' in home and 'class="dot moves at-99"' in home
    assert "<span>0%</span><span>50%</span><span>100%</span>" in home
    assert "<dt>Chance of 5+ categories</dt>" in page and ">99%</span>" in page
    assert "#2 week build: plans ranked by the chance of 5+ categories, until 2026-11-29 (protect the 5-4)" in page
    # the Add plan names the target and reads each move's gain as points of its chance
    p = brief["potential"]
    assert (
        f"Chance of 5+ categories 93% as is, 99% with these moves (the week build&#x27;s target; expected "
        f"categories {p.base_expected_cats:.1f} as is, {p.expected_cats_won:.1f} with them); adds left {p.adds_left}."
    ) in page
    assert f'<span class="b win">{p.moves[0].gain * 100:+.0f} pts</span>' in page
    assert f"Expected categories {p.base_expected_cats:.1f} as is" not in page
    # without a target the same league reads expected categories
    plain = render.home(cockpit([league_view()]), NOW, "n", BASE)
    assert "Expected categories" in plain and "Chance of" not in plain


def test_a_target_the_plan_misses_leans_lose():
    brief = full_brief("one_win")
    brief["potential"] = replace(
        brief["potential"], objective="target", target_cats=6, base_target_prob=0.30, target_prob=0.45
    )
    home = render.home(cockpit([league_view(brief=brief)]), NOW, "n", BASE)
    assert '<span class="num with lose">45%</span>' in home and "Win chance" not in home
