from datetime import date, timedelta

import pytest

from h2h_advisor.analysis.build import Build
from h2h_advisor.analysis.outlook import WeekContext, analyze_week, matchup_win_prob
from h2h_advisor.analysis.projection import lineup_by_day
from h2h_advisor.analysis.sits import _sit, plan_sits
from h2h_advisor.analysis.streamers import PLAN_MIN_GAIN_CATS
from h2h_advisor.models import NINE_CAT, Category, LeagueSettings, Matchup, Player, RosterEntry, StatLine

C = Category
WEEK_START, WEEK_END = date(2026, 11, 23), date(2026, 11, 29)
TODAY = date(2026, 11, 28)  # Sat: Sat and Sun left
DAYS = [TODAY, TODAY + timedelta(days=1)]

GUARD = StatLine(fgm=6, fga=13, ftm=3, fta=3.5, tpm=3, pts=18, reb=4, ast=7, stl=1.8, blk=0.3, to=1.5)
OPP_GUARD = StatLine(fgm=6, fga=13, ftm=3, fta=3.5, tpm=1, pts=16, reb=4, ast=3, stl=0.8, blk=0.3, to=2.0)
# a big who gives turnovers and little else in the categories still in play
BIG = StatLine(fgm=6, fga=11, ftm=2, fta=4, tpm=0, pts=14, reb=10, ast=0.5, stl=0.3, blk=1.0, to=3.5)
OPP_BIG = StatLine(fgm=7, fga=12, ftm=2, fta=3, tpm=0, pts=16, reb=12, ast=1.0, stl=0.5, blk=2.0, to=2.5)

# Me: far behind in FG%, FT%, PTS, REB, BLK; far ahead in TPM, AST, STL; TO one behind.
MY_NOW = StatLine(fgm=150, fga=380, ftm=60, fta=95, tpm=60, pts=420, reb=150, ast=64, stl=22.4, blk=10, to=55)
OPP_NOW = StatLine(fgm=190, fga=370, ftm=80, fta=95, tpm=25, pts=520, reb=230, ast=70, stl=18, blk=30, to=54)


def player(key: str, team: str, positions: tuple[str, ...]) -> Player:
    return Player(key, key, team, positions, None)


BIG_PLAYER = player("B", "CCC", ("C",))


def ctx(*, my_now=MY_NOW, per_game=None, scoring_type="categories", bench=(), lineup_effective="today"):
    my = [
        RosterEntry(player("G1", "AAA", ("PG",)), "G"),
        RosterEntry(player("G2", "BBB", ("SG",)), "G"),
        RosterEntry(BIG_PLAYER, "C"),
        *bench,
    ]
    opp = [
        RosterEntry(player("OG1", "DDD", ("PG",)), "G"),
        RosterEntry(player("OG2", "EEE", ("SG",)), "G"),
        RosterEntry(player("OB", "FFF", ("C",)), "C"),
    ]
    teams = frozenset({"AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG"})
    settings = LeagueSettings(
        league_id="L1",
        name="League",
        categories=NINE_CAT,
        roster_slots={"G": 2, "C": 1, "BN": 2, "IL": 1},
        max_adds_per_week=4,
        week_start=WEEK_START,
        week_end=WEEK_END,
        current_week=5,
        lineup_effective=lineup_effective,
        scoring_type=scoring_type,
    )
    pg = {"G1": GUARD, "G2": GUARD, "B": BIG, "OG1": OPP_GUARD, "OG2": OPP_GUARD, "OB": OPP_BIG} | (per_game or {})
    values = {k: 1.0 for k in pg} | {"B2": 0.5}
    return WeekContext(
        settings=settings,
        matchup=Matchup("L1", 5, "T2", "Opp", my_now, OPP_NOW, 0),
        my_roster=my,
        opp_roster=opp,
        per_game=pg,
        values=values,
        ros_values={},
        schedule={d: teams for d in DAYS},
        today=TODAY,
    )


def win(c: WeekContext, cat: Category) -> float:
    return next(o.win_prob for o in analyze_week(c).categories if o.category is cat)


def test_sits_the_turnover_big_on_both_days_when_the_counting_categories_are_won():
    plan, reason = plan_sits(ctx(), Build())

    assert reason is None and plan is not None
    assert [(s.on, s.player.key, s.slot) for s in plan.moves] == [(DAYS[0], "B", "C"), (DAYS[1], "B", "C")]
    # By hand: TO me 55 + 2 * (1.5 + 1.5) = 61, opponent 54 + 2 * (2 + 2 + 2.5) = 67. Variance
    # 1.3^2 / 1.8 per unit of mean over 19 turnovers to come (6 mine, 13 theirs): sd 4.22, so
    # P(win TO) = Phi(6 / 4.22) = 0.922, from 0.42 with the big playing.
    assert round(win(ctx(), C.TO), 2) == 0.42
    after = win(_sit(_sit(ctx(), BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1]), C.TO)
    assert round(after, 3) == 0.922
    assert plan.expected_cats_won - plan.base_expected_cats > 0.45
    assert sum(s.per_cat_delta[C.TO] for s in plan.moves) == after - win(ctx(), C.TO)


def test_no_sits_when_turnovers_are_already_won():
    plan, reason = plan_sits(ctx(my_now=StatLine(**{**vars(MY_NOW), "to": 30})), Build())

    assert plan is None
    assert reason is not None and "clears the bar" in reason


def test_no_sit_that_costs_a_swing_category_more_than_turnovers_gain():
    # The big is the playmaker now: AST and STL are coin flips he decides.
    playmaker = StatLine(**{**vars(BIG), "ast": 6.0, "stl": 1.5})
    close = StatLine(**{**vars(MY_NOW), "ast": 45, "stl": 12.5})
    c = ctx(my_now=close, per_game={"B": playmaker})
    assert 0.4 < win(c, C.AST) < 0.7 and 0.4 < win(c, C.STL) < 0.7

    plan, _ = plan_sits(c, Build())

    assert plan is None or all(s.player.key != "B" for s in plan.moves)


def test_no_sit_for_a_punted_category_under_half():
    plan, reason = plan_sits(ctx(), Build(punt=frozenset({C.TO})))

    assert plan is None and reason is not None


def test_no_sit_below_the_bar_in_a_categories_league():
    # The big gives 0.6 turnovers a game: both sits are worth ~0.018 categories, over the
    # one-win bar (0.01) but under the categories bar (0.05).
    low = ctx(per_game={"B": StatLine(**{**vars(BIG), "to": 0.6})})
    with_both = _sit(_sit(low, BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1])
    assert 0.01 < analyze_week(with_both).expected_cats_won - analyze_week(low).expected_cats_won < 0.05

    plan, _ = plan_sits(low, Build())

    assert plan is None


def test_a_punted_category_at_exactly_half_is_conceded():
    # TO projected 67-67: a coin flip, punted, so no credit and no sit for it.
    tied = ctx(my_now=StatLine(**{**vars(MY_NOW), "to": 54}))
    assert win(tied, C.TO) == 0.5

    assert plan_sits(tied, Build(punt=frozenset({C.TO})))[0] is None
    assert plan_sits(tied, Build())[0] is not None


def test_a_bench_player_takes_the_open_slot_and_is_sat_in_turn():
    # The backup gives turnovers too: once he slides into C, he is benched as well.
    backup = RosterEntry(player("B2", "GGG", ("C",)), "BN")
    c = ctx(bench=[backup], per_game={"B2": StatLine(fgm=2, fga=4, pts=5, reb=5, blk=0.5, to=1.5)})

    sat = _sit(c, BIG_PLAYER, DAYS[0])
    lineups = lineup_by_day(sat.my_roster, sat.per_game, sat.values, sat.schedule, DAYS, sat.settings.roster_slots,
                            active_days=sat.active_days)  # fmt: skip
    assert lineups[DAYS[0]]["B2"] == "C" and "B" not in lineups[DAYS[0]]

    plan, _ = plan_sits(c, Build())

    assert plan is not None
    assert [(s.on, s.player.key, s.slot) for s in plan.moves] == [
        (DAYS[0], "B", "C"), (DAYS[0], "B2", "C"), (DAYS[1], "B", "C"), (DAYS[1], "B2", "C"),
    ]  # fmt: skip
    assert plan.starts == {}


def test_the_plan_names_who_starts_in_the_open_slot_and_stops_within_the_spare_gain():
    # The backup's 0.2 turnovers a game: benching him too still adds a little TO, but less
    # than the spare gain, so the plan stops at the big and says the backup starts for him.
    backup = RosterEntry(player("B2", "GGG", ("C",)), "BN")
    c = ctx(bench=[backup], per_game={"B2": StatLine(fgm=2, fga=4, pts=5, reb=5, blk=0.5, to=0.2)})
    both = _sit(_sit(c, BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1])
    b2 = backup.player
    extra = analyze_week(_sit(_sit(both, b2, DAYS[0]), b2, DAYS[1])).expected_cats_won
    assert 0 < extra - analyze_week(both).expected_cats_won < 0.02

    plan, _ = plan_sits(c, Build())

    assert plan is not None
    assert [(s.on, s.player.key) for s in plan.moves] == [(DAYS[0], "B"), (DAYS[1], "B")]
    assert plan.starts == {DAYS[0]: [b2], DAYS[1]: [b2]}


def test_one_win_league_never_gives_away_a_punted_category_it_is_winning():
    # PTS is punted for the season but won this week (~90%), and a scorer big gives both the
    # points and the turnovers: benching him trades PTS for TO, a worse week.
    scorer = StatLine(fgm=11, fga=20, ftm=6, fta=8, tpm=0, pts=28, reb=10, ast=0.5, stl=0.3, blk=1.0, to=2.6)
    now = StatLine(**{**vars(MY_NOW), "ftm": 88, "pts": 522, "to": 61})
    c = ctx(my_now=now, per_game={"B": scorer}, scoring_type="one_win")
    assert win(c, C.PTS) > 0.85 and win(c, C.TO) < 0.2

    plan, _ = plan_sits(c, Build(punt=frozenset({C.PTS})))

    assert plan is None


def test_one_win_league_never_plans_sits_that_lower_the_real_chance():
    # REB punted and level (conceded, held at 50%), TO four behind, the big gives both: benching
    # him on both days earns a held gain (TO up, the sunk REB not counted), but REB falls to 2%
    # and the real chance with it, from 46% to 35%.
    now = StatLine(**{**vars(MY_NOW), "ftm": 88, "reb": 234, "to": 62})
    c = ctx(my_now=now, scoring_type="one_win")
    assert win(c, C.REB) == 0.5
    both = _sit(_sit(c, BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1])
    raw, raw_both = analyze_week(c).matchup_win_prob, analyze_week(both).matchup_win_prob
    assert round(raw, 2) == 0.46 and round(raw_both, 2) == 0.35

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is None
    assert reason is not None and "real chance" in reason
    # unpunted, REB counts in full: no sit pays either, and the reason is the bar
    plan, reason = plan_sits(c, Build())
    assert plan is None and reason is not None and "clears the bar" in reason


def test_one_win_sits_go_around_the_start_that_sinks_a_conceded_punt():
    # REB punted and level, the big gives REB and TO, G2 a turnover guard: on the held score
    # benching the big pays most, but every plan with him lowers the real chance (main: 25% to
    # 16%). Benching only the guard on both days lifts it to 31%, and that is the plan.
    now = StatLine(**{**vars(MY_NOW), "ftm": 88, "reb": 238, "to": 56})
    g2 = StatLine(fgm=4, fga=10, ftm=2, fta=2.5, tpm=1, pts=11, reb=2, ast=2, stl=0.5, blk=0.2, to=4.5)
    c = ctx(my_now=now, per_game={"G2": g2}, scoring_type="one_win")
    assert win(c, C.REB) == 0.5

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is not None, reason
    assert {s.player.key for s in plan.moves} == {"G2"}
    assert round(plan.base_win_prob, 2) == 0.25 and round(plan.matchup_win_prob, 2) == 0.31

    # each sit's gain is still on the held score (REB at its base 50%), not the raw chance it was ranked by
    def held(a):
        return matchup_win_prob([0.5 if o.category is C.REB else o.win_prob for o in a.categories])

    g2p = plan.moves[0].player
    after = analyze_week(_sit(_sit(c, g2p, DAYS[0]), g2p, DAYS[1]))
    assert abs(sum(s.gain for s in plan.moves) - (held(after) - held(analyze_week(c)))) < 1e-9
    assert abs(sum(s.gain for s in plan.moves) - (plan.matchup_win_prob - plan.base_win_prob)) > 0.005


def test_the_real_chance_reason_counts_plans_from_the_held_run_too():
    # Benching the big (REB conceded) pays on the held score but lowers the real chance, and the
    # raw-ranked run finds nothing over the bar: the reason is the real chance, not the bar.
    now = StatLine(**{**vars(MY_NOW), "fgm": 111.8, "ftm": 83.8, "tpm": 85.6, "reb": 223.7, "ast": 43.4,
                      "stl": 32.2, "to": 77.3, "blk": 8.1, "pts": 376.2})  # fmt: skip
    big = StatLine(**{**vars(BIG), "reb": 11.0, "ast": 0.5, "stl": 0.4, "to": 2.4, "tpm": 0.0, "blk": 1.4})
    g2 = StatLine(**{**vars(GUARD), "reb": 3.0, "ast": 8.1, "stl": 1.65, "to": 1.15, "tpm": 4.2})
    b2 = StatLine(fgm=3, fga=7, ftm=1, fta=2, tpm=0, pts=7, reb=1.55, ast=1.64, stl=0.4, blk=0.6, to=0.81)
    bench = (RosterEntry(player("B2", "GGG", ("C",)), "BN"),)
    c = ctx(my_now=now, per_game={"B": big, "G2": g2, "B2": b2}, bench=bench, scoring_type="one_win")

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is None
    assert reason is not None and "real chance" in reason


def test_a_categories_league_never_plans_sits_that_lower_the_real_expected_categories():
    # #165: REB punted and level (conceded, so not scored), TO well behind, the big gives both.
    # Benching him on both days scores +0.09 categories (TO up, the sunk REB not counted), but
    # REB falls from 50% to 2% and the real expected categories with it, 4.38 to 3.98.
    now = StatLine(**{**vars(MY_NOW), "ftm": 88, "reb": 234, "to": 66})
    c = ctx(my_now=now)
    assert win(c, C.REB) == 0.5
    before, both = analyze_week(c), analyze_week(_sit(_sit(c, BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1]))
    held = sum(n.win_prob - o.win_prob for n, o in zip(both.categories, before.categories, strict=True)
               if n.category is not C.REB)  # fmt: skip
    assert held > PLAN_MIN_GAIN_CATS
    assert round(before.expected_cats_won, 2) == 4.38 and round(both.expected_cats_won, 2) == 3.98

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is None
    assert reason is not None and "expected categories" in reason
    # unpunted, REB counts in full: no sit pays either, and the reason is the bar
    plan, reason = plan_sits(c, Build())
    assert plan is None and reason is not None and "clears the bar" in reason


def test_categories_sits_go_around_the_start_that_sinks_a_conceded_punt():
    # REB punted and level, the big gives REB and TO, G2 a turnover guard: benching the big on
    # both days scores most (+0.42), but REB falls from 50% to 2% and the real expected
    # categories from 4.27 to 4.21. Benching only the guard on both days lifts them to 4.45.
    now = StatLine(**{**vars(MY_NOW), "ftm": 88, "reb": 238, "to": 50})
    g2 = StatLine(fgm=4, fga=10, ftm=2, fta=2.5, tpm=1, pts=11, reb=2, ast=2, stl=0.5, blk=0.2, to=4.5)
    c = ctx(my_now=now, per_game={"G2": g2})
    assert win(c, C.REB) == 0.5
    big_both = analyze_week(_sit(_sit(c, BIG_PLAYER, DAYS[0]), BIG_PLAYER, DAYS[1])).expected_cats_won
    assert round(big_both, 2) == 4.21

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is not None, reason
    assert [(s.on, s.player.key) for s in plan.moves] == [(DAYS[0], "G2"), (DAYS[1], "G2")]
    assert round(plan.base_expected_cats, 2) == 4.27 and round(plan.expected_cats_won, 2) == 4.45

    # each sit's gain is still on the scored categories (REB left out), not the real ones it was ranked by
    def scored(a):
        return sum(o.win_prob for o in a.categories if o.category is not C.REB)

    g2p = plan.moves[0].player
    after = analyze_week(_sit(_sit(c, g2p, DAYS[0]), g2p, DAYS[1]))
    assert abs(sum(s.gain for s in plan.moves) - (scored(after) - scored(analyze_week(c)))) < 1e-9
    assert abs(sum(s.gain for s in plan.moves) - (plan.expected_cats_won - plan.base_expected_cats)) > 0.1


@pytest.mark.parametrize("reb", [226, 230, 234])
@pytest.mark.parametrize("to", [50, 62, 66])
def test_no_categories_sit_plan_ends_below_its_base_expected_categories(reb, to):
    # The #165 grid: REB punted around level, TO from ahead to well behind. Before the fix
    # eight of these nine planned benching the big for a loss in the real expected categories.
    c = ctx(my_now=StatLine(**{**vars(MY_NOW), "ftm": 88, "reb": reb, "to": to}))

    plan, _ = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is None or round(plan.expected_cats_won - plan.base_expected_cats, 9) >= 0


def _line(fgm, fga, ftm, fta, tpm, pts, reb, ast, stl, blk, to):
    return StatLine(fgm=fgm, fga=fga, ftm=ftm, fta=fta, tpm=tpm, pts=pts, reb=reb, ast=ast, stl=stl, blk=blk, to=to)


def test_the_plan_is_never_a_prefix_below_the_real_chance_though_within_the_spare_gain():
    # FT% punted: the held run's first prefixes lower the real chance yet sit within the spare
    # gain of its best kept one. The plan is never one of them.
    now = _line(140.45, 380, 76.88, 95, 95.09, 325.33, 173.63, 79.83, 21.88, 9.13, 52.42)
    per_game = {
        "B": _line(5.94, 11, 3.17, 4, 0.0, 19.86, 10.76, 0.44, 0.30, 0.58, 2.86),
        "G2": _line(9.35, 13, 2.63, 3.5, 2.19, 30.02, 4.56, 4.39, 2.79, 0.19, 1.57),
        "G1": _line(5.65, 13, 2.49, 3.5, 2.54, 17.54, 3.78, 6.95, 1.92, 0.31, 1.73),
        "B2": _line(3, 7, 1.10, 2, 1.36, 7, 1.81, 2.39, 0.4, 0.6, 1.0),
    }
    bench = (RosterEntry(player("B2", "GGG", ("C",)), "BN"),)
    c = ctx(my_now=now, per_game=per_game, bench=bench, scoring_type="one_win")

    plan, reason = plan_sits(c, Build(punt=frozenset({C.FT_PCT})))

    assert plan is not None, reason
    assert plan.matchup_win_prob >= plan.base_win_prob


def test_the_shortest_plan_within_the_spare_gain_comes_from_either_run():
    # FG% punted: the held run's best kept plan is seven sits (every starter on Saturday); the
    # raw-ranked run has two (the guard, both days) within the spare gain and a far higher real
    # chance. The plan is the shorter one; the held run's first prefix lowers the real chance.
    now = _line(196.64, 380, 90.25, 95, 74.83, 234.25, 114.16, 90.40, 11.72, 8.98, 46.99)
    per_game = {
        "B": _line(7.92, 11, 2.25, 4, 0.0, 12.52, 12.90, 0.45, 0.19, 1.62, 3.70),
        "G2": _line(4.72, 13, 3.33, 3.5, 4.06, 12.76, 5.53, 4.29, 0.98, 0.32, 1.72),
        "G1": _line(5.06, 13, 2.78, 3.5, 2.78, 20.95, 3.38, 6.69, 1.85, 0.25, 1.61),
        "B2": _line(3, 7, 0.90, 2, 1.44, 7, 4.98, 1.86, 0.4, 0.6, 2.36),
    }
    bench = (RosterEntry(player("B2", "GGG", ("C",)), "BN"),)
    c = ctx(my_now=now, per_game=per_game, bench=bench, scoring_type="one_win")

    plan, reason = plan_sits(c, Build(punt=frozenset({C.FG_PCT})))

    assert plan is not None, reason
    assert [(s.on, s.player.key) for s in plan.moves] == [(DAYS[0], "G2"), (DAYS[1], "G2")]
    assert round(plan.base_win_prob, 2) == 0.47 and plan.matchup_win_prob > 0.7


def test_a_length_tie_between_the_runs_takes_the_plan_with_the_higher_total():
    # AST punted: both runs reach the bar in four sits. The raw-ranked run's four have the
    # higher held total and a real chance of 8%; the held run's take it only from 2.2% to 2.5%.
    now = _line(111.95, 380, 33.58, 95, 37.71, 596.88, 196.82, 54.21, 17.99, 5.16, 63.99)
    per_game = {
        "G1": _line(5.17, 13, 3.32, 3.5, 2.7, 16.01, 4.07, 7.03, 1.87, 0.25, 1.34),
        "G2": _line(3.52, 13, 2.06, 3.5, 4.96, 23.32, 6.54, 6.59, 0.99, 0.46, 1.23),
        "B": _line(8.69, 11, 3.0, 4, 0.0, 12.71, 15.13, 0.8, 0.2, 1.44, 3.72),
        "B2": _line(3, 7, 1.19, 2, 1.22, 7, 7.92, 0.83, 0.4, 0.6, 0.75),
    }
    bench = (RosterEntry(player("B2", "GGG", ("C",)), "BN"),)
    c = ctx(my_now=now, per_game=per_game, bench=bench, scoring_type="one_win")

    plan, reason = plan_sits(c, Build(punt=frozenset({C.AST})))

    assert plan is not None, reason
    assert len(plan.moves) == 4 and plan.matchup_win_prob > 0.07


def test_one_win_sits_are_judged_on_the_whole_plan_not_each_sit():
    # A one-win valley: the first sit (the big, Saturday) lowers the real chance, the sits
    # after it lift it well past the base. The plan is kept whole, as sits pay only together.
    now = StatLine(**{**vars(MY_NOW), "fgm": 160.3, "ftm": 88, "tpm": 40.8, "reb": 220.6, "ast": 63.5,
                      "stl": 19.0, "to": 61.3})  # fmt: skip
    big = StatLine(**{**vars(BIG), "tpm": 1.9, "reb": 10.6, "ast": 6.0, "stl": 0.45, "to": 3.9})
    g2 = StatLine(**{**vars(GUARD), "tpm": 3.2, "ast": 7.6, "stl": 2.05, "to": 2.3})
    b2 = StatLine(fgm=3, fga=7, ftm=1, fta=2, tpm=0, pts=7, reb=3.9, ast=1.8, stl=0.4, blk=0.6, to=0.45)
    bench = (RosterEntry(player("B2", "GGG", ("C",)), "BN"),)
    c = ctx(my_now=now, per_game={"B": big, "G2": g2, "B2": b2}, bench=bench, scoring_type="one_win")
    base = analyze_week(c).matchup_win_prob
    assert analyze_week(_sit(c, BIG_PLAYER, DAYS[0])).matchup_win_prob < base

    plan, reason = plan_sits(c, Build(punt=frozenset({C.REB})))

    assert plan is not None, reason
    assert (DAYS[0], "B") in {(s.on, s.player.key) for s in plan.moves}
    assert plan.matchup_win_prob - plan.base_win_prob > 0.1


def test_the_greedy_crosses_a_valley_deeper_than_the_bar():
    # TO far behind and AST a swing: the best single sit (the big, Saturday) loses more than
    # the bar, because a few turnovers barely move a 2% TO; the sits after it swing TO and pay.
    passer = StatLine(**{**vars(BIG), "ast": 4.0, "stl": 0.3, "to": 4.5})
    c = ctx(my_now=StatLine(**{**vars(MY_NOW), "to": 62, "ast": 45}), per_game={"B": passer})
    base = analyze_week(c).expected_cats_won
    starters = [e.player for e in c.my_roster]
    best_single = max(analyze_week(_sit(c, p, d)).expected_cats_won - base for p in starters for d in DAYS)
    assert best_single < -PLAN_MIN_GAIN_CATS

    plan, _ = plan_sits(c, Build())

    assert plan is not None
    assert (DAYS[0], "B") in {(s.on, s.player.key) for s in plan.moves}
    assert plan.expected_cats_won - plan.base_expected_cats > 0.2


def test_a_sit_that_an_equal_bench_player_fills_changes_nothing_and_is_not_listed():
    # The backup is the big's twin: benching the big alone moves nothing.
    twin = RosterEntry(player("B2", "GGG", ("C",)), "BN")
    c = ctx(bench=[twin], per_game={"B2": BIG})
    assert analyze_week(_sit(c, BIG_PLAYER, DAYS[0])).expected_cats_won == analyze_week(c).expected_cats_won

    plan, _ = plan_sits(c, Build())

    assert plan is None or all(s.player.key not in {"B", "B2"} for s in plan.moves)


def test_one_win_league_sits_for_the_deciding_category():
    # FT% won too: four won, five lost; TO decides the week.
    c = ctx(my_now=StatLine(**{**vars(MY_NOW), "ftm": 88}), scoring_type="one_win")

    plan, _ = plan_sits(c, Build())

    assert plan is not None and plan.objective == "one_win"
    assert plan.matchup_win_prob - plan.base_win_prob > 0.3


def test_no_sit_today_when_lineup_changes_take_effect_tomorrow():
    plan, _ = plan_sits(ctx(lineup_effective="tomorrow"), Build())

    assert plan is not None and [s.on for s in plan.moves] == [DAYS[1]]
    # the bench move for Sunday is made on Saturday: made on Sunday it counts from Monday
    assert [s.make_on for s in plan.moves] == [DAYS[0]]


def test_a_sit_is_made_on_its_day_when_lineup_changes_take_effect_today():
    plan, _ = plan_sits(ctx(), Build())

    assert plan is not None and [s.make_on for s in plan.moves] == [s.on for s in plan.moves]


def test_no_sit_when_nobody_starts():
    c = ctx()
    idle = WeekContext(**{**vars(c), "schedule": {d: frozenset() for d in DAYS}})

    assert plan_sits(idle, Build())[0] is None
