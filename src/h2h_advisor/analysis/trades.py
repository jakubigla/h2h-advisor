"""1-for-1 trade proposals: fair on BBM's rest-of-season numbers, better for my build,
scored for the other side's build too, and steered by BBM's Buy Low / Sell High tags.

Pure: every input is rest-of-season data the service gathered; nothing is fetched.
Values are BBM's per-game category values (the ``pV`` .. ``toV`` columns), the scale
`long_term_upgrades` already uses: a player's worth to a build is the mean of his
category values over the categories that build does not punt.

A gain is measured over replacement level: what the same build gets from the free-agent
pool at the player's scarcest position. A build that punts AST and PTS rates most
centers above most guards, but the waiver wire is full of such centers and holds few
guards who fit the build, so a guard for a center of the same raw value is a loss.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field
from typing import Literal

from h2h_advisor.models import NINE_CAT, AnalystTag, Category, Player

# Same band: ranks within max(RANK_FLOOR, RANK_SHARE * the better rank) of each other,
# BBM values within VALUE_BAND, and the one with fewer games left has at least
# GAMES_SHARE of the other's (per-game values hide an injured player's missing games).
# #10 trades with #2..#18, #60 with #48..#72.
RANK_FLOOR = 8
RANK_SHARE = 0.2
VALUE_BAND = 0.15
GAMES_SHARE = 0.75
# My build-weighted gain a proposal needs (the per-game category-value scale).
MIN_GAIN = 0.03
# Ranking: every works_for_both offer before every works_for_me one; within each, each
# tag on my side's terms (my Sell High sent, their Buy Low received) adds TAG_BONUS and
# the other side's gain or loss in its build adds THEIR_WEIGHT of it, so an offer that
# clearly hurts them sinks however much it helps me.
TAG_BONUS = 0.1
THEIR_WEIGHT = 0.5
# A team's inferred punts: categories where its roster total ranks in the league's
# bottom quarter (fewer than a quarter of the teams, rounded up, are strictly below it)
# and is below the league mean, at most MAX_PUNTS of them, furthest below first.
# Fewer than MIN_TEAMS teams with data: no punts inferred.
MAX_PUNTS = 3
MIN_TEAMS = 4
# Replacement level: per primary position, the build value of the REPLACEMENT_DEPTH-th
# best free agent eligible there (the best few get claimed; fewer eligible: the last one).
# A position nobody free can fill is as scarce as it gets: the worst free agent's value.
# A player without a primary position is measured against ANY_POSITION, the same depth
# over the whole pool.
POSITIONS = ("PG", "SG", "SF", "PF", "C")
ANY_POSITION = "any"
REPLACEMENT_DEPTH = 3
# Proposals per player sent and per player received, so one player does not fill the list.
PER_GIVE = 2
PER_GET = 2

BUY_LOW = "Buy Low"
SELL_HIGH = "Sell High"
MUST_ADD = "Must Add"
DROPPABLE = "Droppable"
# Never sent: BBM says the player is rising. Never received: BBM says he is falling or
# replaceable from waivers.
KEEP_TAGS = (BUY_LOW, MUST_ADD)
SHED_TAGS = (SELL_HIGH, DROPPABLE)

Fit = Literal["works_for_both", "works_for_me"]


@dataclass(frozen=True)
class Candidate:
    """A rostered player with his BBM rest-of-season numbers."""

    player: Player
    team_id: str
    team_name: str
    rank: int
    value: float
    cats: dict[Category, float]
    games: float | None = None  # ROS games remaining; None is unknown
    status: str | None = None  # injury status
    tags: tuple[AnalystTag, ...] = ()

    def has_tag(self, name: str) -> bool:
        """A tag of that name, with or without BBM's league-size suffix ("Buy Low 12 teams")."""
        return any(t.tag is not None and (t.tag == name or t.tag.startswith(f"{name} ")) for t in self.tags)


@dataclass(frozen=True)
class Available:
    """A free agent's positions and BBM rest-of-season category values."""

    positions: tuple[str, ...]
    cats: dict[Category, float]


@dataclass(frozen=True)
class Proposal:
    team_id: str
    team_name: str
    give: Candidate
    get: Candidate
    my_gain: float  # build-weighted, per game, over each player's replacement level
    their_gain: float  # in their inferred build, per game, over replacement level too
    fit: Fit
    my_per_cat_delta: dict[Category, float]  # get - give
    their_per_cat_delta: dict[Category, float]  # give - get
    their_punt: frozenset[Category]
    tag_reasons: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    # My build's replacement level of the player received minus the one sent, already
    # taken off my_gain: positive when what I get is easier to find on waivers.
    replacement_gap: float = 0.0
    score: float = field(default=0.0, compare=False)


def same_band(a: Candidate, b: Candidate) -> bool:
    """Close enough on paper that neither manager is offered a fleecing."""
    better = min(a.rank, b.rank)
    rank_ok = abs(a.rank - b.rank) <= max(RANK_FLOOR, math.floor(RANK_SHARE * better))
    games_ok = True
    if a.games is not None and b.games is not None and max(a.games, b.games) > 0:
        games_ok = min(a.games, b.games) >= GAMES_SHARE * max(a.games, b.games)
    return rank_ok and games_ok and abs(a.value - b.value) <= VALUE_BAND


def build_value(cats: dict[Category, float], punt: frozenset[Category]) -> float:
    """Mean category value over the categories not punted (all nine when every one is)."""
    kept = [c for c in NINE_CAT if c not in punt] or list(NINE_CAT)
    return sum(cats.get(c, 0.0) for c in kept) / len(kept)


def _nth_best(values: list[float]) -> float:
    ordered = sorted(values, reverse=True)
    return ordered[min(REPLACEMENT_DEPTH, len(ordered)) - 1]


def replacement_levels(free_agents: list[Available], punt: frozenset[Category]) -> dict[str, float]:
    """Per primary position (and ANY_POSITION), what this build gets from the free-agent
    pool there (see REPLACEMENT_DEPTH). Empty without free agents."""
    return levels_by_position([(f.positions, build_value(f.cats, punt)) for f in free_agents])


def levels_by_position(worth: list[tuple[tuple[str, ...], float]]) -> dict[str, float]:
    """Replacement level per primary position (and ANY_POSITION) from free agents'
    (positions, value) pairs, by the rule above. Empty without free agents."""
    if not worth:
        return {}
    floor = min(v for _, v in worth)
    levels = {}
    for pos in POSITIONS:
        eligible = [v for positions, v in worth if pos in positions]
        levels[pos] = _nth_best(eligible) if eligible else floor
    levels[ANY_POSITION] = _nth_best([v for _, v in worth])
    return levels


def replacement(positions: tuple[str, ...], levels: dict[str, float]) -> float:
    """A player's replacement level: the lowest among his primary positions (his scarcest
    slot), ANY_POSITION without one, 0 without levels."""
    if not levels:
        return 0.0
    eligible = [levels[p] for p in positions if p in POSITIONS]
    return min(eligible) if eligible else levels[ANY_POSITION]


def team_profiles(players: list[Candidate]) -> dict[str, dict[Category, float]]:
    """Each team's roster total per category."""
    profiles: dict[str, dict[Category, float]] = {}
    for p in players:
        totals = profiles.setdefault(p.team_id, dict.fromkeys(NINE_CAT, 0.0))
        for c in NINE_CAT:
            totals[c] += p.cats.get(c, 0.0)
    return profiles


def infer_punts(profiles: dict[str, dict[Category, float]]) -> dict[str, frozenset[Category]]:
    """Per team, the categories it ranks in the league's bottom quarter in (see MAX_PUNTS)."""
    if len(profiles) < MIN_TEAMS:
        return {team: frozenset() for team in profiles}
    quarter = math.ceil(len(profiles) / 4)
    gap: dict[str, dict[Category, float]] = {team: {} for team in profiles}
    for c in NINE_CAT:
        column = [p[c] for p in profiles.values()]
        mean = statistics.fmean(column)
        for team, p in profiles.items():
            below = sum(1 for other in column if other < p[c])
            if below < quarter and p[c] < mean:
                gap[team][c] = p[c] - mean
    return {team: frozenset(sorted(low, key=lambda c: (low[c], c.value))[:MAX_PUNTS]) for team, low in gap.items()}


def _flags(p: Candidate) -> list[str]:
    flags = []
    if p.status:
        flags.append(f"{p.player.name}: injury status {p.status}")
    return flags


def send_block(p: Candidate, protected: frozenset[str], waiver_rank: int | None) -> str | None:
    """Why my player ``p`` is never offered, or None when he may be."""
    if p.player.key in protected:
        return f"{p.player.name} is protected (never_drop in config or a keep note)"
    if waiver_rank is not None and p.rank > waiver_rank:
        return (
            f"{p.player.name} is ranked #{p.rank}, waiver level in a league with {waiver_rank} "
            "rostered players: nobody trades for him, stream instead"
        )
    for tag in KEEP_TAGS:
        if p.has_tag(tag):
            return f"Basketball Monster tags {p.player.name} {tag}: hold him rather than sell"
    return None


def find_trades(
    players: list[Candidate],
    my_team_id: str,
    my_punt: frozenset[Category],
    protected: frozenset[str] = frozenset(),
    *,
    give: str | None = None,
    team: str | None = None,
    max_results: int = 10,
    waiver_rank: int | None = None,
    free_agents: list[Available] | None = None,
) -> list[Proposal]:
    """1-for-1 proposals with every other team, best first.

    ``players`` is every rostered player in the league with BBM numbers, mine
    included (the league's profiles need every team). ``protected`` holds player
    keys never offered. ``give`` keeps only proposals sending that player key,
    ``team`` only those with that team id. ``waiver_rank`` is the number of rostered
    players in the league: a player ranked below it is waiver level (None: no cutoff).
    ``free_agents`` is the league's free-agent pool: each side's gain is measured over
    replacement level in its own build (None or empty: raw build value).

    Never proposed: a pair outside the same band; a player ranked below ``waiver_rank``
    (waiver level: stream him instead); a gain for me below MIN_GAIN;
    my Buy Low or Must Add player sent, or their Sell High or Droppable player
    received; a player with no games left received; a protected player sent.
    """
    punts = infer_punts(team_profiles(players))
    pool = free_agents or []
    levels: dict[frozenset[Category], dict[str, float]] = {}

    def over_replacement(p: Candidate, punt: frozenset[Category]) -> tuple[float, float]:
        """His build value and his replacement level in that build."""
        if punt not in levels:
            levels[punt] = replacement_levels(pool, punt)
        return build_value(p.cats, punt), replacement(p.player.positions, levels[punt])

    waiver_level = waiver_rank if waiver_rank is not None else math.inf
    mine = [p for p in players if p.team_id == my_team_id]
    theirs = [p for p in players if p.team_id != my_team_id]
    proposals: list[Proposal] = []
    for out in mine:
        if send_block(out, protected, waiver_rank) is not None:
            continue
        if give is not None and out.player.key != give:
            continue
        for into in theirs:
            if team is not None and into.team_id != team:
                continue
            if into.rank > waiver_level or into.games == 0 or any(into.has_tag(t) for t in SHED_TAGS):
                continue
            if not same_band(out, into):
                continue
            get_value, get_repl = over_replacement(into, my_punt)
            give_value, give_repl = over_replacement(out, my_punt)
            gap = get_repl - give_repl
            my_gain = get_value - give_value - gap
            if my_gain < MIN_GAIN:
                continue
            their_punt = punts.get(into.team_id, frozenset())
            they_get, they_get_repl = over_replacement(out, their_punt)
            they_give, they_give_repl = over_replacement(into, their_punt)
            their_gain = (they_get - they_get_repl) - (they_give - they_give_repl)
            reasons = []
            if out.has_tag(SELL_HIGH):
                reasons.append(f"sells high on {out.player.name} (BBM: {SELL_HIGH})")
            if into.has_tag(BUY_LOW):
                reasons.append(f"buys low on {into.player.name} (BBM: {BUY_LOW})")
            score = my_gain + TAG_BONUS * len(reasons) + THEIR_WEIGHT * their_gain
            proposals.append(
                Proposal(
                    team_id=into.team_id,
                    team_name=into.team_name,
                    give=out,
                    get=into,
                    my_gain=round(my_gain, 3),
                    their_gain=round(their_gain, 3),
                    fit="works_for_both" if their_gain > 0 else "works_for_me",
                    my_per_cat_delta={c: round(into.cats.get(c, 0.0) - out.cats.get(c, 0.0), 2) for c in NINE_CAT},
                    their_per_cat_delta={c: round(out.cats.get(c, 0.0) - into.cats.get(c, 0.0), 2) for c in NINE_CAT},
                    their_punt=their_punt,
                    tag_reasons=tuple(reasons),
                    flags=tuple(_flags(out) + _flags(into)),
                    replacement_gap=round(gap, 3),
                    score=round(score, 4),
                )
            )
    proposals.sort(key=lambda p: (p.fit != "works_for_both", -p.score, p.give.rank, p.get.rank, p.get.player.key))
    picked: list[Proposal] = []
    per_give: dict[str, int] = {}
    per_get: dict[str, int] = {}
    for p in proposals:
        sent, received = p.give.player.key, p.get.player.key
        if give is None and per_give.get(sent, 0) >= PER_GIVE:
            continue
        if per_get.get(received, 0) >= PER_GET:
            continue
        per_give[sent] = per_give.get(sent, 0) + 1
        per_get[received] = per_get.get(received, 0) + 1
        picked.append(p)
        if len(picked) >= max_results:
            break
    return picked
