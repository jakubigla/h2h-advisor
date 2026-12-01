"""Player value over a pool of per-game projections, for a source that gives none (Yahoo)."""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence

from h2h_advisor.analysis.categories import category_value
from h2h_advisor.models import Category, StatLine

# Percentage categories: the made and attempted fields they come from.
_SHOTS = {Category.FG_PCT: ("fgm", "fga"), Category.FT_PCT: ("ftm", "fta")}


def z_values(
    pool: Mapping[str, StatLine], categories: Sequence[Category]
) -> dict[str, tuple[float, dict[Category, float]]]:
    """Each player's value and category values (player key -> (value, {category: z})).

    A category value is the player's z-score in that category over ``pool`` (population
    standard deviation; 0 for everyone when the pool does not vary). FG% and FT% score
    the makes above the pool's percentage on his attempts (makes - pool% x attempts),
    so volume counts; turnovers count against. The value is the mean of the category
    values, Basketball Monster's Value scale, which the thresholds in analysis/ assume.
    """
    cat_values: dict[str, dict[Category, float]] = {key: {} for key in pool}
    for category in categories:
        for key, z in _z_scores(_raw(pool, category)).items():
            cat_values[key][category] = z
    return {key: (statistics.fmean(cats.values()) if cats else 0.0, cats) for key, cats in cat_values.items()}


def _raw(pool: Mapping[str, StatLine], category: Category) -> dict[str, float]:
    if category in _SHOTS:
        made, attempted = _SHOTS[category]
        attempts = sum(getattr(line, attempted) for line in pool.values())
        pct = sum(getattr(line, made) for line in pool.values()) / attempts if attempts else 0.0
        return {key: getattr(line, made) - pct * getattr(line, attempted) for key, line in pool.items()}
    sign = -1.0 if category is Category.TO else 1.0
    return {key: sign * category_value(line, category) for key, line in pool.items()}


def _z_scores(raw: dict[str, float]) -> dict[str, float]:
    if not raw:
        return {}
    mean = statistics.fmean(raw.values())
    sd = statistics.pstdev(raw.values(), mu=mean)
    return {key: (value - mean) / sd if sd else 0.0 for key, value in raw.items()}
