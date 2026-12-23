"""Adaptive drop pool, build-weighted streamer ranking and long-term upgrades."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from h2h_advisor.analysis.build import Build, category_weights, conceded
from h2h_advisor.analysis.outlook import (
    LIKELY_LOSS,
    LIKELY_WIN,
    WeekAnalysis,
    WeekContext,
    analyze_week,
    matchup_win_prob,
    prob_at_least,
    remaining_days,
)
from h2h_advisor.analysis.projection import (
    INACTIVE_SLOTS,
    OUT_STATUSES,
    lineup_by_day,
)
from h2h_advisor.analysis.trades import levels_by_position, replacement
from h2h_advisor.identity import normalize_name
from h2h_advisor.models import (
    NINE_CAT,
    Category,
    FreeAgent,
    LeagueSettings,
    Player,
    RosterEntry,
)
from h2h_advisor.sources.schedule import Schedule

MAX_POOL = 3  # most players a streaming move may drop, by default
PLAN_CANDIDATES = 30  # free agents kept for the search, by what they add
# Wide enough that near-equal moves (six centres for one spot on one day) do not crowd out
# the first step of a longer chain, which often ranks below all of them.
PLAN_BEAM = 12  # partial plans kept at each step of the search
PLAN_EXPAND = 12  # next moves tried from each of them
# One bar for a move that drops a throwaway, whether or not he would have started: the gain
# is already net of the games he gives up, so a higher bar for a starter charges those games
# twice (it left 4 of 7 adds unused in a two-week matchup with open slots on light days).
PLAN_MIN_GAIN = 0.01  # win probability
# Categories leagues plan on expected categories won (every category counts in the
# standings): the skill's "negligible" cut.
PLAN_MIN_GAIN_CATS = 0.05
# A swap that drops a streamer added earlier in the plan costs nothing past this week: his
# only value is the games given up, already netted out of the gain, and adds left unused are
# lost when the week ends. Such a swap (a C for a SF on Saturday, for REB and BLK) needs only
# a clearly positive gain, not the bar that protects a roster player.
PLAN_SPARE_GAIN = 0.005
PLAN_SPARE_GAIN_CATS = 0.02
PLAN_SAFE = 0.90  # one-win leagues: at or above this the week is safe, no moves worth a drop
ACTIVATION_POOL = 4  # weakest roster players (by ROS) considered to make room for an IL return
FOLLOW_UP_OPTIONS = 5
FOLLOW_UP_CANDIDATES = 5
# Below these a move is noise: the streaming-advisor skill's "negligible" cut.
MIN_GAIN = 0.05  # categories leagues: expected categories won
MIN_WIN_PROB_GAIN = 0.01  # one-win leagues: matchup win probability

_NEG_INF = float("-inf")


@dataclass(frozen=True)
class StreamerOption:
    add: Player
    drop: Player
    start_days: list[date]  # days the add's team plays while he is on my roster
    usable_days: list[date]  # of those, days he actually gets an active slot
    slot_by_day: dict[date, str]
    raw_games: int
    light_days: list[date]
    delta_expected_cats: float  # weighted, categories in play only (`in_play`); both scoring types
    per_cat_delta: dict[Category, float]  # unweighted
    adds_left_after: int
    objective: Literal["categories", "one_win"]
    delta_objective: float  # what is ranked on: delta_expected_cats, or the win-probability delta
    drop_ros_value: float | None = None
    add_ros_value: float | None = None
    ros_cost_flag: bool = False  # drop is above his position's drop line (`drop_line`)
    follow_up: StreamerOption | None = None
    park: bool = False  # `drop` is moved to an open IL slot, not dropped: no add costs a player
    # the opponent is modelled to add him too (`ctx.opp_modelled`); set by the service
    contested: bool = False

    @property
    def score(self) -> float:
        return self.delta_objective + (self.follow_up.delta_objective if self.follow_up else 0.0)


@dataclass(frozen=True)
class PlannedMove:
    """One dated add/drop of the week plan: make it on `on`, before his lineup locks."""

    on: date
    add: Player
    drop: Player
    usable_days: list[date]  # days the add gets an active slot, from `on` on
    slot_by_day: dict[date, str]
    drop_days_given_up: list[date]  # days from `on` on the drop would have started
    gain: float  # what the move added when picked, in the plan's `objective` units
    adds_left_after: int
    ros_cost_flag: bool = False  # the drop is above replacement level
    claim: bool = (
        False  # the add is on waivers: a claim that clears on `on` (before it, if that is the first day a move counts)
    )
    park: bool = False  # `drop` is moved to an open IL slot on `on`, not dropped
    # the add is on waivers until a day before `make_on`: no claim, a free-agent add once he
    # clears unclaimed, so another team may claim him first
    if_free: bool = False
    # the day to make it (`make_on`): `on` counts from then; a "tomorrow" league needs the day before
    make_on: date | None = None
    # the opponent is modelled to add him too (`ctx.opp_modelled`); set by the service
    contested: bool = False


@dataclass
class _PlanState:
    """A partial plan of the beam search: the moves so far and the roster they leave."""

    analysis: WeekAnalysis
    current: WeekContext
    candidates: tuple[FreeAgent, ...]
    droppable: tuple[RosterEntry, ...]
    added_on: dict[str, date]
    moves: tuple[PlannedMove, ...]
    parks: tuple[RosterEntry, ...] = ()  # players an open IL slot can still take
    il_open: tuple[date, ...] = ()  # the day each open IL slot is free

    @property
    def key(self) -> frozenset:
        return frozenset((m.on, m.add.key, m.drop.key) for m in self.moves)


@dataclass(frozen=True)
class AddPlan:
    """Dated plan for the adds left: what to do today, what to prepare for later days."""

    base_win_prob: float  # no move at all
    base_expected_cats: float
    matchup_win_prob: float  # after every planned move
    expected_cats_won: float
    adds_left: int
    adds_used: int
    moves: list[PlannedMove]  # in date order; those dated today are "do now"
    reason: str | None = None  # why there are no moves, when there are none
    target_cats: int | None = None  # the plan was ranked by P(at least this many categories)
    base_target_prob: float | None = None  # P(at least target_cats) with no move
    target_prob: float | None = None  # ... after every planned move
    # What the plan maximised, and the unit of each move's `gain`: "categories" (build-
    # weighted expected categories won), "one_win" (matchup win probability) or
    # "target" (P(at least target_cats categories)).
    objective: Literal["categories", "one_win", "target"] = "one_win"


@dataclass(frozen=True)
class LongTermUpgrade:
    add: Player
    drop: Player
    ros_value_gain: float
    per_cat_ros_delta: dict[Category, float]
    usable_days_this_week: list[date]
    ros_games: float | None = None  # BBM ROS games remaining, when known
    # the opponent is modelled to add him this week (`ctx.opp_modelled`); set by the service
    contested: bool = False


@dataclass(frozen=True)
class IlMove:
    """An IL player coming back, and who makes room: dropped, or moved to IL (`parked`)."""

    activated: Player
    released: Player
    parked: bool = False
    on: date | None = (
        None  # the return day: the move counts and his IL slot frees then (`make_on` says when to make it)
    )


def _ros(ros_values: dict[str, float], key: str) -> float:
    return ros_values.get(key, _NEG_INF)


def il_eligible(settings: LeagueSettings, status: str | None) -> bool:
    """Today's status lets the player sit in an IL slot (the league's list, else the ruled-out ones)."""
    allowed = OUT_STATUSES if settings.il_statuses is None else set(settings.il_statuses)
    return status is not None and status in allowed


def _with_parks(pool: list[RosterEntry], parks: list[RosterEntry]) -> list[RosterEntry]:
    """The drop pool and the players to park; a player in both is parked, never dropped."""
    keys = {e.player.key for e in parks}
    return [*(e for e in pool if e.player.key not in keys), *parks]


def il_slots(settings: LeagueSettings) -> int:
    return sum(n for slot, n in settings.roster_slots.items() if slot in INACTIVE_SLOTS)


def park_candidates(roster: list[RosterEntry], settings: LeagueSettings, open_slots: int) -> list[RosterEntry]:
    """Active-slot players an open IL slot could take, so an add needs no drop.

    Today's statuses only: a player is parked for the rest of the week and his games
    from the move on count for nothing (no bet on a status lasting or ending).
    """
    if open_slots <= 0:
        return []
    return [e for e in roster if e.slot not in INACTIVE_SLOTS and il_eligible(settings, e.player.status)]


def _take_slot(il_open: tuple[date, ...], day: date) -> tuple[date, ...] | None:
    """`il_open` less the slot a park on `day` uses (the latest one open by then), or None."""
    usable = [d for d in il_open if d <= day]
    if not usable:
        return None
    rest = list(il_open)
    rest.remove(max(usable))
    return tuple(rest)


def drop_pool(
    roster: list[RosterEntry],
    ros_values: dict[str, float],
    free_agents: list[FreeAgent],
    never_drop: set[str],
    margin: float,
    stream_slots: int | None,
    keep: frozenset[str] = frozenset(),
    drop_first: frozenset[str] = frozenset(),
    positional: bool = True,
) -> list[RosterEntry]:
    """Healthy roster players close to replacement level at their positions (or the bottom
    `stream_slots` by value), weakest above that level first.

    `positional=False`: the line is the best free agent at any position + `margin` and the
    order raw value (long-term upgrades' pool, which #49 left as it was).

    Never more than MAX_POOL by default: a streaming move should cost a throwaway, not a
    useful player. An injured player (O, INJ, ...) is never offered, whatever his games
    this week: "he misses nothing" is how a star on a short absence looks free to cut.
    `keep` holds player keys never offered (rotation players by recent minutes).
    `drop_first` holds player keys the user said to drop first: offered ahead of everyone,
    whatever their value, minutes or status (the user decided), unless in an IL slot.
    """
    protected = {normalize_name(name) for name in never_drop}
    chosen = [e for e in roster if e.player.key in drop_first and e.slot not in INACTIVE_SLOTS]
    eligible = sorted(
        (
            e
            for e in roster
            if e.slot not in INACTIVE_SLOTS
            and e.player.status not in OUT_STATUSES
            and e.player.key not in keep
            and e.player.key not in drop_first
            and normalize_name(e.player.name) not in protected
        ),
        key=lambda e: (_ros(ros_values, e.player.key), e.player.key),
    )
    if stream_slots is not None:
        return [*chosen, *eligible][: max(stream_slots, len(chosen))]
    # A guard is measured against the free guards, not the best free centre: a scarce
    # position's player is no throwaway because a deep one has a good free agent.
    if positional:
        levels = drop_levels(ros_values, free_agents)
        eligible.sort(key=lambda e: (_above_replacement(e.player, ros_values, levels), e.player.key))
        pool = [e for e in eligible if _ros(ros_values, e.player.key) <= drop_line(e.player, levels, margin)]
    else:
        best = max(
            (ros_values[f.player.key] for f in free_agents if not f.on_waivers and f.player.key in ros_values),
            default=_NEG_INF,
        )
        pool = [e for e in eligible if _ros(ros_values, e.player.key) <= best + margin]
    if not chosen:
        pool = pool or eligible[:1]
    return [*chosen, *pool][: max(MAX_POOL, len(chosen))]


def pool_exhausted(
    pool: list[RosterEntry], ros_values: dict[str, float], free_agents: list[FreeAgent], margin: float
) -> bool:
    """Whether `drop_pool` fell back to players worth more than replacement: every one is
    above his `drop_line`, so the protections (notes, never-drop, minutes) left no
    throwaway. False for an empty pool (its own reason) or no free agent to measure by."""
    levels = drop_levels(ros_values, free_agents)
    return bool(pool and levels) and all(
        _ros(ros_values, e.player.key) > drop_line(e.player, levels, margin) for e in pool
    )


def drop_levels(ros_values: dict[str, float], free_agents: list[FreeAgent]) -> dict[str, float]:
    """Replacement level per position: what free agents not on waivers give there, by the
    rule trades use (`levels_by_position`). Empty without such free agents."""
    return levels_by_position(
        [
            (f.player.positions, ros_values[f.player.key])
            for f in free_agents
            if not f.on_waivers and f.player.key in ros_values
        ]
    )


def drop_line(player: Player, levels: dict[str, float], margin: float) -> float:
    """The ROS value above which `player` is no stream's price: replacement at his scarcest
    position plus `margin`. No free agent to compare with: every player is above it."""
    return replacement(player.positions, levels) + margin if levels else _NEG_INF


def _above_replacement(player: Player, ros_values: dict[str, float], levels: dict[str, float]) -> float:
    """How far `player`'s ROS value is above the replacement level at his positions."""
    return _ros(ros_values, player.key) - replacement(player.positions, levels)


def effective_start(settings: LeagueSettings, today: date) -> date:
    """First day a move made today affects the lineup."""
    return today + timedelta(days=1) if settings.lineup_effective == "tomorrow" else today


def make_on(settings: LeagueSettings, day: date) -> date:
    """The day to make a move that counts from `day`: the day before, where a move counts from tomorrow.

    A move made on `day` itself in a "tomorrow" league misses that day's games.
    """
    return day - timedelta(days=1) if settings.lineup_effective == "tomorrow" else day


def _after_return(
    roster: list[RosterEntry],
    active_days: dict[str, set[date]],
    days: list[date],
    returning: RosterEntry,
    drop: RosterEntry,
    release: date,
) -> tuple[list[RosterEntry], dict[str, set[date]]]:
    """`returning` leaves IL for the bench; `drop` plays only the days before `release`."""
    kept = {d for d in days if d < release} & active_days.get(drop.player.key, set(days))
    new_roster = [RosterEntry(returning.player, "BN") if e is returning else e for e in roster if e is not drop or kept]
    return new_roster, active_days | {drop.player.key: kept}


def activate_il(
    ctx: WeekContext,
    side: Literal["mine", "opponent"],
    never_drop: set[str] = frozenset(),
    keep: frozenset[str] = frozenset(),
) -> tuple[WeekContext, list[IlMove]]:
    """Plan for every IL-slot player with a game left this week: he comes back.

    A player sits in the IL slot only until he is moved out, so counting him as
    absent understates the roster. The move happens on his first day with a game
    this week (BBM's day projections hold the injury timeline); a player with no
    such day stays in IL. A ruled-out player (O, INJ, SUSP, NA) comes back only on
    days BBM's day projections give him; without them his status keeps him in IL.
    Of the few weakest droppable players by ROS value (`never_drop` names and `keep`
    protected), the drop is the one whose loss costs that side least this week:
    the best trial for my win chance on my side, the worst on the opponent's (the
    weakest wins a tie). He is released from the return day on and plays until then.
    On my side the slot the returning player leaves can instead take an active player
    IL-eligible today (`il_eligible`): he is parked from the return day, his later games
    count for nothing, and nobody is dropped. Of drops and parks, the one that costs the
    week least wins; a tie goes to the park. Returns the new context and the moves, so the
    assumption can be shown.
    """
    protected = {normalize_name(name) for name in never_drop}
    days = remaining_days(ctx)
    start = effective_start(ctx.settings, ctx.today)
    roster = list(ctx.my_roster if side == "mine" else ctx.opp_roster)
    active_days = dict(ctx.active_days or {})

    def plays(key: str, team: str, day: date) -> bool:
        return team in ctx.schedule.get(day, frozenset()) and day in active_days.get(key, set(days))

    roster_field = "my_roster" if side == "mine" else "opp_roster"
    current = ctx
    plan: list[IlMove] = []
    moved: set[str] = set()  # just back from IL: never parked
    released: set[str] = set()  # made room once (dropped or parked): never makes room again
    for entry in list(roster):
        player = entry.player
        if entry.slot not in INACTIVE_SLOTS or player.key not in ctx.per_game:
            continue
        if player.status in OUT_STATUSES and player.key not in active_days:
            continue
        back = [d for d in days if d >= start and plays(player.key, player.nba_team, d)]
        if not back:
            continue  # out for the rest of the week: he stays in IL
        release = back[0]
        candidates = sorted(
            (
                e
                for e in roster
                if e.slot not in INACTIVE_SLOTS
                and e.player.key not in keep
                and e.player.key not in released
                and normalize_name(e.player.name) not in protected
            ),
            key=lambda e: (_ros(ctx.ros_values, e.player.key), e.player.key),
        )[:ACTIVATION_POOL]
        parks = (
            [
                e
                for e in park_candidates(roster, ctx.settings, 1)
                if e.player.key not in moved | released and e.player.key != player.key
            ]
            if side == "mine"
            else []
        )
        if not candidates and not parks:
            continue

        # Of the weakest few by ROS, the one the lineup misses least: a player who
        # would not start anyway costs nothing this week. The opponent drops the one
        # best for them, which is the worst for me. A park costs the week the same
        # games a drop would, and nothing after it.
        trials = []
        for is_park, candidate in [*((False, c) for c in candidates), *((True, p) for p in parks)]:
            new_roster, new_days = _after_return(roster, active_days, days, entry, candidate, release)
            trial = replace(current, **{roster_field: new_roster, "active_days": new_days})
            prob = round(analyze_week(trial).matchup_win_prob, 9)
            trials.append((prob, is_park, candidate, new_roster, new_days))
        if side == "mine":
            # the weakest drop wins a tie among drops, and a park wins a tie with a drop
            _, is_park, drop, roster, active_days = max(trials, key=lambda t: (t[0], t[1]))
        else:
            _, is_park, drop, roster, active_days = min(trials, key=lambda t: t[0])
        moved.add(player.key)
        released.add(drop.player.key)
        current = replace(current, **{roster_field: roster, "active_days": active_days})
        plan.append(IlMove(player, drop.player, parked=is_park, on=release))
    return current, plan


def swap_context(
    ctx: WeekContext,
    drop: RosterEntry,
    add: Player,
    add_days: set[date],
    side: Literal["mine", "opponent"] = "mine",
) -> WeekContext:
    """`ctx` with `drop` released from effective_start on and `add` (on BN) active only on `add_days`.

    The dropped player stays on the `side` roster for the days before effective_start, when
    the move has not yet taken effect and his games still count.
    """
    return _swap(ctx, drop, add, add_days, release_from=effective_start(ctx.settings, ctx.today), side=side)


def _swap(
    ctx: WeekContext,
    drop: RosterEntry,
    add: Player,
    add_days: set[date],
    release_from: date,
    side: Literal["mine", "opponent"] = "mine",
) -> WeekContext:
    if side == "mine":
        ctx = _undo_modelled(ctx, add.key)
    days = remaining_days(ctx)
    active_days = dict(ctx.active_days or {})
    kept = {d for d in days if d < release_from}
    active_days[drop.player.key] = kept & active_days.get(drop.player.key, set(days))
    # The add plays only on window days he is projected to play (absent key: schedule only).
    known = (ctx.active_days or {}).get(add.key)
    active_days[add.key] = set(add_days) if known is None else set(add_days) & known
    roster_field = "my_roster" if side == "mine" else "opp_roster"
    roster = [*getattr(ctx, roster_field), RosterEntry(add, "BN")]
    return replace(ctx, **{roster_field: roster, "active_days": active_days})


def _undo_modelled(ctx: WeekContext, key: str) -> WeekContext:
    """`ctx` without the opponent's modelled add of `key`: he leaves their roster and their
    drop gets his days back. Our add of him undoes theirs; nobody counts for both teams."""
    # ponytail: their add is not re-spent on their next-best free agent, so the gain of denying
    # him assumes they don't replace him (0.05 expected categories high in #122's review); re-run
    # `opponent_adds` without him if that matters.
    undone = next((m for m in ctx.opp_modelled if m.key == key), None)
    if undone is None:
        return ctx
    active_days = dict(ctx.active_days or {})
    if undone.drop_days is None:
        active_days.pop(undone.drop.player.key, None)
    else:
        active_days[undone.drop.player.key] = set(undone.drop_days)
    return replace(
        ctx,
        opp_roster=[e for e in ctx.opp_roster if e.player.key != key],
        active_days=active_days,
        opp_modelled=tuple(m for m in ctx.opp_modelled if m is not undone),
    )


def _modelled(ctx: WeekContext, key: str) -> bool:
    """The opponent is modelled to add him from the effective start: we may add him only then."""
    return any(m.key == key for m in ctx.opp_modelled)


def in_play(win_prob: float) -> float:
    """A category's win probability as this week's adds can use it: clamped to the swing band.

    Below LIKELY_LOSS a category is out of reach and above LIKELY_WIN it is won: 1% to 5% in
    TPM, or 94% to 99% in STL, is model noise, not a category gained, and no reason to spend
    an add. A move that brings a category into the band (8% to 40% REB) still counts from 10%.
    """
    return min(max(win_prob, LIKELY_LOSS), LIKELY_WIN)


def _weighted(weights: dict[Category, float], new: WeekAnalysis, base: WeekAnalysis) -> tuple[float, dict]:
    """Weighted gain in expected categories still in play (`in_play`), and the raw per-category deltas."""
    pairs = list(zip(new.categories, base.categories, strict=True))
    per_cat = {n.category: n.win_prob - b.win_prob for n, b in pairs}
    gain = sum(weights.get(n.category, 0.0) * (in_play(n.win_prob) - in_play(b.win_prob)) for n, b in pairs)
    return gain, per_cat


def _games(ctx: WeekContext, team: str, days: list[date]) -> list[date]:
    return [d for d in days if team in ctx.schedule.get(d, frozenset())]


def _claim_day(f: FreeAgent, days: list[date]) -> date | None:
    """The day a claim of waiver player `f` processes (or the first day a move counts), else None."""
    if not days:
        return None
    return max(days[0], f.waiver_clear) if f.on_waivers and f.waiver_clear else None


def _move_days(ctx: WeekContext, f: FreeAgent, days: list[date]) -> list[date]:
    """The days a plan may date an add of `f`: any day with a game of his left, from his clear day on.

    A waiver claim carries its drop, which Yahoo releases when the claim processes, so a
    claim is dated on its clear day (`_claim_day`). A later day is no claim but a free-agent
    add once he clears unclaimed (`PlannedMove.if_free`): the drop stays until then.
    """
    first = _claim_day(f, days) or (days[0] if days else None)
    if first is None:
        return []
    move_days = [d for d in days if d >= first and _games(ctx, f.player.nba_team, [x for x in days if x >= d])]
    if _modelled(ctx, f.player.key):  # the opponent has him from the effective start: later is too late
        return [d for d in move_days if d == effective_start(ctx.settings, ctx.today)]
    return move_days


def _usable_slots(ctx: WeekContext, add_key: str, days: list[date]) -> dict[date, str]:
    lineups = lineup_by_day(
        ctx.my_roster,
        ctx.per_game,
        ctx.my_lineup_values,
        ctx.schedule,
        days,
        ctx.settings.roster_slots,
        active_days=ctx.active_days,
    )
    return {d: lineups[d][add_key] for d in days if add_key in lineups[d]}


def first_play_day(schedule: Schedule, days: list[date]) -> date | None:
    """The first of ``days`` that is not known to have no NBA games.

    Horizon "today" means the first day an add made now can score: on a day
    without games (Thanksgiving) that is the next day with games. A day missing
    from the schedule (its page did not load) is unknown, so it is not skipped.
    """
    return next((d for d in days if d not in schedule or schedule[d]), None)


def _horizon_days(ctx: WeekContext, horizon: Literal["today", "rest_of_week"]) -> list[date]:
    start = effective_start(ctx.settings, ctx.today)
    days = [d for d in remaining_days(ctx) if d >= start]
    if horizon == "today":
        first = first_play_day(ctx.schedule, days)
        return [first] if first is not None else []
    return days


def _allowed_days(f: FreeAgent, horizon: str, horizon_days: list[date]) -> list[date]:
    if not f.on_waivers:
        return horizon_days
    if horizon == "today" or f.waiver_clear is None:
        return []
    return [d for d in horizon_days if d >= f.waiver_clear]


def _min_gain(objective: Literal["categories", "one_win"]) -> float:
    return MIN_WIN_PROB_GAIN if objective == "one_win" else MIN_GAIN


def _win_prob_delta(frozen: dict[Category, float], new: WeekAnalysis, base: WeekAnalysis) -> float:
    """Change in matchup win probability from `base` to `new`, conceded categories held at `frozen`.

    `frozen` holds the conceded (punted, at or below 50%) categories' win probabilities of the
    ORIGINAL base, so chained swaps (a follow-up is scored against the first swap) add up
    exactly: delta1 + delta2 == M(final) - M(original base), with them frozen throughout.
    """

    def matchup(a: WeekAnalysis) -> float:
        return matchup_win_prob([frozen.get(o.category, o.win_prob) for o in a.categories])

    return matchup(new) - matchup(base)


@dataclass(frozen=True)
class _Scoring:
    weights: dict[Category, float]
    objective: Literal["categories", "one_win"]
    frozen: dict[Category, float]  # conceded categories' win probability at the original base
    light_day_max_games: int
    ros_values: dict[str, float]
    drop_levels: dict[str, float]  # replacement level per position (`drop_levels`)
    margin: float  # drop_margin: above a drop's level by more, the drop costs the season
    parks: frozenset[str] = frozenset()  # keys an open IL slot takes instead of a drop


@dataclass(frozen=True)
class _Swap:
    option: StreamerOption
    ctx: WeekContext
    analysis: WeekAnalysis


def _evaluate(
    ctx: WeekContext,
    base: WeekAnalysis,
    scoring: _Scoring,
    drop: RosterEntry,
    add: Player,
    window: list[date],
    release_from: date,
    adds_left_after: int,
) -> _Swap | None:
    """Swap `drop` (from `release_from`) for `add` (on `window`) and score it against `base`."""
    start_days = _games(ctx, add.nba_team, window)
    swapped = _swap(ctx, drop, add, set(window), release_from)
    slot_by_day = _usable_slots(swapped, add.key, window)
    if not slot_by_day:
        return None
    new = analyze_week(swapped)
    delta, per_cat = _weighted(scoring.weights, new, base)
    delta_objective = _win_prob_delta(scoring.frozen, new, base) if scoring.objective == "one_win" else delta
    usable = sorted(slot_by_day)
    light = [d for d in usable if d in ctx.schedule and len(ctx.schedule[d]) // 2 <= scoring.light_day_max_games]
    drop_ros = scoring.ros_values.get(drop.player.key)
    park = drop.player.key in scoring.parks
    option = StreamerOption(
        add=add,
        drop=drop.player,
        start_days=start_days,
        usable_days=usable,
        slot_by_day=slot_by_day,
        raw_games=len(start_days),
        light_days=light,
        delta_expected_cats=delta,
        per_cat_delta=per_cat,
        adds_left_after=adds_left_after,
        objective=scoring.objective,
        delta_objective=delta_objective,
        drop_ros_value=drop_ros,
        add_ros_value=scoring.ros_values.get(add.key),
        ros_cost_flag=not park
        and drop_ros is not None
        and drop_ros > drop_line(drop.player, scoring.drop_levels, scoring.margin),
        park=park,
    )
    return _Swap(option, swapped, new)


def _keeps_real_chance(scoring: _Scoring, swap: _Swap, base: WeekAnalysis) -> bool:
    """A swap is offered only when the real objective (nothing held or weighted) does not fall.

    One-win: scored with conceded punts held, a swap may still sink one, so the real matchup win
    probability must not fall. Categories: scored on build-weighted categories in play, a swap
    may sink a safe strong category or one past the swing band, so the real expected categories
    won must not fall (#159)."""
    if scoring.objective == "one_win":
        return round(swap.analysis.matchup_win_prob - base.matchup_win_prob, 9) >= 0
    return round(swap.analysis.expected_cats_won - base.expected_cats_won, 9) >= 0


def _sort_key(o: StreamerOption) -> tuple[float, str, str]:
    return (-o.score, o.add.key, o.drop.key)


def rank_streamers(
    ctx: WeekContext,
    free_agents: list[FreeAgent],
    pool: list[RosterEntry],
    horizon: Literal["today", "rest_of_week"],
    build: Build,
    light_day_max_games: int = 4,
    max_results: int = 10,
    margin: float = 0.25,
    parks: list[RosterEntry] | None = None,
    il_open: tuple[date, ...] = (),
) -> tuple[list[StreamerOption], str | None]:
    """Best (add, drop) pairs for the horizon, scored by the league's objective.

    Categories leagues: change in expected categories won, counting only the categories
    still in play this week (not punted, each clamped to the swing band by `in_play`); a swap
    that lowers the real expected categories won (every category, unweighted) is not offered. One-win
    leagues: change in matchup win probability, conceded categories (punted, at or below 50%)
    frozen at their current win probability; a punted category you are winning counts, and a
    swap that lowers the real win probability (nothing frozen) is not offered. Follow-ups are
    guarded the same way. `parks` are
    players an IL slot can take (`park_candidates`),
    from the first day in `il_open` (the day each open slot is free): an add for one of
    them drops nobody (`park`) and counts only from that day. A player the opponent is
    modelled to add (`ctx.opp_modelled`) is offered only from the effective start, when they
    would have him.
    """
    base = analyze_week(ctx)
    if base.adds_left == 0:
        return [], "no adds left this week"
    parks = list(parks or []) if il_open else []
    pool = _with_parks(pool, parks)
    if not pool:
        return [], "drop pool is empty"
    horizon_days = _horizon_days(ctx, horizon)
    start = effective_start(ctx.settings, ctx.today)
    windows: dict[str, list[date]] = {}
    release: dict[str, date] = {}  # a waiver claim only replaces the drop once it processes
    eligible: list[FreeAgent] = []
    for f in free_agents:
        if f.player.status in OUT_STATUSES:
            continue
        window = _allowed_days(f, horizon, horizon_days)
        active = (ctx.active_days or {}).get(f.player.key)
        if [d for d in _games(ctx, f.player.nba_team, window) if active is None or d in active]:
            windows[f.player.key] = window
            release[f.player.key] = max(start, f.waiver_clear) if f.on_waivers else start
            eligible.append(f)
    # Every eligible free agent is scored: a cut by overall value before scoring hides the
    # low-value player who fits this week (a wing for the one open SF slot, a rebounder
    # when REB is the coin flip).
    candidates = sorted(eligible, key=lambda f: (-ctx.my_lineup_values.get(f.player.key, _NEG_INF), f.player.key))

    scoring = _Scoring(
        weights=category_weights(build, base.categories),
        objective=base.objective,
        frozen={o.category: o.win_prob for o in base.categories if conceded(build, o)},
        light_day_max_games=light_day_max_games,
        ros_values=ctx.ros_values,
        drop_levels=drop_levels(ctx.ros_values, free_agents),
        margin=margin,
        parks=frozenset(e.player.key for e in parks),
    )
    adds_left_after = base.adds_left - 1
    swaps: list[_Swap] = []
    for f in candidates:
        for drop in pool:
            window, release_from = windows[f.player.key], release[f.player.key]
            if drop.player.key in scoring.parks:  # the slot takes him once it is free
                window = [d for d in window if d >= il_open[0]]
                release_from = max(release_from, il_open[0])
            if release_from > start and _modelled(ctx, f.player.key):
                continue  # the opponent has him from the effective start: later is too late
            swap = _evaluate(ctx, base, scoring, drop, f.player, window, release_from, adds_left_after)
            if swap is not None:
                swaps.append(swap)
    if not swaps:
        return [], "no add fits an open lineup slot" if eligible else "no eligible free agent"
    swaps = [
        s
        for s in swaps
        if s.option.delta_objective > _min_gain(scoring.objective) and _keeps_real_chance(scoring, s, base)
    ]
    if not swaps:
        return [], "no move improves this week's outlook"
    swaps.sort(key=lambda s: _sort_key(s.option))
    # follow-ups are tried in the order of what each free agent adds on his own
    order = {key: i for i, key in enumerate(dict.fromkeys(s.option.add.key for s in swaps))}
    candidates = sorted((f for f in candidates if f.player.key in order), key=lambda f: order[f.player.key])

    options = [s.option for s in swaps]
    if horizon == "rest_of_week" and adds_left_after >= 1:
        explored: set[str] = set()
        for i, swap in enumerate(swaps):
            if len(explored) == FOLLOW_UP_OPTIONS:
                break
            if swap.option.add.key in explored:
                continue
            explored.add(swap.option.add.key)
            follow_up = _best_follow_up(swap, candidates, windows, scoring, ctx)
            if follow_up is not None:
                options[i] = replace(swap.option, follow_up=follow_up)
    options.sort(key=_sort_key)
    return options[:max_results], None


def plan_adds(
    ctx: WeekContext,
    free_agents: list[FreeAgent],
    pool: list[RosterEntry],
    margin: float = 0.25,
    max_candidates: int = PLAN_CANDIDATES,
    target_cats: int | None = None,
    build: Build | None = None,
    drop_first: frozenset[str] = frozenset(),
    parks: list[RosterEntry] | None = None,
    il_open: tuple[date, ...] = (),
) -> AddPlan:
    """Dated plan by beam search over (day, add, drop) moves, scored by the league's objective.

    `parks` are players an IL slot can take (`park_candidates`); `il_open` holds the day
    each open slot is free (today, or an IL player's return day). A park on a day uses a
    slot free by then; such a move drops nobody (`park`), so it needs only a clearly
    positive gain.

    One-win leagues: matchup win probability, conceded categories (punted, at or below 50%)
    held at the base's win probability, as `rank_streamers` scores them; a move that lowers
    the real chance (nothing held) is never planned. Categories leagues: expected categories won
    in the categories still in play (`in_play`), as `rank_streamers` ranks them; every category counts in the
    standings, so a matchup already likely won still has categories worth chasing, and
    the adds left are chained over the days (today's best, then a swap for whoever fits
    the next days). A move that lowers the real expected categories won (every category,
    unweighted and unclamped) is never planned, so no plan ends below `base_expected_cats`. With `target_cats` the score is instead P(win at least that many
    categories), for a user who wants a bigger win than the matchup needs (e.g. 6 of 9),
    held and guarded the same way; `base_target_prob` and `target_prob` are reported raw.

    An add counts from his move day on and the drop leaves only from that day, so a
    player who plays today is not dropped before he has played. A move can drop an
    earlier planned add after his last useful game. A waiver claim is dated on the day it
    clears (or the first day a move counts, if later), since its drop goes then; a waiver
    player dated later is a free-agent add if he clears unclaimed (`if_free`), marked down by
    the minimum gain (`risk`) so he replaces a sure claim only when clearly better. Conservative on purpose: a move must clear the objective's
    minimum gain (net of the games the drop gives up, so one bar whether he starts or not);
    nothing above replacement level is dropped unless the user named him in
    `drop_first` (player keys to drop first), and a one-win week already PLAN_SAFE is left alone.
    """
    base = analyze_week(ctx)
    weights = category_weights(build or Build(), base.categories)
    objective: Literal["categories", "one_win", "target"] = "target" if target_cats is not None else base.objective
    min_gain, spare_gain = (
        (PLAN_MIN_GAIN_CATS, PLAN_SPARE_GAIN_CATS) if objective == "categories" else (PLAN_MIN_GAIN, PLAN_SPARE_GAIN)
    )

    # conceded categories (punted, at or below 50%) held at the base's win probability, as
    # `rank_streamers` scores them: a gain there alone earns a one-win or target plan nothing
    frozen = {o.category: o.win_prob for o in base.categories if conceded(build or Build(), o)}

    def target_prob(a: WeekAnalysis, held: dict[Category, float]) -> float:
        return prob_at_least([held.get(o.category, o.win_prob) for o in a.categories], target_cats or 0)

    def score(a: WeekAnalysis) -> float:
        if objective == "target":
            return target_prob(a, frozen)
        if objective == "categories":
            return sum(weights.get(o.category, 0.0) * in_play(o.win_prob) for o in a.categories)
        return matchup_win_prob([frozen.get(o.category, o.win_prob) for o in a.categories])

    def lowers_real_chance(new: WeekAnalysis, old: WeekAnalysis) -> bool:
        """A move is never planned when the real objective (nothing held or weighted) falls.

        One-win and target moves are scored on held conceded punts, which may still sink one;
        categories moves on build-weighted categories in play, which a move can win while it
        sinks a safe strong category or one past the swing band (#159)."""

        def raw(a: WeekAnalysis) -> float:
            if objective == "categories":
                return a.expected_cats_won
            return target_prob(a, {}) if objective == "target" else a.matchup_win_prob

        return round(raw(new) - raw(old), 9) < 0

    def tiebreak(a: WeekAnalysis) -> float:
        """Raw expected categories: among plans `in_play` scores alike (a category past 90%
        either way), the one with more games wins (Sat's swap, not Sun's that skips a game)."""
        return sum(weights.get(o.category, 0.0) * o.win_prob for o in a.categories)

    def risk(moves: tuple[PlannedMove, ...]) -> float:
        """What the plan's `if_free` adds are marked down: each must beat the sure claim by the
        objective's minimum gain, since another team may claim him first."""
        return min_gain * sum(m.if_free for m in moves)

    def state_rank(st: _PlanState) -> tuple[float, float]:
        return round(score(st.analysis) - risk(st.moves), 9), tiebreak(st.analysis)

    def plan(moves: list[PlannedMove], analysis: WeekAnalysis, reason: str | None) -> AddPlan:
        ordered = sorted(moves, key=lambda m: (m.on, m.add.key))
        left = base.adds_left
        numbered = []
        for move in ordered:
            left -= 1
            numbered.append(replace(move, adds_left_after=left))
        return AddPlan(
            base_win_prob=base.matchup_win_prob,
            base_expected_cats=base.expected_cats_won,
            matchup_win_prob=analysis.matchup_win_prob,
            expected_cats_won=analysis.expected_cats_won,
            adds_left=base.adds_left,
            adds_used=len(moves),
            moves=numbered,
            reason=reason,
            target_cats=target_cats,
            base_target_prob=None if target_cats is None else target_prob(base, {}),
            target_prob=None if target_cats is None else target_prob(analysis, {}),
            objective=objective,
        )

    if base.adds_left == 0:
        return plan([], base, "no adds left this week")
    if objective == "one_win" and base.matchup_win_prob >= PLAN_SAFE:
        return plan([], base, f"already {base.matchup_win_prob:.0%} to win: no move is worth a drop")
    il_open = tuple(sorted(il_open))
    parks = list(parks or []) if il_open else []
    park_keys = {e.player.key for e in parks}
    pool_keys = {e.player.key for e in pool}
    if not pool and not parks:
        return plan([], base, "drop pool is empty")
    days = _horizon_days(ctx, "rest_of_week")
    if not days:
        return plan([], base, "no days left in the matchup")
    levels = drop_levels(ctx.ros_values, free_agents)
    eligible = sorted(
        (f for f in free_agents if f.player.status not in OUT_STATUSES and (not f.on_waivers or f.waiver_clear)),
        key=lambda f: (-ctx.my_lineup_values.get(f.player.key, _NEG_INF), f.player.key),
    )
    # Candidates are ranked by what they would actually add to this lineup on the day they
    # would arrive (against each drop in the pool), not by overall value: a player with a
    # better schedule beats a better player with fewer games left. Anyone who adds nothing
    # is left out.
    scored: list[tuple[float, str, FreeAgent]] = []
    for f in eligible:
        best_gain = 0.0
        for day in _move_days(ctx, f, days):
            window = [d for d in days if d >= day]
            # a pool player the IL can take is tried both ways: parked once a slot is
            # free, dropped before (or once the slots fill)
            for drop in [*pool, *(p for p in parks if day >= il_open[0] and p not in pool)]:
                swapped = _swap(ctx, drop, f.player, set(window), day)
                if _usable_slots(swapped, f.player.key, window):
                    best_gain = max(best_gain, score(analyze_week(swapped)) - score(base))
        if best_gain > 0:
            scored.append((best_gain, f.player.key, f))
    scored.sort(key=lambda t: (-t[0], t[1]))
    candidates = [f for _, _, f in scored[:max_candidates]]

    def expand(state: _PlanState) -> list[_PlanState]:
        """The best few next moves from `state`, each as a new state."""
        starting = lineup_by_day(
            state.current.my_roster,
            state.current.per_game,
            state.current.my_lineup_values,
            state.current.schedule,
            days,
            state.current.settings.roster_slots,
            active_days=state.current.active_days,
        )
        options = []
        for f in state.candidates:
            for day in _move_days(ctx, f, days):
                window = [d for d in days if d >= day]
                for drop in _with_parks(list(state.droppable), list(state.parks)):
                    if state.added_on.get(drop.player.key, date.min) >= day:
                        continue  # an earlier add leaves only after the day he arrives
                    park = drop in state.parks and _take_slot(state.il_open, day) is not None
                    if drop in state.parks and not park and drop.player.key not in pool_keys:
                        continue  # no IL slot is free by that day, and he is no drop
                    if (
                        not park
                        and _ros(ctx.ros_values, drop.player.key) > drop_line(drop.player, levels, margin)
                        and drop.player.key not in drop_first
                    ):
                        continue  # above replacement level: never a stream's price, unless the user chose him
                    swapped = _swap(state.current, drop, f.player, set(window), day)
                    if not _usable_slots(swapped, f.player.key, window):
                        continue
                    new = analyze_week(swapped)
                    gain = score(new) - score(state.analysis)
                    if park or drop.player.key in state.added_on:
                        bar = spare_gain  # parked, or this week's streamer: nothing lost past the week
                    else:
                        bar = min_gain
                    if gain < bar:
                        continue  # not worth what the drop costs
                    if lowers_real_chance(new, state.analysis):
                        continue  # it sinks a category the score does not count more than it gains elsewhere
                    sure = day == (_claim_day(f, days) or day)  # no other team can take him first
                    marked = round(score(new) - (0.0 if sure else min_gain), 9)
                    key = (marked, tiebreak(new), sure, day.toordinal())
                    options.append((key, new, swapped, f, drop, day, starting, park))
        # an add that hopes he clears unclaimed is marked down by `min_gain` (`risk`), and a
        # sure move wins what is still a tie; then later wins a full tie: more information
        options.sort(key=lambda o: o[0], reverse=True)
        # One day per (add, drop): the same swap made on four different days would fill
        # the beam with one idea and crowd out a chain (today's add, a swap later).
        best_day: dict[tuple[str, str], tuple] = {}
        for o in options:
            best_day.setdefault((o[3].player.key, o[4].player.key), o)
        out = []
        for _, new, swapped, f, drop, day, starting, park in _with_best_per_day(
            list(best_day.values()), PLAN_EXPAND, lambda o: o[5]
        ):
            window = [d for d in days if d >= day]
            drop_ros = ctx.ros_values.get(drop.player.key)
            move = PlannedMove(
                on=day,
                add=f.player,
                drop=drop.player,
                usable_days=sorted(_usable_slots(swapped, f.player.key, window)),
                slot_by_day=_usable_slots(swapped, f.player.key, window),
                drop_days_given_up=[d for d in window if drop.player.key in starting[d]],
                gain=score(new) - score(state.analysis),
                adds_left_after=0,
                ros_cost_flag=not park and drop_ros is not None and drop_ros > drop_line(drop.player, levels, margin),
                claim=day == _claim_day(f, days),
                if_free=f.on_waivers and day != _claim_day(f, days),
                park=park,
                make_on=make_on(ctx.settings, day),
            )
            il_open_after = (_take_slot(state.il_open, day) or ()) if park else state.il_open
            parks_after = tuple(e for e in state.parks if e.player.key != drop.player.key)
            # with the IL slots full, a player who was in the drop pool is a drop again
            returned = () if il_open_after else tuple(e for e in parks_after if e.player.key in pool_keys)
            out.append(
                _PlanState(
                    analysis=new,
                    current=swapped,
                    candidates=tuple(c for c in state.candidates if c.player.key != f.player.key),
                    # a later move may replace this add after his last useful game
                    droppable=(
                        *(e for e in state.droppable if e.player.key != drop.player.key),
                        *returned,
                        RosterEntry(f.player, "BN"),
                    ),
                    added_on={**state.added_on, f.player.key: day},
                    moves=(*state.moves, move),
                    parks=parks_after if il_open_after else (),
                    il_open=il_open_after,
                )
            )
        return out

    # Beam search: the one best move now is not always the start of the best plan (the best
    # player for the whole week can crowd out "today's best, then a better Fri/Sun fit").
    start = _PlanState(
        base,
        ctx,
        tuple(candidates),
        tuple(e for e in pool if e.player.key not in park_keys),
        {},
        (),
        parks=tuple(parks),
        il_open=il_open,
    )
    beam, finished = [start], [start]
    for _ in range(base.adds_left):
        nxt: dict[frozenset, _PlanState] = {}
        for state in beam:
            for new_state in expand(state):
                nxt.setdefault(new_state.key, new_state)
        if not nxt:
            break
        beam = _with_best_per_day(
            sorted(nxt.values(), key=state_rank, reverse=True),
            PLAN_BEAM,
            lambda st: st.moves[-1].on,
        )
        finished += beam

    def roster_drops(st: _PlanState) -> int:
        """Players the plan drops off the roster: not parked, not this week's streamers."""
        return sum(1 for m in st.moves if not m.park and m.drop.key not in st.added_on)

    best = max(
        finished,
        # fewer players off the roster only after the existing ties: games still come first
        key=lambda st: (
            round(score(st.analysis) - risk(st.moves), 6),
            -len(st.moves),
            tiebreak(st.analysis),
            -roster_drops(st),
        ),
    )
    return plan(list(best.moves), best.analysis, None if best.moves else "no move improves this week's outlook")


def _with_best_per_day[T](ranked: list[T], limit: int, day_of: Callable[[T], date]) -> list[T]:
    """The first `limit` of `ranked` (best first), plus the best one of each move day they lack.

    Moves on different days do not compete, they chain: Friday's wing can be swapped for
    Saturday's centre, but once the centre is added on Saturday nothing can still be added
    on Friday. Ranked by gain alone, the bigger later move crowds the earlier one out of the
    search and the chain is never found.
    """
    kept = ranked[:limit]
    days = {day_of(x) for x in kept}
    for x in ranked[limit:]:
        if day_of(x) not in days:
            days.add(day_of(x))
            kept.append(x)
    return kept


def _best_follow_up(
    first: _Swap,
    candidates: list[FreeAgent],
    windows: dict[str, list[date]],
    scoring: _Scoring,
    ctx: WeekContext,
) -> StreamerOption | None:
    """Best positive second stream replacing the first add after his last usable day."""
    first_add = first.option.add
    last_day = first.option.usable_days[-1]
    first_entry = next(e for e in first.ctx.my_roster if e.player.key == first_add.key)
    late_windows = {f.player.key: [d for d in windows[f.player.key] if d > last_day] for f in candidates}
    others = [
        f
        for f in candidates
        if f.player.key != first_add.key
        and not _modelled(ctx, f.player.key)  # a later add of him is too late: the opponent has him
        and _games(ctx, f.player.nba_team, late_windows[f.player.key])
    ][:FOLLOW_UP_CANDIDATES]
    follow_ups = [
        swap.option
        for f in others
        if (
            swap := _evaluate(
                first.ctx,
                first.analysis,
                scoring,
                first_entry,
                f.player,
                late_windows[f.player.key],
                last_day + timedelta(days=1),
                first.option.adds_left_after - 1,
            )
        )
        is not None
        and swap.option.delta_objective > _min_gain(scoring.objective)
        and _keeps_real_chance(scoring, swap, first.analysis)
    ]
    return min(follow_ups, key=_sort_key, default=None)


def long_term_upgrades(
    ctx: WeekContext,
    free_agents: list[FreeAgent],
    pool: list[RosterEntry],
    ros_cat_values: dict[str, dict[Category, float]],
    build: Build,
    margin: float,
    max_results: int = 5,
    ros_games: dict[str, float] | None = None,
) -> list[LongTermUpgrade]:
    """Free agents whose build-weighted ROS value beats the weakest pool player's by ≥ `margin`.

    Players without ROS category values are skipped: unknown is not the same as zero.
    Players with no ROS games remaining (`ros_games` == 0, e.g. out for the season) are
    skipped too; a missing entry is unknown and kept.
    """
    ros_games = ros_games or {}

    def weighted(key: str) -> float:
        cats = ros_cat_values[key]
        return sum(cats.get(c, 0.0) for c in NINE_CAT if c not in build.punt)

    known_pool = [e for e in pool if e.player.key in ros_cat_values]
    if not known_pool:
        return []
    weakest = min(known_pool, key=lambda e: (weighted(e.player.key), e.player.key))
    floor = weighted(weakest.player.key)
    week_days = _horizon_days(ctx, "rest_of_week")
    upgrades = []
    for f in free_agents:
        add = f.player
        if f.on_waivers or add.status in OUT_STATUSES or add.key not in ros_cat_values:
            continue
        if ros_games.get(add.key) == 0:
            continue
        gain = weighted(add.key) - floor
        if gain < margin:
            continue
        add_cats, drop_cats = ros_cat_values[add.key], ros_cat_values[weakest.player.key]
        swapped = swap_context(ctx, weakest, add, set(week_days))
        upgrades.append(
            LongTermUpgrade(
                add=add,
                drop=weakest.player,
                ros_value_gain=gain,
                per_cat_ros_delta={c: add_cats.get(c, 0.0) - drop_cats.get(c, 0.0) for c in NINE_CAT},
                usable_days_this_week=sorted(_usable_slots(swapped, add.key, week_days)),
                ros_games=ros_games.get(add.key),
            )
        )
    upgrades.sort(key=lambda u: (-u.ros_value_gain, u.add.key))
    return upgrades[:max_results]
