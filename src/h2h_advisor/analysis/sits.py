"""Sits: starts worth more on the bench, when a category is won by playing fewer games.

Once the counting categories you lead are safe, a starter who adds turnovers (or drags
FG% / FT%) without moving a category still in play costs the week. Benching him on a day
(moving him to BN, never a drop) can win TO or protect a percentage at no cost.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from h2h_advisor.analysis.build import Build
from h2h_advisor.analysis.outlook import WeekAnalysis, WeekContext, analyze_week, matchup_win_prob, remaining_days
from h2h_advisor.analysis.projection import lineup_by_day
from h2h_advisor.analysis.streamers import (
    PLAN_MIN_GAIN,
    PLAN_MIN_GAIN_CATS,
    PLAN_SPARE_GAIN,
    PLAN_SPARE_GAIN_CATS,
    effective_start,
)
from h2h_advisor.models import Category, Player

# Most sits a plan lists: each greedy step rescores every remaining start, and a list
# longer than this is no longer a tweak to the lineup but a different week.
MAX_SITS = 12


@dataclass(frozen=True)
class Sit:
    on: date
    player: Player
    slot: str  # the lineup slot he leaves (a bench player with a game may take it)
    # objective change from this sit, on top of the sits picked before it (the engine's order,
    # not the date's); below 0 it pays only together with the sits picked after it
    gain: float
    per_cat_delta: dict[Category, float]  # win probability change per category from this sit


@dataclass(frozen=True)
class SitPlan:
    moves: list[Sit]
    objective: Literal["categories", "one_win"]
    base_expected_cats: float
    expected_cats_won: float
    base_win_prob: float
    matchup_win_prob: float


def _sit(ctx: WeekContext, player: Player, day: date) -> WeekContext:
    """`ctx` with `player` out of the lineup on `day`; the day's lineup is reassigned around him."""
    active_days = dict(ctx.active_days or {})
    plays = active_days.get(player.key)
    if plays is None:
        plays = {d for d in remaining_days(ctx) if player.nba_team in ctx.schedule.get(d, frozenset())}
    active_days[player.key] = set(plays) - {day}
    return replace(ctx, active_days=active_days)


def plan_sits(ctx: WeekContext, build: Build, max_sits: int = MAX_SITS) -> tuple[SitPlan | None, str | None]:
    """Starts to bench, greedily, while the league objective rises; `None` and why when none pays.

    Each step benches the start (player, day) whose removal scores best, then reassigns that
    day's lineup, so a bench player who slides into the open slot is scored too. The scoring
    is the league objective: expected categories won in categories leagues, matchup win
    probability with punted categories frozen in one-win leagues. A punted category at or
    below 50% earns nothing, so no start is benched for it; every other category counts, a
    safe strong one too. Unlike a stream (`in_play`), a sit spends no add, so a category's
    margin above 90% is not free: what a sit takes from a won category is a real cost.

    Greedy steps run on through small or negative ones (benching one big rarely moves TO, four
    together can), and the plan is the shortest prefix within the spare gain of the best one.
    It is listed only when its total clears the plan bar, which is also what keeps noise out.
    """
    base = analyze_week(ctx)
    objective = base.objective
    conceded = {o.category for o in base.categories if o.category in build.punt and o.win_prob <= 0.5}
    frozen = {o.category: o.win_prob for o in base.categories if o.category in build.punt}
    min_gain, spare = (
        (PLAN_MIN_GAIN_CATS, PLAN_SPARE_GAIN_CATS) if objective == "categories" else (PLAN_MIN_GAIN, PLAN_SPARE_GAIN)
    )

    def score(a: WeekAnalysis) -> float:
        if objective == "one_win":
            return matchup_win_prob([frozen.get(o.category, o.win_prob) for o in a.categories])
        return sum(o.win_prob for o in a.categories if o.category not in conceded)

    start = effective_start(ctx.settings, ctx.today)
    days = [d for d in remaining_days(ctx) if d >= start]
    players = {e.player.key: e.player for e in ctx.my_roster}
    current, now = ctx, base
    steps: list[tuple[Sit, WeekAnalysis]] = []
    for _ in range(max_sits):
        lineups = lineup_by_day(
            current.my_roster,
            current.per_game,
            current.my_lineup_values,
            current.schedule,
            days,
            current.settings.roster_slots,
            active_days=current.active_days,
        )
        best: tuple[float, str, date, WeekContext, WeekAnalysis, str] | None = None
        for day in days:
            for key, slot in sorted(lineups[day].items()):
                trial = _sit(current, players[key], day)
                new = analyze_week(trial)
                gain = score(new) - score(now)
                if best is None or gain > best[0]:
                    best = (gain, key, day, trial, new, slot)
        if best is None:
            break
        gain, key, day, current, new, slot = best
        per_cat = {n.category: n.win_prob - o.win_prob for n, o in zip(new.categories, now.categories, strict=True)}
        steps.append((Sit(day, players[key], slot, gain, per_cat), new))
        now = new

    totals = [score(a) - score(base) for _, a in steps]
    if not totals or max(totals) < min_gain:
        return None, "no bench move clears the bar: every start is worth more than the games it costs"
    keep = next(i for i, t in enumerate(totals) if t >= max(max(totals) - spare, min_gain)) + 1
    after = steps[keep - 1][1]
    return (
        SitPlan(
            moves=sorted((s for s, _ in steps[:keep]), key=lambda s: (s.on, s.player.key)),
            objective=objective,
            base_expected_cats=base.expected_cats_won,
            expected_cats_won=after.expected_cats_won,
            base_win_prob=base.matchup_win_prob,
            matchup_win_prob=after.matchup_win_prob,
        ),
        None,
    )
