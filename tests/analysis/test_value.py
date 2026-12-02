import math

import pytest

from h2h_advisor.analysis.value import z_values
from h2h_advisor.models import Category, PlayerValue, StatLine


def test_three_player_two_category_pool_matches_a_hand_calculation():
    pool = {
        "a": StatLine(fgm=5, fga=10, to=1),
        "b": StatLine(fgm=3, fga=10, to=2),
        "c": StatLine(fgm=10, fga=20, to=3),
    }
    values = z_values(pool, (Category.FG_PCT, Category.TO))

    # FG%: pool 18/40 = .45; makes above it on his attempts: a 5 - 4.5 = .5,
    # b 3 - 4.5 = -1.5, c 10 - 9 = 1; mean 0, sd sqrt((.25 + 2.25 + 1) / 3).
    fg_sd = math.sqrt(3.5 / 3)
    fg = {"a": 0.5 / fg_sd, "b": -1.5 / fg_sd, "c": 1 / fg_sd}
    # TO, against: -1, -2, -3; mean -2, sd sqrt(2 / 3).
    to_sd = math.sqrt(2 / 3)
    to = {"a": 1 / to_sd, "b": 0.0, "c": -1 / to_sd}

    assert fg["a"] == pytest.approx(0.46291, abs=1e-5)  # c's 10/20 beats a's 5/10 on volume
    for key in pool:
        assert values[key].cat_values == {
            Category.FG_PCT: pytest.approx(fg[key]),
            Category.TO: pytest.approx(to[key]),
        }
        # The value is the mean over the two categories (BBM's Value scale).
        assert values[key].value == pytest.approx((fg[key] + to[key]) / 2)
    assert values["a"].value == pytest.approx((0.46291 + 1.22474) / 2, abs=1e-5)


def test_no_categories_score_a_value_of_zero():
    pool = {"a": StatLine(pts=10), "b": StatLine(pts=20)}
    assert z_values(pool, ()) == {"a": PlayerValue(0.0, {}), "b": PlayerValue(0.0, {})}


@pytest.mark.parametrize(
    ("category", "field"),
    [
        (Category.TPM, "tpm"),
        (Category.PTS, "pts"),
        (Category.REB, "reb"),
        (Category.AST, "ast"),
        (Category.STL, "stl"),
        (Category.BLK, "blk"),
    ],
)
def test_each_counting_category_scores_its_own_stat_higher_is_better(category, field):
    pool = {"high": StatLine(**{field: 3.0}), "low": StatLine(**{field: 1.0})}
    values = z_values(pool, (category,))
    assert values["high"] == PlayerValue(pytest.approx(1.0), {category: pytest.approx(1.0)})
    assert values["low"] == PlayerValue(pytest.approx(-1.0), {category: pytest.approx(-1.0)})


def test_free_throw_percentage_comes_from_free_throws_made_over_attempted():
    pool = {"good": StatLine(ftm=9, fta=10, fgm=1, fga=10), "bad": StatLine(ftm=5, fta=10, fgm=9, fga=10)}
    values = z_values(pool, (Category.FT_PCT,))
    assert values["good"].cat_values == {Category.FT_PCT: pytest.approx(1.0)}
    assert values["bad"].cat_values == {Category.FT_PCT: pytest.approx(-1.0)}


def test_only_the_leagues_categories_are_scored():
    pool = {"a": StatLine(pts=10, reb=1), "b": StatLine(pts=20, reb=9)}
    assert set(z_values(pool, (Category.PTS,))["a"].cat_values) == {Category.PTS}


def test_a_pool_that_does_not_vary_scores_zero_even_with_no_attempts():
    pool = {"a": StatLine(pts=10), "b": StatLine(pts=10)}
    values = z_values(pool, (Category.PTS, Category.FG_PCT, Category.FT_PCT))
    zero = PlayerValue(0.0, {Category.PTS: 0.0, Category.FG_PCT: 0.0, Category.FT_PCT: 0.0})
    assert values == {"a": zero, "b": zero}


def test_an_empty_pool_has_no_values():
    assert z_values({}, (Category.PTS,)) == {}


def test_players_outside_the_pool_are_scored_against_it_without_moving_it():
    pool = {
        "a": StatLine(fgm=5, fga=10, to=1),
        "b": StatLine(fgm=3, fga=10, to=2),
        "c": StatLine(fgm=10, fga=20, to=3),
    }
    alone = z_values(pool, (Category.FG_PCT, Category.TO))
    values = z_values(pool, (Category.FG_PCT, Category.TO), others={"fa": StatLine(fgm=6, fga=10, to=0)})

    for key in pool:
        assert values[key] == alone[key]  # the free agent changes nobody's numbers
    # FG%: 6 - .45 x 10 = 1.5 over the pool's mean 0 and sd sqrt(3.5 / 3);
    # TO: -0 against the pool's mean -2 and sd sqrt(2 / 3).
    fg, to = 1.5 / math.sqrt(3.5 / 3), 2 / math.sqrt(2 / 3)
    assert values["fa"].cat_values == {Category.FG_PCT: pytest.approx(fg), Category.TO: pytest.approx(to)}
    assert values["fa"].value == pytest.approx((fg + to) / 2)


def test_others_against_an_empty_pool_score_zero():
    values = z_values({}, (Category.PTS,), others={"fa": StatLine(pts=10)})
    assert values == {"fa": PlayerValue(0.0, {Category.PTS: 0.0})}
