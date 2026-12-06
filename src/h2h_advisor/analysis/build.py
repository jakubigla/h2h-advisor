"""League build (season-long strategy) inference and category weights for streamer scoring."""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist
from typing import Literal

from h2h_advisor.analysis.categories import better, category_value
from h2h_advisor.analysis.outlook import CatOutlook
from h2h_advisor.models import NINE_CAT, Category, Matchup

MIN_WEEKS = 3
STRONG_RATE = 0.75
PUNT_RATE = 0.2
_BUILD_KEYS = frozenset({"strong", "punt", "weak"})
_SAFE_STATUSES = frozenset({"likely_win", "locked_win"})
_AT_RISK_STATUSES = frozenset({"swing", "likely_loss", "locked_loss", "tied"})
_NORMAL = NormalDist()
_PROB_EPS = 1e-6  # inv_cdf is infinite at 0 and 1


@dataclass(frozen=True)
class Build:
    strong: frozenset[Category] = frozenset()
    punt: frozenset[Category] = frozenset()
    weak: frozenset[Category] = frozenset()
    source: Literal["pinned", "inferred", "week", "none"] = "none"


def conceded(build: Build, o: CatOutlook) -> bool:
    """A punted category at or below 50% this week: given up, it earns nothing.

    A punted category you are winning is not conceded: a punt says not to chase it, not to give
    it away. Streams, sits and weights all read this one rule (#92: a copy without the 50% test
    once scored a stream that sank a won punt as free).
    """
    return o.category in build.punt and o.win_prob <= 0.5


def build_from_config(raw: dict[str, list[str]] | None) -> Build | None:
    """Parse a pinned build from config; names are `Category` values."""
    if not raw:
        return None
    unknown = set(raw) - _BUILD_KEYS
    if unknown:
        raise ValueError(f"unknown build keys {sorted(unknown)}; expected {sorted(_BUILD_KEYS)}")

    def parse(key: str) -> frozenset[Category]:
        return frozenset(Category(name) for name in raw.get(key, []))

    return Build(strong=parse("strong"), punt=parse("punt"), weak=parse("weak"), source="pinned")


def matchup_result(m: Matchup, cats: tuple[Category, ...]) -> dict[Category, int]:
    """Per category: 1 if I won the week, 0 on a tie, -1 if I lost."""
    return {c: better(c, category_value(m.my_totals, c), category_value(m.opp_totals, c)) for c in cats}


def infer_build(roster_cat_values: dict[Category, float], history: list[dict[Category, int]]) -> Build:
    """Infer a build: win rates over past weeks where there are enough, else roster strengths."""
    strong: set[Category] = set()
    punt: set[Category] = set()
    undecided: set[Category] = set()
    for c in NINE_CAT:
        results = [week[c] for week in history if c in week]
        if len(results) < MIN_WEEKS:
            undecided.add(c)
            continue
        rate = sum(1.0 if r > 0 else 0.5 if r == 0 else 0.0 for r in results) / len(results)
        if rate >= STRONG_RATE:
            strong.add(c)
        elif rate <= PUNT_RATE:
            punt.add(c)

    ranked = sorted((c for c in NINE_CAT if c in roster_cat_values), key=lambda c: -roster_cat_values[c])
    strong |= set(ranked[: len(NINE_CAT) // 3]) & undecided
    return Build(strong=frozenset(strong), punt=frozenset(punt), source="inferred")


def resolve_build(pinned: Build | None, inferred: Build) -> Build:
    """A pinned build wins whole; nothing is merged with the inferred one."""
    return pinned if pinned is not None else inferred


def with_week_build(season: Build, punt: frozenset[Category], strong: frozenset[Category]) -> Build:
    """The season build with one matchup's punts and strong categories over it.

    A list the week gives replaces the season's; a category the week names leaves
    the other one ("punt TO" takes TO out of a strong list that keeps the rest).
    `weak` stays the season's.
    """
    named = punt | strong
    return Build(
        strong=strong or season.strong - named,
        punt=punt or season.punt - named,
        weak=season.weak,
        source="week",
    )


def category_weights(build: Build, outlook: list[CatOutlook]) -> dict[Category, float]:
    """0.0 for punted categories and strong ones already safely won this week, else 1.0.

    A punted category projected won this week (over 50%) counts like any other: a punt
    says not to chase it, not to give it away, and a categories league counts every
    category won. Weighed 0, a plan would trade a 77% PTS for a coin flip in TO.
    """
    weights: dict[Category, float] = {}
    for o in outlook:
        c = o.category
        safe_strong = c in build.strong and o.status in _SAFE_STATUSES
        weights[c] = 0.0 if conceded(build, o) or safe_strong else 1.0
    return weights


def lineup_weights(
    build: Build, outlook: list[CatOutlook], objective: Literal["categories", "one_win"]
) -> dict[Category, float]:
    """Weights for choosing who starts on a crowded day: how far each category can still move.

    A category's weight is the normal density at its win probability relative to a coin flip,
    exp(-z^2 / 2) with z = inv_cdf(win_prob): one more unit of margin moves a 50% category most,
    and a won (99%) or lost (8%) one little. A punted category at or below 50% weighs 0. In a
    one-win league only the targeted majority (`one_win_targets`) counts, since a category
    outside it does not decide the week.
    """
    targets = set(one_win_targets(build, outlook)) if objective == "one_win" else None
    weights: dict[Category, float] = {}
    for o in outlook:
        if conceded(build, o) or (targets is not None and o.category not in targets):
            weights[o.category] = 0.0
            continue
        z = _NORMAL.inv_cdf(min(max(o.win_prob, _PROB_EPS), 1 - _PROB_EPS))
        weights[o.category] = math.exp(-z * z / 2)
    return weights


def at_risk_strong(build: Build, outlook: list[CatOutlook]) -> list[Category]:
    """Strong categories not currently safe this week (the weekly override flag)."""
    return [o.category for o in outlook if o.category in build.strong and o.status in _AT_RISK_STATUSES]


def one_win_targets(build: Build, outlook: list[CatOutlook]) -> list[Category]:
    """The majority (N // 2 + 1) of categories to aim at in a one-win league.

    Categories by win probability, best first (ties by `outlook` order), a punt you are winning
    among them like any other (#139); conceded punts (`conceded`) fill in, best first, only when
    too few others exist.
    """
    k = len(outlook) // 2 + 1
    ranked = sorted(outlook, key=lambda o: -o.win_prob)  # stable: ties keep outlook order
    chase = [o.category for o in ranked if not conceded(build, o)]
    given_up = [o.category for o in ranked if conceded(build, o)]
    return (chase + given_up)[:k]
