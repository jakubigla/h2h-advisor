import pytest

from h2h_advisor.analysis.build import (
    Build,
    at_risk_strong,
    build_from_config,
    category_weights,
    conceded,
    infer_build,
    lineup_weights,
    matchup_result,
    one_win_targets,
    resolve_build,
    with_week_build,
)
from h2h_advisor.analysis.outlook import CatOutlook
from h2h_advisor.models import NINE_CAT, Category, Matchup, StatLine

C = Category


def outlook(cat, status):
    return CatOutlook(cat, 0.0, 0.0, 0.0, 0.0, 0.5, status)


def test_build_from_config_pinned_league():
    build = build_from_config(
        {
            "punt": ["FG_PCT", "TO", "BLK"],
            "weak": ["REB"],
            "strong": ["FT_PCT", "TPM", "PTS", "AST", "STL"],
        }
    )
    assert build == Build(
        strong=frozenset({C.FT_PCT, C.TPM, C.PTS, C.AST, C.STL}),
        punt=frozenset({C.FG_PCT, C.TO, C.BLK}),
        weak=frozenset({C.REB}),
        source="pinned",
    )
    with pytest.raises(ValueError, match="FG%"):
        build_from_config({"punt": ["FG%"]})


@pytest.mark.parametrize("raw", [None, {}])
def test_build_from_config_empty_is_none(raw):
    assert build_from_config(raw) is None


def test_build_from_config_unknown_key_rejected():
    with pytest.raises(ValueError, match="stong"):
        build_from_config({"stong": ["PTS"]})


def test_matchup_result_turnovers_inverted():
    m = Matchup(
        league_id="L",
        week=1,
        opponent_team_id="2",
        opponent_name="Opp",
        my_totals=StatLine(fgm=40, fga=100, pts=300, to=50, blk=10),
        opp_totals=StatLine(fgm=45, fga=100, pts=300, to=60, blk=5),
        moves_used=0,
    )
    result = matchup_result(m, (C.FG_PCT, C.PTS, C.TO, C.BLK))
    assert result == {C.FG_PCT: -1, C.PTS: 0, C.TO: 1, C.BLK: 1}


def test_infer_from_history():
    history = [{C.BLK: 1, C.FT_PCT: -1, C.PTS: 1} for _ in range(4)]
    roster = {c: 100.0 for c in NINE_CAT}
    build = infer_build(roster, history)
    assert C.BLK in build.strong and C.FT_PCT in build.punt
    assert build.source == "inferred" and build.weak == frozenset()


def test_infer_history_thresholds_with_ties():
    # Over 4 weeks: BLK (2 wins, 2 ties) = 0.75 strong; PTS 0.0 punt; AST 0.25 neutral;
    # STL (2 ties, 2 losses) = 0.25 neutral. A fifth loss drops STL to 1/5 = 0.2: punt.
    history = [
        {C.BLK: 1, C.PTS: -1, C.AST: 1, C.STL: 0},
        {C.BLK: 1, C.PTS: -1, C.AST: -1, C.STL: 0},
        {C.BLK: 0, C.PTS: -1, C.AST: -1, C.STL: -1},
        {C.BLK: 0, C.PTS: -1, C.AST: -1, C.STL: -1},
        {C.BLK: 0, C.PTS: -1, C.AST: -1, C.STL: -1},
    ]
    build = infer_build({}, history[:4])
    assert C.BLK in build.strong and C.PTS in build.punt
    assert C.AST not in build.strong | build.punt
    assert C.STL not in build.strong | build.punt
    assert C.STL in infer_build({}, history).punt


def test_infer_short_history_uses_roster_values():
    roster = dict(zip(NINE_CAT, (1.0, 9.0, 3.0, 8.0, 2.0, 7.0, 4.0, 6.0, 5.0)))
    build = infer_build(roster, [{c: -1 for c in NINE_CAT}])
    assert build.strong == frozenset({C.FT_PCT, C.PTS, C.AST})
    assert build.punt == frozenset()


def test_infer_roster_ties_break_by_nine_cat_order():
    build = infer_build({c: 1.0 for c in NINE_CAT}, [])
    assert build.strong == frozenset({C.FG_PCT, C.FT_PCT, C.TPM})


def test_infer_mixed_history_roster_fills_undecided_only():
    history = [{C.BLK: 1} for _ in range(3)]
    roster = {c: 1.0 for c in NINE_CAT} | {C.REB: 9.0}
    build = infer_build(roster, history)
    # BLK decided by history; the rest are undecided -> top 3 of all 9 by roster value
    assert C.BLK in build.strong
    assert C.REB in build.strong


def test_pinned_overrides_inferred():
    pinned = Build(punt=frozenset({C.BLK}), source="pinned")
    inferred = Build(strong=frozenset({C.BLK}), source="inferred")
    assert resolve_build(pinned, inferred) is pinned
    assert resolve_build(None, inferred) is inferred


def test_weights_zero_for_punt_and_safe_strong():
    build = Build(strong=frozenset({C.BLK}), punt=frozenset({C.FT_PCT}), source="pinned")
    safe = [outlook(C.BLK, "likely_win"), outlook(C.FT_PCT, "swing"), outlook(C.PTS, "likely_win")]
    w = category_weights(build, safe)
    assert w == {C.BLK: 0.0, C.FT_PCT: 0.0, C.PTS: 1.0}
    assert at_risk_strong(build, safe) == []

    risky = [outlook(C.BLK, "swing"), outlook(C.FT_PCT, "likely_loss")]
    assert category_weights(build, risky)[C.BLK] == 1.0
    assert at_risk_strong(build, risky) == [C.BLK]
    assert category_weights(build, [outlook(C.BLK, "locked_win")])[C.BLK] == 0.0


def test_weights_count_a_punted_category_projected_won():
    # A punt is a reason not to chase a category, not to give one away: a categories
    # league counts every category won, so a punted PTS at 77% this week still counts.
    build = Build(punt=frozenset({C.PTS, C.FT_PCT}), source="inferred")
    winning = CatOutlook(C.PTS, 0.0, 0.0, 0.0, 0.0, 0.77, "swing")
    losing = CatOutlook(C.FT_PCT, 0.0, 0.0, 0.0, 0.0, 0.20, "swing")
    assert category_weights(build, [winning, losing]) == {C.PTS: 1.0, C.FT_PCT: 0.0}


@pytest.mark.parametrize(
    ("category", "win_prob", "given_up"),
    [(C.PTS, 0.2, True), (C.PTS, 0.5, True), (C.PTS, 0.51, False), (C.PTS, 0.9, False), (C.AST, 0.2, False)],
)
def test_conceded_is_a_punt_at_or_below_half(category, win_prob, given_up):
    # one rule for streams, sits and weights (#92): a punt you are winning is not given up
    build = Build(punt=frozenset({C.PTS}), source="pinned")
    assert conceded(build, CatOutlook(category, 0.0, 0.0, 0.0, 0.0, win_prob, "swing")) is given_up


@pytest.mark.parametrize("status", ["swing", "likely_loss", "locked_loss", "tied"])
def test_at_risk_statuses(status):
    build = Build(strong=frozenset({C.BLK}))
    assert at_risk_strong(build, [outlook(C.BLK, status)]) == [C.BLK]


def _graded_outlook():
    """Nine categories with win_prob 0.9 down to 0.1 in NINE_CAT order."""
    return [CatOutlook(c, 0.0, 0.0, 0.0, 0.0, 0.9 - 0.1 * i, "swing") for i, c in enumerate(NINE_CAT)]


def test_one_win_targets_five_best_with_conceded_punts_last():
    punt = frozenset({C.FG_PCT, C.TO, C.BLK})
    outlook_ = _graded_outlook()
    wp = {o.category: o.win_prob for o in outlook_}
    wp[C.TO] = 0.95  # a punt you are winning competes like any other (#139)
    outlook_ = [CatOutlook(o.category, 0, 0, 0, 0, wp[o.category], "swing") for o in outlook_]
    targets = one_win_targets(Build(punt=punt), outlook_)
    # FG_PCT (0.9) and BLK (0.1) are punted too: FG_PCT is won, so it counts; BLK is conceded
    expected = sorted((c for c in NINE_CAT if c != C.BLK), key=lambda c: -wp[c])[:5]
    assert targets == expected
    assert C.TO in targets and C.FG_PCT in targets and C.BLK not in targets


def test_one_win_targets_take_a_won_punt_over_the_weakest_other_category():
    # #139: BLK punted at 81%, TPM 30%, AST 40%, STL 35%. The won punt is targeted in place of
    # the weakest non-punted category and weighs in the lineup; a conceded punt stays out.
    wp = {C.FG_PCT: 0.2, C.FT_PCT: 0.1, C.TPM: 0.3, C.PTS: 0.9, C.REB: 0.85, C.AST: 0.4, C.STL: 0.35,
          C.BLK: 0.81, C.TO: 0.15}  # fmt: skip
    outlook_ = [CatOutlook(c, 0, 0, 0, 0, wp[c], "swing") for c in NINE_CAT]
    build = Build(punt=frozenset({C.BLK}))

    assert one_win_targets(build, outlook_) == [C.PTS, C.REB, C.BLK, C.AST, C.STL]
    weights = lineup_weights(build, outlook_, "one_win")
    assert weights[C.BLK] > 0 and weights[C.TPM] == 0.0

    conceded_blk = [CatOutlook(o.category, 0, 0, 0, 0, 0.45 if o.category is C.BLK else o.win_prob, "swing")
                    for o in outlook_]  # fmt: skip
    assert C.BLK not in one_win_targets(build, conceded_blk)
    assert lineup_weights(build, conceded_blk, "one_win")[C.BLK] == 0.0


def test_one_win_targets_fill_with_the_best_conceded_punt():
    # the five weakest (0.5 down to 0.1) punted and conceded: four others, then the best conceded
    punt = frozenset(list(NINE_CAT)[4:])
    outlook_ = _graded_outlook()
    targets = one_win_targets(Build(punt=punt), outlook_)
    assert targets == [*list(NINE_CAT)[:4], NINE_CAT[4]]


def test_one_win_targets_ties_follow_outlook_order():
    outlook_ = [CatOutlook(c, 0.0, 0.0, 0.0, 0.0, 0.5, "swing") for c in NINE_CAT]
    assert one_win_targets(Build(), outlook_) == list(NINE_CAT)[:5]
    assert one_win_targets(Build(), outlook_[:4]) == list(NINE_CAT)[:3]  # N=4 -> k=3


# -- week build ----------------------------------------------------------------------


SEASON = Build(
    strong=frozenset({Category.BLK, Category.FG_PCT, Category.REB, Category.TO}),
    punt=frozenset({Category.AST, Category.FT_PCT, Category.PTS}),
    weak=frozenset({Category.TPM}),
    source="inferred",
)


def test_week_build_replaces_the_lists_it_gives():
    week = with_week_build(SEASON, frozenset({Category.TO}), frozenset({Category.AST, Category.PTS}))
    assert week.punt == {Category.TO}
    assert week.strong == {Category.AST, Category.PTS}
    assert week.weak == {Category.TPM}
    assert week.source == "week"


def test_week_build_takes_what_it_names_out_of_the_other_season_list():
    # only punt given: the season's strong list stays, without TO
    week = with_week_build(SEASON, frozenset({Category.TO}), frozenset())
    assert week.punt == {Category.TO}
    assert week.strong == {Category.BLK, Category.FG_PCT, Category.REB}
    # only strong given: the season's punts stay, without PTS; weak stays the season's
    week = with_week_build(SEASON, frozenset(), frozenset({Category.PTS, Category.TPM}))
    assert week.punt == {Category.AST, Category.FT_PCT}
    assert week.strong == {Category.PTS, Category.TPM}
    assert week.weak == {Category.TPM}


def test_a_week_punt_gives_no_credit_and_a_week_strong_one_is_chased():
    week = with_week_build(SEASON, frozenset({Category.TO}), frozenset({Category.PTS}))
    outlook = [
        CatOutlook(Category.PTS, 700, 710, 700, 710, 0.44, "swing"),
        CatOutlook(Category.TO, 100, 84, 100, 84, 0.08, "likely_loss"),
    ]
    weights = category_weights(week, outlook)
    assert weights == {Category.PTS: 1.0, Category.TO: 0.0}
    assert at_risk_strong(week, outlook) == [Category.PTS]


def _at(cat, win_prob):
    return CatOutlook(cat, 0.0, 0.0, 0.0, 0.0, win_prob, "swing")


def test_lineup_weights_follow_how_far_a_category_can_still_move():
    # exp(-z^2 / 2) with z = inv_cdf(win_prob): 1 at a coin flip, symmetric, small when won or lost
    w = lineup_weights(Build(), [_at(C.PTS, 0.5), _at(C.REB, 0.8), _at(C.AST, 0.2), _at(C.TPM, 0.99)], "categories")
    assert w[C.PTS] == pytest.approx(1.0)
    assert w[C.REB] == pytest.approx(0.702, abs=1e-3)
    assert w[C.AST] == pytest.approx(w[C.REB])
    assert w[C.TPM] == pytest.approx(0.067, abs=1e-3)
    edges = lineup_weights(Build(), [_at(C.STL, 0.0), _at(C.BLK, 1.0)], "categories")
    assert all(0.0 <= v < 1e-3 for v in edges.values())


def test_lineup_weights_drop_a_conceded_punt_but_not_a_punt_projected_won():
    build = Build(punt=frozenset({C.TO, C.PTS, C.BLK}), source="inferred")
    w = lineup_weights(build, [_at(C.TO, 0.4), _at(C.BLK, 0.5), _at(C.PTS, 0.77)], "categories")
    assert w[C.TO] == 0.0
    assert w[C.BLK] == 0.0  # exactly 50% (a locked tie, a zero margin) is conceded too
    assert w[C.PTS] == pytest.approx(0.761, abs=1e-3)


def test_lineup_weights_in_a_one_win_league_count_only_the_targets():
    cats = [_at(c, p) for c, p in zip(NINE_CAT, (0.9, 0.8, 0.7, 0.6, 0.55, 0.4, 0.3, 0.2, 0.1), strict=True)]
    targets = set(one_win_targets(Build(), cats))
    w = lineup_weights(Build(), cats, "one_win")
    for o in cats:
        if o.category in targets:
            assert w[o.category] == pytest.approx(lineup_weights(Build(), [o], "categories")[o.category])
        else:
            assert w[o.category] == 0.0
    assert len(targets) == 5
