"""1-for-1 trade proposals (spec #30): the acceptance examples, recomputed by hand from
the synthetic numbers below. BBM values are per-game category values; a player's
value is the mean of his nine, as on BBM."""

import pytest

from h2h_advisor.analysis.trades import (
    ANY_POSITION,
    BUY_LOW,
    SELL_HIGH,
    Available,
    Candidate,
    build_value,
    find_trades,
    infer_punts,
    replacement,
    replacement_levels,
    same_band,
    team_profiles,
)
from h2h_advisor.models import NINE_CAT, AnalystTag, Category, Player

C = Category
ME = "1"


def cand(
    name: str,
    team: str,
    rank: int,
    cats: dict[Category, float],
    *,
    tags: tuple[str, ...] = (),
    games: float | None = 40,
    status: str | None = None,
    value: float | None = None,
    positions: tuple[str, ...] = ("PG",),
) -> Candidate:
    full = {c: cats.get(c, 0.0) for c in NINE_CAT}
    return Candidate(
        player=Player(f"{name.lower()}|NBA", name, "NBA", positions),
        team_id=team,
        team_name=f"Team {team}",
        rank=rank,
        value=value if value is not None else sum(full.values()) / 9,
        cats=full,
        games=games,
        status=status,
        tags=tuple(AnalystTag("Josh", t, f"{t} note (1.0d)") for t in tags),
    )


# My rank-40 center: value all in BLK and REB (value 4.5 / 9 = 0.5).
BIG = {C.BLK: 2.0, C.REB: 2.0, C.FG_PCT: 0.5}
# Their rank-42 guard: value in AST, STL, TPM, FT%, PTS (also 0.5).
GUARD = {C.AST: 1.5, C.STL: 1.0, C.TPM: 1.0, C.FT_PCT: 0.8, C.PTS: 0.2}
PUNT_BIG = frozenset({C.BLK, C.REB})


def filler(team: str, n: int, **cats: float) -> list[Candidate]:
    """Far-off-band players that only shape a team's category profile."""
    return [
        cand(f"Filler {team}{i}", team, 300 + 10 * int(team) + i, {C[k]: v for k, v in cats.items()}) for i in range(n)
    ]


def league(*extra: Candidate) -> list[Candidate]:
    """Four teams with neutral profiles, plus the given players."""
    return [*extra, *(p for t in ("1", "2", "3", "4") for p in filler(t, 2))]


def test_same_band_is_rank_and_value():
    a = cand("A", ME, 10, {}, value=0.9)
    assert same_band(a, cand("B", "2", 18, {}, value=0.85))  # 10 + max(8, 2)
    assert not same_band(a, cand("B", "2", 19, {}, value=0.85))
    assert same_band(cand("A", ME, 60, {}, value=0.4), cand("B", "2", 72, {}, value=0.3))  # 20% of 60
    assert not same_band(cand("A", ME, 60, {}, value=0.4), cand("B", "2", 73, {}, value=0.4))
    assert not same_band(a, cand("B", "2", 12, {}, value=0.7))  # value gap 0.2 > 0.15


def test_a_star_for_a_bench_player_is_never_proposed():
    """Example 1, the Doncic-for-Stewart class, whichever side gains."""
    star = cand("Star", "2", 3, {C.PTS: 4.0, C.AST: 4.0, C.TPM: 3.0}, value=1.2)
    bench = cand("Bench", ME, 80, {C.REB: 2.0, C.BLK: 1.0}, value=0.3)
    mine_star = cand("My Star", ME, 4, {C.REB: 6.0, C.BLK: 5.0}, value=1.2)
    their_bench = cand("Their Bench", "2", 81, {C.AST: 3.0}, value=0.3)
    found = find_trades(league(star, bench, mine_star, their_bench), ME, PUNT_BIG)
    pairs = {(p.give.player.name, p.get.player.name) for p in found}
    assert ("Bench", "Star") not in pairs
    assert ("My Star", "Their Bench") not in pairs


def test_a_punt_heavy_big_for_a_similar_guard_in_my_categories():
    """Example 2: punting BLK and REB, my #40 center for their #42 guard."""
    big, guard = cand("Big", ME, 40, BIG), cand("Guard", "2", 42, GUARD)
    (p,) = find_trades(league(big, guard), ME, PUNT_BIG)
    assert (p.give.player.name, p.get.player.name, p.team_name) == ("Big", "Guard", "Team 2")
    # Mine without BLK and REB, over seven: guard 4.5 / 7, big 0.5 / 7.
    assert p.my_gain == pytest.approx(round(4.0 / 7, 3))
    assert p.my_per_cat_delta[C.AST] == 1.5 and p.my_per_cat_delta[C.BLK] == -2.0
    assert p.their_per_cat_delta[C.BLK] == 2.0


def test_no_proposal_below_the_minimum_gain():
    a, b = cand("Mine", ME, 40, {C.PTS: 1.0}), cand("Theirs", "2", 41, {C.PTS: 1.0, C.AST: 0.1})
    assert find_trades(league(a, b), ME, frozenset()) == []  # gain 0.1 / 9 = 0.011


def test_sending_my_sell_high_ranks_first_and_carries_the_note():
    """Example 3: two equal trades; the one selling high comes first."""
    plain = cand("Plain Big", ME, 40, BIG)
    hot = cand("Hot Big", ME, 41, BIG, tags=(SELL_HIGH,))
    guard = cand("Guard", "2", 42, GUARD)
    found = find_trades(league(plain, hot, guard), ME, PUNT_BIG)
    assert [p.give.player.name for p in found] == ["Hot Big", "Plain Big"]
    first = found[0]
    assert first.tag_reasons == (f"sells high on Hot Big (BBM: {SELL_HIGH})",)
    assert first.give.tags[0].note == "Sell High note (1.0d)"
    assert first.score > found[1].score


def test_receiving_their_buy_low_ranks_up_with_bbms_size_suffix_too():
    big = cand("Big", ME, 40, BIG)
    plain, cheap = cand("Guard", "2", 42, GUARD), cand("Cheap Guard", "3", 43, GUARD, tags=(f"{BUY_LOW} 12 teams",))
    found = find_trades(league(big, plain, cheap), ME, PUNT_BIG)
    assert found[0].get.player.name == "Cheap Guard"
    assert found[0].tag_reasons == (f"buys low on Cheap Guard (BBM: {BUY_LOW})",)


def test_never_sell_my_buy_low_or_buy_their_sell_high():
    """Example 4."""
    mine_low = cand("My Buy Low", ME, 40, BIG, tags=(BUY_LOW,))
    guard = cand("Guard", "2", 42, GUARD)
    assert find_trades(league(mine_low, guard), ME, PUNT_BIG) == []
    big = cand("Big", ME, 40, BIG)
    their_high = cand("Their Sell High", "2", 42, GUARD, tags=(SELL_HIGH,))
    assert find_trades(league(big, their_high), ME, PUNT_BIG) == []


def test_protected_players_are_never_offered():
    """Example 5: never_drop and keep notes arrive as protected keys."""
    big, guard = cand("Big", ME, 40, BIG), cand("Guard", "2", 42, GUARD)
    assert find_trades(league(big, guard), ME, PUNT_BIG, frozenset({big.player.key})) == []


def test_a_player_with_no_games_left_is_never_received_and_injuries_are_flagged():
    big = cand("Big", ME, 40, BIG, status="GTD")
    gone, hurt = cand("Gone", "2", 42, GUARD, games=0), cand("Hurt", "3", 43, GUARD, status="INJ")
    (p,) = find_trades(league(big, gone, hurt), ME, PUNT_BIG)
    assert p.get.player.name == "Hurt"
    assert p.flags == ("Big: injury status GTD", "Hurt: injury status INJ")


def test_works_for_both_ranks_above_an_equal_gain_works_for_me():
    """Example 6: team 3 punts AST and STL, so my big for their guard helps them."""
    big = cand("Big", ME, 40, BIG)
    guard2, guard3 = cand("Guard Two", "2", 42, GUARD), cand("Guard Three", "3", 42, GUARD)
    players = [big, guard2, guard3, *(p for t in ("1", "2", "4", "5") for p in filler(t, 2))]
    players += filler("3", 2, AST=-3.0, STL=-3.0)
    found = find_trades(players, ME, PUNT_BIG)
    assert [(p.get.player.name, p.fit) for p in found] == [
        ("Guard Three", "works_for_both"),
        ("Guard Two", "works_for_me"),
    ]
    # Team 3: AST and STL far below the mean, and tied last in BLK and REB (mean 0.4, from
    # my big): the three furthest below are AST, STL, then BLK (tied with REB, by name).
    assert found[0].their_punt == frozenset({C.AST, C.STL, C.BLK})
    # Theirs over the six left: big (2.0 REB + 0.5 FG) / 6, guard (1.0 + 0.8 + 0.2) / 6.
    assert found[0].their_gain == pytest.approx(round(0.5 / 6, 3))
    # Team 2: last in BLK, REB and FG_PCT, so my big is worth nothing to it: -4.5 / 6.
    assert found[1].their_punt == frozenset({C.BLK, C.REB, C.FG_PCT})
    assert found[1].their_gain == pytest.approx(round(-4.5 / 6, 3))
    assert found[0].my_gain == found[1].my_gain


def test_give_and_team_filters():
    big, other = cand("Big", ME, 40, BIG), cand("Other Big", ME, 41, BIG)
    guard2, guard3 = cand("Guard Two", "2", 42, GUARD), cand("Guard Three", "3", 43, GUARD)
    players = league(big, other, guard2, guard3)
    assert {p.give.player.name for p in find_trades(players, ME, PUNT_BIG, give=big.player.key)} == {"Big"}
    assert {p.get.player.name for p in find_trades(players, ME, PUNT_BIG, team="3")} == {"Guard Three"}


def test_one_player_sent_fills_at_most_two_places_unless_asked_for():
    big = cand("Big", ME, 40, BIG)
    guards = [cand(f"Guard {t}", t, 42, GUARD) for t in ("2", "3", "4")]
    players = league(big, *guards)
    assert len(find_trades(players, ME, PUNT_BIG)) == 2
    assert len(find_trades(players, ME, PUNT_BIG, give=big.player.key)) == 3
    assert len(find_trades(players, ME, PUNT_BIG, give=big.player.key, max_results=1)) == 1


def test_build_value_over_kept_categories_or_all_nine_when_everything_is_punted():
    assert build_value(BIG, PUNT_BIG) == pytest.approx(0.5 / 7)
    assert build_value(BIG, frozenset(NINE_CAT)) == pytest.approx(4.5 / 9)


def test_punts_need_enough_teams_and_a_clear_gap():
    two = team_profiles([cand("A", "1", 1, {C.AST: -5.0}), cand("B", "2", 2, {})])
    assert infer_punts(two) == {"1": frozenset(), "2": frozenset()}
    flat = team_profiles([cand(str(t), str(t), t, {C.PTS: 1.0}) for t in range(1, 6)])
    assert all(p == frozenset() for p in infer_punts(flat).values())
    # Team 1 is last in four categories (against teams spread -1.5 .. 1.5 in each): only
    # the three furthest below the mean count. Teams above the mean punt nothing.
    skewed = [cand("A", "1", 1, {C.AST: -4.0, C.STL: -3.0, C.TPM: -2.0, C.PTS: -1.5})]
    skewed += [cand(str(t), str(t), t, dict.fromkeys(NINE_CAT, (t - 5) * 0.5)) for t in range(2, 9)]
    punts = infer_punts(team_profiles(skewed))
    assert punts["1"] == frozenset({C.AST, C.STL, C.TPM})
    assert all(punts[str(t)] == frozenset() for t in range(5, 9))


# -- tuned on the live check: what a manager would laugh off -------------------------


def test_same_band_needs_comparable_games_left():
    a = cand("A", ME, 60, {}, value=0.2, games=22)
    assert not same_band(a, cand("B", "2", 62, {}, value=0.2, games=55))  # 22 < 0.75 * 55
    assert same_band(cand("A", ME, 60, {}, value=0.2, games=42), cand("B", "2", 62, {}, value=0.2, games=55))
    assert same_band(cand("A", ME, 60, {}, value=0.2, games=None), cand("B", "2", 62, {}, value=0.2))
    assert same_band(cand("A", ME, 60, {}, value=0.2, games=0), cand("B", "2", 62, {}, value=0.2, games=0))


def test_waiver_level_players_are_never_traded():
    big, guard = cand("Big", ME, 40, BIG), cand("Guard", "2", 42, GUARD)
    assert find_trades(league(big, guard), ME, PUNT_BIG, waiver_rank=41) == []
    assert len(find_trades(league(big, guard), ME, PUNT_BIG, waiver_rank=42)) == 1


def test_never_send_a_must_add_or_receive_a_droppable_player():
    rising = cand("Rising Big", ME, 40, BIG, tags=("Must Add",))
    guard = cand("Guard", "2", 42, GUARD)
    assert find_trades(league(rising, guard), ME, PUNT_BIG) == []
    big = cand("Big", ME, 40, BIG)
    dud = cand("Dud Guard", "2", 42, GUARD, tags=("Droppable 12 teams",))
    assert find_trades(league(big, dud), ME, PUNT_BIG) == []


def test_an_offer_that_hurts_them_sinks_below_a_smaller_one_that_helps_them():
    """Team 2 punts AST and STL (gets nothing from my guard-ish return); team 3 punts BLK
    and REB, so taking my big costs them more than the guard they give."""
    big = cand("Big", ME, 40, BIG)
    helps = cand("Small Gain", "2", 42, {C.AST: 1.0, C.STL: 0.6, C.FG_PCT: 0.5, C.BLK: 1.2, C.REB: 1.2})
    hurts = cand("Big Gain", "3", 42, GUARD)
    players = [big, helps, hurts, *(p for t in ("1", "4", "5", "6") for p in filler(t, 2))]
    players += filler("2", 2, AST=-3.0, STL=-3.0) + filler("3", 2, BLK=-3.0, REB=-3.0)
    found = find_trades(players, ME, PUNT_BIG)
    assert [p.get.player.name for p in found] == ["Small Gain", "Big Gain"]
    assert found[1].my_gain > found[0].my_gain
    assert found[1].their_gain < 0 < found[0].their_gain


def test_one_player_received_fills_at_most_two_places():
    guard = cand("Guard", "2", 42, GUARD)
    bigs = [cand(f"Big {i}", ME, 40 + i, BIG) for i in range(3)]
    found = find_trades(league(guard, *bigs), ME, PUNT_BIG)
    assert [p.get.player.name for p in found] == ["Guard", "Guard"]


@pytest.mark.parametrize(
    ("teams", "punting"),
    [
        (12, {"1", "2", "3"}),  # a quarter is 3
        (10, {"1", "2", "3"}),  # a quarter of 10 is 2.5, rounded up to 3
        (5, {"1", "2"}),  # 1.25, rounded up to 2
    ],
)
def test_a_tight_league_still_names_its_bottom_quarter_rounded_up(teams, punting):
    # Teams 0.1 apart in AST: the bottom quarter, rounded up, punts it (all below the mean).
    tight = team_profiles([cand(str(t), str(t), t, {C.AST: t * 0.1}) for t in range(1, teams + 1)])
    assert {t for t, p in infer_punts(tight).items() if C.AST in p} == punting


def test_my_waiver_level_player_is_never_sent():
    big, guard = cand("Big", ME, 45, BIG), cand("Guard", "2", 42, GUARD)
    assert find_trades(league(big, guard), ME, PUNT_BIG, waiver_rank=44) == []
    assert len(find_trades(league(big, guard), ME, PUNT_BIG, waiver_rank=45)) == 1


def test_a_player_with_no_games_left_is_never_received_even_where_the_band_cannot_tell():
    big = cand("Big", ME, 40, BIG, games=None)  # unknown games: the band's games share passes
    assert same_band(big, cand("Gone", "2", 42, GUARD, games=0))
    assert find_trades(league(big, cand("Gone", "2", 42, GUARD, games=0)), ME, PUNT_BIG) == []


def test_every_works_for_both_offer_comes_before_any_works_for_me_one():
    """Spec #30: an offer that loses them something is listed below those that help them,
    however much it helps me, and survives a short list only after them."""
    big = cand("Big", ME, 40, BIG)
    small = cand("Small Help", "2", 42, {C.AST: 0.6, C.FG_PCT: 0.5, C.BLK: 1.7, C.REB: 1.7})
    large = cand("Large Gain", "3", 42, GUARD)
    players = [big, small, large, *(p for t in ("1", "4", "5", "6") for p in filler(t, 2))]
    players += filler("2", 2, AST=-3.0, STL=-3.0) + filler("3", 2, BLK=-3.0, REB=-3.0)
    found = find_trades(players, ME, PUNT_BIG)
    assert [(p.get.player.name, p.fit) for p in found] == [
        ("Small Help", "works_for_both"),
        ("Large Gain", "works_for_me"),
    ]
    assert found[1].score > found[0].score
    assert [p.get.player.name for p in find_trades(players, ME, PUNT_BIG, max_results=1)] == ["Small Help"]


# -- replacement level (spec #38): a player is worth what he adds over the waiver wire ---

# Punting AST, PTS and FT_PCT: a build value is the mean over the six categories left, so
# 6 * v in one of them is worth exactly v.
PUNT_GUARD_STATS = frozenset({C.AST, C.PTS, C.FT_PCT})


def fa(positions: tuple[str, ...], cat: Category, worth: float) -> Available:
    return Available(positions=positions, cats={cat: 6 * worth})


# Centers come cheap off waivers (3rd best 0.21), point guards don't (3rd best -0.40).
POOL = [
    *(fa(("C",), C.REB, v) for v in (0.37, 0.28, 0.21)),
    *(fa(("PG",), C.STL, v) for v in (-0.22, -0.35, -0.40)),
]


def test_a_scarce_guard_for_a_replaceable_center_is_not_proposed():
    """Example 1: raw gain +0.34, but against replacement (0.67-0.21) - (0.33+0.40) = -0.27."""
    guard = cand("My Guard", ME, 40, {C.STL: 6 * 0.33}, value=0.4)
    center = cand("Their Center", "2", 42, {C.REB: 6 * 0.67}, value=0.4, positions=("C",))
    assert find_trades(league(guard, center), ME, PUNT_GUARD_STATS, free_agents=POOL) == []
    # Example 3: without a free-agent pool, the raw gain still proposes it.
    (p,) = find_trades(league(guard, center), ME, PUNT_GUARD_STATS)
    assert p.my_gain == pytest.approx(0.34) and p.replacement_gap == 0


def test_a_center_far_above_the_waiver_wire_is_still_an_upgrade():
    """Example 2: (1.45-0.21) - (0.33+0.40) = 0.51, the gap 0.21 - (-0.40) = 0.61."""
    guard = cand("My Guard", ME, 40, {C.STL: 6 * 0.33}, value=0.4)
    center = cand("Their Center", "2", 42, {C.REB: 6 * 1.45}, value=0.4, positions=("C",))
    (p,) = find_trades(league(guard, center), ME, PUNT_GUARD_STATS, free_agents=POOL)
    assert p.my_gain == pytest.approx(0.51)
    assert p.replacement_gap == pytest.approx(0.61)
    # Team 2 punts STL (last there, below the mean), so it values over the eight left: my
    # guard 0, its center 8.7 / 8; free centers 6v / 8 (3rd best 0.1575), free guards 0.
    assert p.their_punt == frozenset({C.STL})
    assert p.their_gain == pytest.approx(round((0 - 0) - (8.7 / 8 - 0.1575), 3))


def test_replacement_is_the_scarcest_eligible_position():
    """Example 4: an SG/SF/PF wing is measured against the SG wire, the scarcest of his three."""
    pool = [fa(("SG",), C.STL, -0.2), fa(("SF", "PF"), C.REB, 0.1), fa(("C",), C.REB, 0.3)]
    levels = replacement_levels(pool, PUNT_GUARD_STATS)
    # Fewer than three at a position: its last one. No one at PG: the worst free agent.
    assert levels == pytest.approx({"PG": -0.2, "SG": -0.2, "SF": 0.1, "PF": 0.1, "C": 0.3, ANY_POSITION: -0.2})
    assert replacement(("SG", "SF", "PF"), levels) == pytest.approx(-0.2)
    assert replacement(("SF", "PF"), levels) == pytest.approx(0.1)
    # No primary position (Util only): the third best free agent of all.
    assert replacement(("Util",), levels) == pytest.approx(-0.2)
    assert replacement(("C",), {}) == 0.0
    assert replacement_levels([], PUNT_GUARD_STATS) == {}


def test_the_third_best_free_agent_sets_the_level():
    pool = [fa(("C",), C.REB, v) for v in (0.5, 0.4, 0.3, 0.2)]
    levels = replacement_levels(pool, PUNT_GUARD_STATS)
    assert levels["C"] == pytest.approx(0.3)
    assert levels[ANY_POSITION] == pytest.approx(0.3)
