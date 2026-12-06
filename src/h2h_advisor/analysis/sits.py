"""Sits: starts worth more on the bench, when a category is won by playing fewer games.

Once the counting categories you lead are safe, a starter who adds turnovers (or drags
FG% / FT%) without moving a category still in play costs the week. Benching him on a day
(moving him to BN, never a drop) can win TO or protect a percentage at no cost.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date
from typing import Literal

from h2h_advisor.analysis.build import Build, conceded
from h2h_advisor.analysis.outlook import WeekAnalysis, WeekContext, analyze_week, matchup_win_prob, remaining_days
from h2h_advisor.analysis.projection import lineup_by_day
from h2h_advisor.analysis.streamers import (
    PLAN_MIN_GAIN,
    PLAN_MIN_GAIN_CATS,
    PLAN_SPARE_GAIN,
    PLAN_SPARE_GAIN_CATS,
    effective_start,
    make_on,
)
from h2h_advisor.models import Category, Player

# Most sits a plan lists: each greedy step rescores every remaining start, and a list
# longer than this is no longer a tweak to the lineup but a different week.
MAX_SITS = 12
_NO_CHANGE = 1e-9  # a sit that moves the objective less than this changes nothing


@dataclass(frozen=True)
class Sit:
    on: date
    player: Player
    slot: str  # the lineup slot he leaves (a bench player with a game may take it)
    # objective change from this sit, on top of the sits picked before it (the engine's order,
    # not the date's); below 0 it pays only together with the sits picked after it
    gain: float
    per_cat_delta: dict[Category, float]  # win probability change per category from this sit
    make_on: date | None = None  # the day to bench him: `on`, or the day before in a "tomorrow" league


@dataclass(frozen=True)
class SitPlan:
    moves: list[Sit]
    # per day with a sit: the bench players the numbers assume start in the open slots
    # (they start that day in the plan's lineup and not in today's projected one)
    starts: dict[date, list[Player]]
    objective: Literal["categories", "one_win"]
    base_expected_cats: float
    expected_cats_won: float
    base_win_prob: float
    matchup_win_prob: float


@dataclass(frozen=True)
class _Step:
    sit: Sit
    ctx: WeekContext
    analysis: WeekAnalysis


def _sit(ctx: WeekContext, player: Player, day: date) -> WeekContext:
    """`ctx` with `player` out of the lineup on `day`; the day's lineup is reassigned around him."""
    active_days = dict(ctx.active_days or {})
    plays = active_days.get(player.key)
    if plays is None:
        plays = {d for d in remaining_days(ctx) if player.nba_team in ctx.schedule.get(d, frozenset())}
    active_days[player.key] = set(plays) - {day}
    return replace(ctx, active_days=active_days)


def _lineups(ctx: WeekContext, days: list[date]) -> dict[date, dict[str, str]]:
    return lineup_by_day(
        ctx.my_roster,
        ctx.per_game,
        ctx.my_lineup_values,
        ctx.schedule,
        days,
        ctx.settings.roster_slots,
        active_days=ctx.active_days,
    )


def plan_sits(ctx: WeekContext, build: Build, max_sits: int = MAX_SITS) -> tuple[SitPlan | None, str | None]:
    """Starts to bench, greedily, while the league objective rises; `None` and why when none pays.

    Each step benches the start (player, day) whose removal scores best, then reassigns that
    day's lineup, so a bench player who slides into the open slot is scored too (and named in
    `starts`). The scoring is the league objective: expected categories won in categories
    leagues, matchup win probability in one-win leagues. A punted category at or below 50% is
    conceded: it earns nothing (frozen at its win probability in one-win), so no start is
    benched for it. Every other category counts, a punted one you are winning and a safe
    strong one too: unlike a stream (`in_play`), a sit spends no add, so a category's margin
    above 90% is not free, and what a sit takes from a won category is a real cost.

    Greedy steps run on through small or negative ones, up to `max_sits` (benching one big
    rarely moves TO, a few together can: the first sits may cost before the later ones pay). A
    sit that changes nothing (an equal bench player takes the slot) is never a step. The plan is the shortest prefix within the spare gain of the best one, listed
    only when its total clears the plan bar, which is also what keeps noise out.

    A plan never lowers the real objective, the one a conceded punt counts in as it falls, as
    ``plan_adds`` and ``rank_streamers`` never do: the raw ``matchup_win_prob`` in one-win, the
    raw ``expected_cats_won`` (every category, unweighted and unclamped) in categories (#165). A
    prefix below the base is never the plan. It is judged on the whole prefix, not each sit,
    since sits pay only together. With a punt conceded, a second greedy ranks the sits by the
    raw objective, so a plan that goes around the start sinking the punt is found too when the
    held greedy takes that start first; the plan is the shortest kept prefix of either within
    the spare gain of the best kept one.
    """
    base = analyze_week(ctx)
    objective = base.objective
    given_up = {o.category: o.win_prob for o in base.categories if conceded(build, o)}
    min_gain, spare = (
        (PLAN_MIN_GAIN_CATS, PLAN_SPARE_GAIN_CATS) if objective == "categories" else (PLAN_MIN_GAIN, PLAN_SPARE_GAIN)
    )

    def score(a: WeekAnalysis) -> float:
        if objective == "one_win":
            return matchup_win_prob([given_up.get(o.category, o.win_prob) for o in a.categories])
        return sum(o.win_prob for o in a.categories if o.category not in given_up)

    def raw(a: WeekAnalysis) -> float:
        """The real objective: nothing held or left out, so a sunk conceded punt counts."""
        return a.matchup_win_prob if objective == "one_win" else a.expected_cats_won

    start = effective_start(ctx.settings, ctx.today)
    days = [d for d in remaining_days(ctx) if d >= start]
    players = {e.player.key: e.player for e in ctx.my_roster}
    base_score = score(base)

    def greedy(rank: Callable[[WeekAnalysis], float]) -> list[_Step]:
        """Up to ``max_sits`` steps, each the sit that ``rank`` rates best; a sit's ``gain`` is on ``score``."""
        current, now = ctx, base
        steps: list[_Step] = []
        for _ in range(max_sits):
            best: tuple[float, _Step] | None = None
            for day, lineup in _lineups(current, days).items():
                for key, slot in sorted(lineup.items()):
                    trial = _sit(current, players[key], day)
                    new = analyze_week(trial)
                    rise = rank(new) - rank(now)
                    if abs(rise) < _NO_CHANGE:
                        continue  # an equal bench player takes the slot: the sit changes nothing
                    if best is None or rise > best[0]:
                        per_cat = {
                            n.category: n.win_prob - o.win_prob
                            for n, o in zip(new.categories, now.categories, strict=True)
                        }
                        gain = score(new) - score(now)
                        sit = Sit(day, players[key], slot, gain, per_cat, make_on(ctx.settings, day))
                        best = (rise, _Step(sit, trial, new))
            if best is None:
                break
            steps.append(best[1])
            current, now = best[1].ctx, best[1].analysis
        return steps

    def keeps_real_objective(step: _Step) -> bool:
        return round(raw(step.analysis) - raw(base), 9) >= 0

    runs = [greedy(score)]
    if given_up:
        runs.append(greedy(raw))
    # every prefix of either run: (its total on the score, whether it keeps the real objective)
    prefixes = [[(score(s.analysis) - base_score, keeps_real_objective(s)) for s in steps] for steps in runs]
    kept_totals = [t for run in prefixes for t, ok in run if ok]
    best_total = max(kept_totals, default=None)
    if best_total is None or best_total < min_gain:
        if any(t >= min_gain for run in prefixes for t, _ in run):
            if objective == "one_win":
                return None, "no bench move clears the bar without lowering your real chance of winning the week"
            return None, "no bench move clears the bar without lowering your expected categories won"
        return None, "no bench move clears the bar: no start is worth benching for the games it costs"
    bar = max(best_total - spare, min_gain)
    # the shortest kept prefix of either run within the spare gain of the best; on a tie the
    # higher total, then the held run's
    i, _, r = min((i, -t, r) for r, run in enumerate(prefixes) for i, (t, ok) in enumerate(run) if ok and t >= bar)
    steps, keep = runs[r], i + 1
    last = steps[keep - 1]
    sat_days = sorted({s.sit.on for s in steps[:keep]})
    before, after = _lineups(ctx, sat_days), _lineups(last.ctx, sat_days)
    return (
        SitPlan(
            moves=sorted((s.sit for s in steps[:keep]), key=lambda s: (s.on, s.player.key)),
            starts={
                d: [players[k] for k in sorted(after[d]) if k not in before[d]]
                for d in sat_days
                if any(k not in before[d] for k in after[d])
            },
            objective=objective,
            base_expected_cats=base.expected_cats_won,
            expected_cats_won=last.analysis.expected_cats_won,
            base_win_prob=base.matchup_win_prob,
            matchup_win_prob=last.analysis.matchup_win_prob,
        ),
        None,
    )
