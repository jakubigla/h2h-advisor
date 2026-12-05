"""The opponent's expected adds: how many (`expected_adds`) and which (`opponent_adds`).

Every number is recomputed by hand in the test (reference 3).
"""

from dataclasses import replace
from datetime import date

import pytest

from h2h_advisor.analysis.build import Build
from h2h_advisor.analysis.opponent import (
    OpponentAdd,
    adds_left,
    adds_per_week,
    expected_adds,
    opponent_adds,
    our_result,
    weeks_played,
)
from h2h_advisor.analysis.outlook import WeekContext, analyze_week
from h2h_advisor.analysis.streamers import _move_days, activate_il, rank_streamers, swap_context
from h2h_advisor.models import NINE_CAT, FreeAgent, LeagueSettings, Matchup, Player, RosterEntry, StatLine

ZERO = StatLine()
MON, SUN = date(2026, 11, 23), date(2026, 11, 29)
FRI, SAT = date(2026, 11, 27), date(2026, 11, 28)


def settings(**kw) -> LeagueSettings:
    base = {
        "league_id": "L1", "name": "League", "categories": NINE_CAT,
        "roster_slots": {"Util": 3, "BN": 3, "IL": 1}, "max_adds_per_week": 4,
        "week_start": MON, "week_end": SUN, "current_week": 9, "lineup_effective": "today",
    }  # fmt: skip
    return LeagueSettings(**{**base, **kw})


def player(key: str, team: str, status: str | None = None) -> Player:
    return Player(key, key, team, ("PG",), status)


def pts(n: float) -> StatLine:
    return StatLine(fgm=n * 0.4, fga=n, pts=n)


# The opponent: O1 every day, O2 Friday, O3 Saturday; OIL in IL and OUT ruled out, both
# below them by value but never the drop. Three open days: Friday to Sunday.
OPP = [
    RosterEntry(player("O1", "AAA"), "Util"),
    RosterEntry(player("O2", "BBB"), "Util"),
    RosterEntry(player("O3", "CCC"), "Util"),
    RosterEntry(player("OIL", "AAA"), "IL"),
    RosterEntry(player("OUT", "AAA", status="O"), "BN"),
]
MINE = [RosterEntry(player("M1", "AAA"), "Util")]
# F1 every day, F2 Saturday and Sunday, F3 Friday, all below zero by value (z-scores against
# rostered players). FW (waivers), FO (ruled out) and M1 (mine) would hurt us more than any of
# them, and are never the opponent's add.
FREE = [
    FreeAgent(player("F1", "FFF"), False),
    FreeAgent(player("F2", "GGG"), False),
    FreeAgent(player("F3", "HHH"), False),
    FreeAgent(player("FW", "AAA"), True, FRI),
    FreeAgent(player("FO", "AAA", status="O"), False),
    FreeAgent(player("M1", "AAA"), False),
]
VALUES = {"O1": 5.0, "O2": 1.0, "O3": 0.5, "OIL": -5.0, "OUT": -3.0, "M1": 9.0}
VALUES |= {"F1": -1.0, "F2": -2.0, "F3": -0.5, "FW": 9.0, "FO": 9.0}
PER_GAME = {"O1": pts(20), "O2": pts(10), "O3": pts(8), "OIL": pts(30), "OUT": pts(30), "M1": pts(50)}
PER_GAME |= {"F1": pts(15), "F2": pts(12), "F3": pts(18), "FW": pts(40), "FO": pts(40)}
SCHEDULE = {
    FRI: frozenset({"AAA", "BBB", "FFF", "HHH"}),
    SAT: frozenset({"AAA", "CCC", "FFF", "GGG"}),
    SUN: frozenset({"AAA", "FFF", "GGG"}),
}


def ctx(today: date = FRI, opp=OPP, values=VALUES, used: int = 1, **kw) -> WeekContext:
    return WeekContext(
        settings=settings(**kw),
        matchup=Matchup("L1", 9, "T2", "Opp", ZERO, ZERO, used),
        my_roster=list(MINE),
        opp_roster=list(opp),
        per_game=PER_GAME,
        values=values,
        ros_values={},
        schedule=SCHEDULE,
        today=today,
    )


# -- how many ------------------------------------------------------------------------


def test_weeks_played_counts_this_weeks_elapsed_share():
    assert weeks_played(settings(), MON) == 8.0
    assert weeks_played(settings(), FRI) == pytest.approx(8 + 4 / 7)


def test_weeks_played_is_at_least_one_week_in_week_one():
    assert weeks_played(settings(current_week=1), MON) == 1.0
    assert adds_per_week(5, settings(current_week=1), MON) == 5.0


def test_weeks_played_clamps_this_weeks_share_to_the_week():
    assert weeks_played(settings(current_week=3), date(2026, 11, 21)) == 2.0  # before the week
    assert weeks_played(settings(current_week=2), date(2026, 12, 2)) == 2.0  # past its end


TWO_WEEKS = date(2026, 12, 6)  # a 14-day matchup, Monday 23 Nov to Sunday 6 Dec


def test_a_two_week_matchups_elapsed_days_count_in_seven_day_weeks():
    # matchup 7, Saturday of its first week: 6 completed + 5/7, not 5/14
    assert weeks_played(settings(week_end=TWO_WEEKS, current_week=7), SAT) == pytest.approx(6 + 5 / 7)
    # past its end: all 14 days, two weeks
    assert weeks_played(settings(week_end=TWO_WEEKS, current_week=2), date(2026, 12, 13)) == 3.0


def test_a_two_week_matchups_expected_adds_count_its_open_days_in_seven_day_weeks():
    # 40 ÷ (8 + 4/7) = 4.667 a week; × 10 open days (Fri 27 Nov to Sun 6 Dec) / 7 = 6.67 → 7
    assert expected_adds(ctx(week_end=TWO_WEEKS, max_adds_per_week=10), 40, 1) == 7


def test_forty_moves_over_eight_weeks_is_five_a_week():
    assert adds_per_week(40, settings(), MON) == 5.0


def test_adds_left_is_the_cap_less_the_adds_used_and_the_cap_when_unknown():
    assert adds_left(settings(), 1) == 3
    assert adds_left(settings(), None) == 4
    assert adds_left(settings(), 6) == 0


def test_forty_moves_cap_four_one_used_three_of_seven_days_left_is_two_adds():
    # 40 ÷ (8 + 4/7) = 4.667 a week; × 3/7 = 2.0; min(3 left, 2.0) → 2
    assert expected_adds(ctx(), 40, 1) == 2


def test_three_moves_over_eight_weeks_is_no_add():
    # 3 ÷ 8.571 × 3/7 = 0.15 → 0
    assert expected_adds(ctx(), 3, 1) == 0


def test_a_reached_cap_is_no_add_whatever_the_rate():
    assert expected_adds(ctx(), 400, 4) == 0


def test_adds_used_unknown_leaves_the_cap():
    assert expected_adds(ctx(), 400, None) == 4


def test_the_expected_adds_round_half_up():
    # 20 ÷ 8 weeks × 7/7 days = 2.5 → 3
    assert expected_adds(ctx(today=MON), 20, 0) == 3


def test_a_tomorrow_league_counts_the_days_from_tomorrow():
    # 4.667 a week × 2/7 (Saturday, Sunday) = 1.33 → 1
    assert expected_adds(ctx(lineup_effective="tomorrow"), 40, 1) == 1


# -- which ---------------------------------------------------------------------------


def opp_pts(context: WeekContext) -> float:
    return analyze_week(context).opp_proj.pts


def cats(context: WeekContext) -> float:
    return analyze_week(context).expected_cats_won


def test_the_two_adds_are_the_free_agents_whose_swaps_cut_our_odds_most():
    # Only PTS moves (FG% is 40% on both sides): we score 3 × 50 = 150, so every point they
    # add lowers our expected categories. As rostered they score Fri O1 20 + O2 10, Sat
    # O1 20 + O3 8, Sun O1 20: 78 in all. First add, for O3 (the lowest value, 0.5, Saturday):
    # F1 → Fri 45, Sat 35, Sun 35 = 115; F2 → 30 + 32 + 32 = 94; F3 → 48 + 20 + 20 = 88.
    # Second, for O2 (Friday): F2 → Fri 35, Sat 47, Sun 47 = 129; F3 → 53 + 35 + 35 = 123.
    as_rostered = ctx()
    trials = {
        f.player.key: swap_context(as_rostered, OPP[2], f.player, {FRI, SAT, SUN}, side="opponent") for f in FREE[:3]
    }
    assert {k: opp_pts(t) for k, t in trials.items()} == pytest.approx({"F1": 115, "F2": 94, "F3": 88})
    assert cats(trials["F1"]) < cats(trials["F2"]) < cats(trials["F3"]) < cats(as_rostered)

    adjusted, adds = opponent_adds(as_rostered, FREE, 2)
    f1, f2, o2, o3 = (player(k, t) for k, t in (("F1", "FFF"), ("F2", "GGG"), ("O2", "BBB"), ("O3", "CCC")))
    assert adds == [OpponentAdd(f1, o3, [FRI, SAT, SUN]), OpponentAdd(f2, o2, [SAT, SUN])]
    # their points: O1 3 × 20, F1 3 × 15, F2 2 × 12 = 129
    assert opp_pts(adjusted) == pytest.approx(129)
    after_f1 = swap_context(as_rostered, OPP[2], f1, {FRI, SAT, SUN}, side="opponent")
    f3_instead = swap_context(after_f1, OPP[1], player("F3", "HHH"), {FRI, SAT, SUN}, side="opponent")
    assert opp_pts(f3_instead) == pytest.approx(123)
    assert cats(adjusted) < cats(f3_instead)


def test_our_result_is_the_matchup_win_probability_in_a_one_win_league():
    one_win = analyze_week(ctx(scoring_type="one_win"))
    categories = analyze_week(ctx())
    assert our_result(one_win) == one_win.matchup_win_prob
    assert our_result(categories) == categories.expected_cats_won


def test_a_free_agent_below_zero_value_is_added_for_an_open_slot():
    # z-score values put every free agent below zero; FN (-2) plays Saturday and Sunday, when
    # their third Util slot is open: he adds 24 points for O3's 8, and cuts our odds
    opp = [RosterEntry(player("O1", "AAA"), "Util"), RosterEntry(player("O3", "CCC"), "Util")]
    fn = FreeAgent(player("FN", "GGG"), False)
    values = {"O1": 5.0, "O3": 0.5, "FN": -2.0}
    per_game = {**PER_GAME, "FN": pts(12)}
    adjusted, adds = opponent_adds(replace(ctx(opp=opp, values=values), per_game=per_game), [fn], 1)
    assert [(a.add.key, a.drop.key, a.games) for a in adds] == [("FN", "O3", [SAT, SUN])]
    assert opp_pts(adjusted) == pytest.approx(20 * 3 + 12 * 2)


def test_k_is_a_ceiling_an_add_that_does_not_cut_our_odds_is_not_made():
    # a third add would drop O1 (20 a day) for F3 (18, Friday): their points fall
    _, adds = opponent_adds(ctx(), FREE, 3)
    assert [a.add.key for a in adds] == ["F1", "F2"]
    _, adds = opponent_adds(ctx(), FREE, 1)
    assert [a.add.key for a in adds] == ["F1"]


def test_a_free_agent_is_added_once():
    # O3 (-1, Saturday) then O2 (-0.5, Friday) go: F1 again for O2 would start twice on Friday
    values = {**VALUES, "O2": -0.5, "O3": -1.0}
    _, adds = opponent_adds(ctx(values=values), [FREE[0]], 2)
    assert [a.add.key for a in adds] == ["F1"]


def test_a_free_agent_who_adds_nothing_is_not_added():
    # tomorrow league on Friday: F3 plays only Friday, before his add counts
    _, adds = opponent_adds(ctx(lineup_effective="tomorrow"), [FREE[2]], 2)
    assert adds == []


def test_no_cut_for_the_lowest_value_player_stops_the_adds():
    # O3 (0.5) scores 8 on Saturday and Sunday: FX (the same line, the same days) cuts nothing
    # for him. O2 (1) has no game left, so FX for him would cut our odds, but the drop is the
    # lowest-value player.
    opp = [
        RosterEntry(player("O1", "AAA"), "Util"),
        RosterEntry(player("O2", "ZZZ"), "Util"),
        RosterEntry(player("O3", "GGG"), "Util"),
    ]
    values = {"O1": 5.0, "O2": 1.0, "O3": 0.5, "FX": -1.0}
    per_game = {**PER_GAME, "FX": pts(8)}
    fx = FreeAgent(player("FX", "GGG"), False)
    _, adds = opponent_adds(replace(ctx(opp=opp, values=values), per_game=per_game), [fx], 2)
    assert adds == []


def test_a_drop_before_the_effective_start_still_plays_that_day():
    # tomorrow league on Friday: O3 (Saturday only) goes first; O2 keeps his Friday game
    adjusted, adds = opponent_adds(ctx(lineup_effective="tomorrow"), FREE, 2)
    assert [(a.add.key, a.drop.key) for a in adds] == [("F1", "O3"), ("F2", "O2")]
    assert opp_pts(adjusted) == pytest.approx(20 * 3 + 10 + 15 * 2 + 12 * 2)


def test_no_add_leaves_the_opponent_as_rostered():
    as_rostered = ctx()
    adjusted, adds = opponent_adds(as_rostered, FREE, 0)
    assert adds == [] and adjusted == as_rostered
    assert analyze_week(adjusted).matchup_win_prob == analyze_week(as_rostered).matchup_win_prob


def test_a_player_without_a_value_is_the_first_drop():
    values = {**VALUES, "O2": -1.0, "O3": -0.5}
    opp = [*OPP, RosterEntry(player("ONV", "ZZZ"), "BN")]
    _, adds = opponent_adds(ctx(opp=opp, values=values), FREE, 1)
    assert adds[0].drop.key == "ONV"


def test_their_own_player_listed_as_a_free_agent_is_never_their_add():
    # O1 (20 every day) a second time would cut our odds most
    _, adds = opponent_adds(ctx(), [*FREE, FreeAgent(player("O1", "AAA"), False)], 2)
    assert [a.add.key for a in adds] == ["F1", "F2"]


def test_equal_value_drops_fall_to_the_key():
    opp = [OPP[0], OPP[2], OPP[1], *OPP[3:]]  # O3 listed before O2
    values = {**VALUES, "O2": 0.5}
    _, adds = opponent_adds(ctx(opp=opp, values=values), FREE, 1)
    assert adds[0].drop.key == "O2"


def test_equal_cuts_go_to_the_first_free_agent_by_key():
    # the same line and days: FB is worth more, FA comes first by key
    twins = [FreeAgent(player("FB", "FFF"), False), FreeAgent(player("FA", "FFF"), False)]
    values = {**VALUES, "FA": -2.0, "FB": -1.0}
    per_game = {**PER_GAME, "FA": pts(15), "FB": pts(15)}
    _, adds = opponent_adds(replace(ctx(values=values), per_game=per_game), twins, 1)
    assert [a.add.key for a in adds] == ["FA"]


def test_only_the_thirty_best_free_agents_by_value_are_tried():
    # thirty free agents worth -1 have no game; the one who would score, worth -2 or of no
    # value, is not tried
    idle = [FreeAgent(player(f"I{i:02d}", "ZZZ"), False) for i in range(30)]
    late = FreeAgent(player("LATE", "FFF"), False)
    values = {**VALUES, "LATE": -2.0} | {f.player.key: -1.0 for f in idle}
    per_game = {**PER_GAME, "LATE": pts(15)} | {f.player.key: pts(15) for f in idle}
    context = replace(ctx(values=values), per_game=per_game)
    assert opponent_adds(context, [late, *idle], 1)[1] == []
    assert [a.add.key for a in opponent_adds(context, [late, *idle[1:]], 1)[1]] == ["LATE"]
    unvalued = replace(context, values={k: v for k, v in values.items() if k != "LATE"})
    assert opponent_adds(unvalued, [late, *idle], 1)[1] == []


# -- our add of a player they are modelled to add ---------------------------------------


def test_our_add_of_their_modelled_add_takes_him_from_them():
    # they add F1 for O3 and F2 for O2; ours of F1 leaves them O1, O3 back and F2:
    # Fri O1 20, Sat O1 20 + O3 8 + F2 12, Sun O1 20 + F2 12, 92 in all
    adjusted, _ = opponent_adds(ctx(), FREE, 2)
    ours = swap_context(adjusted, MINE[0], FREE[0].player, {FRI, SAT, SUN})
    assert "F1" not in {e.player.key for e in ours.opp_roster}
    assert opp_pts(ours) == pytest.approx(92)
    assert [m.key for m in ours.opp_modelled] == ["F2"]


def test_our_add_of_their_modelled_add_gives_their_drop_his_own_days_back():
    # O3 is projected to play none of his days: back on their roster, he still plays none
    adjusted, _ = opponent_adds(replace(ctx(), active_days={"O3": set()}), FREE, 1)
    ours = swap_context(adjusted, MINE[0], FREE[0].player, {FRI, SAT, SUN})
    assert ours.active_days["O3"] == set()
    assert opp_pts(ours) == pytest.approx(20 * 3 + 10)


def test_no_follow_up_stream_is_their_modelled_add():
    # our F3 stream plays Friday; after it, F1 (theirs from Friday) would be too late
    per_game = {**PER_GAME, "M1": pts(30), "D": pts(1)}
    values = {**VALUES, "D": -3.0}
    mine = [*MINE, RosterEntry(player("D", "ZZZ"), "BN")]
    context = replace(ctx(values=values, scoring_type="one_win"), per_game=per_game, my_roster=mine)
    adjusted, _ = opponent_adds(context, FREE, 1)
    options, _ = rank_streamers(adjusted, FREE[:3], [mine[1]], "rest_of_week", Build())
    follow_ups = {o.add.key: o.follow_up and o.follow_up.add.key for o in options}
    assert follow_ups == {"F1": None, "F3": "F2", "F2": None}


def test_a_swap_on_their_side_leaves_their_modelled_adds_alone():
    adjusted, _ = opponent_adds(ctx(), FREE, 1)  # F1 for O3
    again = swap_context(adjusted, OPP[1], FREE[0].player, {FRI, SAT, SUN}, side="opponent")
    assert [m.key for m in again.opp_modelled] == ["F1"]


def test_we_may_add_their_modelled_add_only_from_the_effective_start():
    adjusted, _ = opponent_adds(ctx(), FREE, 1)  # F1 is theirs
    assert _move_days(adjusted, FREE[0], [FRI, SAT, SUN]) == [FRI]
    assert _move_days(adjusted, FREE[1], [FRI, SAT, SUN]) == [FRI, SAT, SUN]


def test_the_player_their_il_return_releases_is_not_dropped_again():
    # OIL comes back Saturday and they release O2 (their weakest, Friday only) for him; the
    # model's add must not drop O2 a second time, or their full roster holds one too many
    opp = [
        RosterEntry(player("O1", "AAA"), "Util"),
        RosterEntry(player("O2", "BBB"), "Util"),
        RosterEntry(player("O3", "CCC"), "Util"),
        RosterEntry(player("OIL", "GGG"), "IL"),
    ]
    values = {**VALUES, "OIL": 6.0, "O2": 0.4}
    context = ctx(opp=opp, values=values, roster_slots={"Util": 3, "IL": 1})
    context = replace(context, ros_values=dict(values), per_game={**PER_GAME, "OIL": pts(30)})
    with_il, moves = activate_il(context, "opponent")
    assert [(m.activated.key, m.released.key, m.on) for m in moves] == [("OIL", "O2", SAT)]
    _, adds = opponent_adds(with_il, FREE, 1, released=frozenset(m.released.key for m in moves))
    assert [a.drop.key for a in adds] == ["O3"]


def test_no_park_option_adds_their_modelled_add_after_the_effective_start():
    # F1 is theirs from Friday and our IL slot opens only Saturday: a park option for him
    # would come after they have him (V2-1), and credit taking his Friday game from them.
    # F2, not theirs, is still offered as a park.
    park = RosterEntry(player("P", "ZZZ", status="O"), "BN")
    per_game = {**PER_GAME, "M1": pts(30), "P": pts(0)}
    context = replace(ctx(), my_roster=[*MINE, park], per_game=per_game)
    adjusted, _ = opponent_adds(context, FREE, 1)
    assert [m.key for m in adjusted.opp_modelled] == ["F1"]
    options, _ = rank_streamers(adjusted, FREE[:3], [], "rest_of_week", Build(), parks=[park], il_open=(SAT,))
    assert [(o.add.key, o.park, o.usable_days) for o in options] == [("F2", True, [SAT, SUN])]
