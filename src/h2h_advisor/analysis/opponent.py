"""The opponent's expected adds for the rest of the week: how many, from their season pace
and adds left, and which, the free agents whose adds hurt our result most.

Assuming the free agent worst for us is conservative on purpose: a weaker pick only helps us.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from math import floor

from h2h_advisor.analysis.outlook import ModelledAdd, WeekAnalysis, WeekContext, analyze_week, remaining_days
from h2h_advisor.analysis.projection import INACTIVE_SLOTS, OUT_STATUSES, lineup_by_day
from h2h_advisor.analysis.streamers import effective_start, swap_context
from h2h_advisor.models import FreeAgent, LeagueSettings, Player

CANDIDATES = 30  # free agents tried for each add, the best by value
WEEK_DAYS = 7  # the pace is per calendar week, whatever the matchup's length
_NEG_INF = float("-inf")


@dataclass(frozen=True)
class OpponentAdd:
    add: Player
    drop: Player
    games: list[date]  # the days he starts in their lineup


def weeks_played(settings: LeagueSettings, today: date) -> float:
    """Completed weeks plus this matchup's elapsed days in 7-day weeks, at least one week.

    A matchup longer than a week (the opener, NBA Cup, All-Star) counts as one completed week
    once past, and its elapsed days at full weight while it runs.
    """
    matchup_days = (settings.week_end - settings.week_start).days + 1
    elapsed = min(max((today - settings.week_start).days, 0), matchup_days)
    return max(1.0, settings.current_week - 1 + elapsed / WEEK_DAYS)


def adds_per_week(moves: int, settings: LeagueSettings, today: date) -> float:
    return moves / weeks_played(settings, today)


def adds_left(settings: LeagueSettings, used: int | None) -> int:
    """The league's cap less the adds used this matchup, as read; unknown adds used leave the cap."""
    return max(0, settings.max_adds_per_week - (used or 0))


def _open_days(ctx: WeekContext) -> list[date]:
    """The days an add made now counts on: from the effective start to the week's end."""
    start = effective_start(ctx.settings, ctx.today)
    return [d for d in remaining_days(ctx) if d >= start]


def expected_adds(ctx: WeekContext, moves: int, used: int | None) -> int:
    """`round(min(adds left, adds per week × open days ÷ 7))`, halves up."""
    settings = ctx.settings
    pace = adds_per_week(moves, settings, ctx.today) * len(_open_days(ctx)) / WEEK_DAYS
    return floor(min(adds_left(settings, used), pace) + 0.5)


def our_result(analysis: WeekAnalysis) -> float:
    """What our own adds raise: the matchup win probability in a one-win league, else the
    expected categories won."""
    return analysis.matchup_win_prob if analysis.objective == "one_win" else analysis.expected_cats_won


def opponent_adds(
    ctx: WeekContext, free_agents: list[FreeAgent], k: int, released: frozenset[str] = frozenset()
) -> tuple[WeekContext, list[OpponentAdd]]:
    """Up to `k` greedy adds for the opponent, from the effective start on.

    Each add is the free agent whose swap lowers our result (`our_result`) most, tried among
    the CANDIDATES best by `ctx.values` (no waiver player, nobody ruled out or on either
    roster; equal results go to the first by key). He replaces their lowest-value player (by
    `ctx.values`, equal values by key) of the roster before any modelled add who is in no IL
    slot, not ruled out and not `released` (the players their IL returns already make room
    with). An add that does not lower our result is not made, so `k` is a ceiling. Each add is
    recorded on the context (`opp_modelled`), so our own add of him can undo it.
    """
    days = _open_days(ctx)
    rostered = {e.player.key for e in [*ctx.my_roster, *ctx.opp_roster]}
    eligible = (
        f.player
        for f in free_agents
        if not f.on_waivers and f.player.status not in OUT_STATUSES and f.player.key not in rostered
    )
    best_first = sorted(eligible, key=lambda p: (-ctx.values.get(p.key, _NEG_INF), p.key))
    pool = sorted(best_first[:CANDIDATES], key=lambda p: p.key)
    drops = sorted(
        (
            e
            for e in ctx.opp_roster
            if e.slot not in INACTIVE_SLOTS and e.player.status not in OUT_STATUSES and e.player.key not in released
        ),
        key=lambda e: (ctx.values.get(e.player.key, _NEG_INF), e.player.key),
    )
    adds: list[OpponentAdd] = []
    for drop in drops[:k]:
        base = our_result(analyze_week(ctx))
        best: tuple[float, Player, WeekContext] | None = None
        for player in pool:
            trial = swap_context(ctx, drop, player, set(days), side="opponent")
            result = our_result(analyze_week(trial))
            if result < base and (best is None or result < best[0]):
                best = (result, player, trial)
        if best is None:
            break
        _, player, trial = best
        before = (ctx.active_days or {}).get(drop.player.key)
        modelled = ModelledAdd(player.key, drop, None if before is None else frozenset(before))
        ctx = replace(trial, opp_modelled=(*trial.opp_modelled, modelled))
        pool.remove(player)
        lineups = lineup_by_day(
            ctx.opp_roster, ctx.per_game, ctx.values, ctx.schedule, days, ctx.settings.roster_slots, ctx.active_days
        )
        adds.append(OpponentAdd(player, drop.player, [d for d in days if player.key in lineups[d]]))
    return ctx, adds
