"""Player value over a pool of per-game projections, for a source that gives none (Yahoo)."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence

from h2h_advisor.analysis.categories import category_value
from h2h_advisor.models import Category, PlayerValue, StatLine

# Percentage categories: the made and attempted fields they come from.
_SHOTS = {Category.FG_PCT: ("fgm", "fga"), Category.FT_PCT: ("ftm", "fta")}


def z_values(
    pool: Mapping[str, StatLine],
    categories: Sequence[Category],
    others: Mapping[str, StatLine] | None = None,
) -> dict[str, PlayerValue]:
    """Each player's value and category values, by player key.

    A category value is the player's z-score in that category over ``pool`` (population
    standard deviation; 0 for everyone when the pool does not vary). FG% and FT% score
    the makes above the pool's percentage on his attempts (makes - pool% x attempts),
    so volume counts; turnovers count against. The value is the mean of the category
    values, Basketball Monster's Value scale, which the thresholds in analysis/ assume.
    ``others`` (players outside the pool, such as free agents) are scored against the
    pool's percentages, means and spreads without changing them.
    """
    scored = {**pool, **(others or {})}
    cat_values: dict[str, dict[Category, float]] = {key: {} for key in scored}
    for category in categories:
        raw = _raw(pool, scored, category)
        for key, z in _z_scores({key: raw[key] for key in pool}, raw).items():
            cat_values[key][category] = z
    return {
        key: PlayerValue(statistics.fmean(cats.values()) if cats else 0.0, cats) for key, cats in cat_values.items()
    }


def _raw(pool: Mapping[str, StatLine], scored: Mapping[str, StatLine], category: Category) -> dict[str, float]:
    if category in _SHOTS:
        made, attempted = _SHOTS[category]
        attempts = sum(getattr(line, attempted) for line in pool.values())
        pct = sum(getattr(line, made) for line in pool.values()) / attempts if attempts else 0.0
        return {key: getattr(line, made) - pct * getattr(line, attempted) for key, line in scored.items()}
    sign = -1.0 if category is Category.TO else 1.0
    return {key: sign * category_value(line, category) for key, line in scored.items()}


def _z_scores(pool: dict[str, float], raw: dict[str, float]) -> dict[str, float]:
    """``raw`` as z-scores over ``pool``'s mean and spread (0 for all when it has none)."""
    if not pool:
        return dict.fromkeys(raw, 0.0)
    mean = statistics.fmean(pool.values())
    sd = statistics.pstdev(pool.values(), mu=mean)
    return {key: (value - mean) / sd if sd else 0.0 for key, value in raw.items()}
