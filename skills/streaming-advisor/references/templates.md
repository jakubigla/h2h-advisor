# Answer templates

Use markdown tables. Keep facts to 2-4 lines. End every answer with the data-age line.
Category names as the tools give them: `FG_PCT`, `FT_PCT`, `TPM`, `PTS`, `REB`, `AST`, `STL`,
`BLK`, `TO` (lower TO wins).

**(a) Status report, per league**

The **Opponent** line comes from `opponent_activity`: when it is null, write "Opponent: their adds
are not counted" and the notice's reason; when `adds` is empty, leave out "likely to add" and give
one win chance. When `adds` is not empty, the headline's as-is chance already counts those adds,
so the **As is** line says so itself ("As is, counting their likely adds: 62%"), not only the
Opponent line below. Take the facts from the brief's `facts` list (usable games left me vs opponent, light days left,
close categories, what this opponent usually wins); with `analyze_week(` alone there are no
facts, so derive light days and close categories from the analysis.

```markdown
### <League name> - vs <opponent>, <days left> days left, <adds left> adds left
As is<, counting their likely adds when opponent_activity.adds is not empty>: <win chance> | With <adds_used> stream(s): <potential.matchup_win_prob> (<moves: add X for Y>)
Objective: <one-win: 62% to win the week (counting their likely adds, when the As is line does). Safe: PTS, TPM. You need 3 of the swing categories: AST, STL, FT_PCT> | <categories: 5.4 expected categories won>
Opponent: Rivals - 40 moves (7.6 a week), 1 of 4 adds used, 3 left; likely to add Hot Pickup for Opp Four (Thu, Fri, Sun). 62% counts their likely adds; 66% against their roster as it stands.

| Cat | Me now | Opp now | Me proj | Opp proj | Win % |
|---|---|---|---|---|---|
| FG_PCT | .471 | .455 | .468 | .462 | 61% |
...
- Usable games left: me 21, opponent 18 (+3)
- Light days left: Thu (3 games), Sun (4 games)
- Close categories: BLK (52%), TO (47%)
- At-risk strong category: STL (swing this week)
Data: Yahoo 8 min old, BBM 1 h old.
```

The data line names the sources in `ages`: in Yahoo mode, "Data: Yahoo 8 min old, ESPN schedule 3 h old."

**(b) Moves**

```markdown
#### This week
| # | Add | Drop | Usable days (slot) | Light days | Categories moved | Adds left after |
|---|---|---|---|---|---|---|
| 1 | Hot Pickup (GSW, SF/PF) - **contested**: Rivals are likely to add him too, so add him first, today | Bench Wing | Thu (F), Sat (Util) | Thu | +PTS, +TPM, -FG_PCT (+0.4 cats, taking him from them included) | 2 |
| 2 | Waiver Guy - on waivers, clears Fri (claim) | Spare Guard | Sat (G) | - | +AST (+0.2 cats) | 2 |

#### Sit (only when `sits` has moves)
| Day | Move to bench | Slot he leaves | Start in his place (`starts`) | Wins | Costs |
|---|---|---|---|---|---|
| Sat 28 (today, before his game) | Turnover Big | C | Backup Big | +TO | -FG_PCT (small) |
| Sun 29 | Turnover Big | C | - (nobody) | +TO | - |
With both sits: 4.6 -> 5.1 expected categories. A lineup change, no add used.

#### Long-term upgrades
| Add | Drop | ROS gain | Key categories | Games this week |
|---|---|---|---|---|
| Steady Big (ATL, C) | Bench Wing | +1.3 | +REB, +BLK | 2 |
| Hot Pickup (GSW, SF/PF) - **contested**: the opponent is likely to add him too: add him first, today | Spare Guard | +0.9 | +PTS, +TPM | 3 |
```

An empty list keeps its heading with "none qualify" (plus the `reason` / `streamer_reason` for
streamers). Then one line per option on the trade-off (cost: add used, who is dropped,
`ros_cost_flag`; gain: categories moved). If nothing beats negligible, say "no move worth an add
today".

**(c) All-leagues brief** (`daily_brief(leagues="all")`)

One compact block per league. The header's "(counting their likely adds)" and the summary row's
"(with their likely adds)" appear only when `opponent_activity.adds` is not empty:

```markdown
### League A - vs Rivals, 58% to win the week (counting their likely adds), 4 days left, 3 adds left
Winning: PTS 81%, TPM 77% | Swing: AST 55%, STL 49%, FT_PCT 46% | Losing: FG_PCT 12%, TO 20%
- Opponent: 7.6 adds a week, 3 left; likely to add Hot Pickup (contested). 58% counts it; 63% as rostered
- Usable games left: me 21, opponent 18 (+3); light day Thu
- Best stream: add Hot Pickup, drop Bench Wing - Thu (F), Sat (Util), +3 pts win % (2 adds left after)
- Best long-term upgrade: add Steady Big, drop Spare Guard - ROS +1.3 (+REB, +BLK), 2 games this week
  (when `contested`: "- the opponent is likely to add him too: add him first, today")
- Sit (only when `sits` has moves): bench Turnover Big Sat and Sun - +TO, 4.6 -> 5.1 categories
```

Write "none qualify" for a missing stream or upgrade. For a status-only question ("how am I
doing"), drop the two move lines and name no other move either: no dated adds from
`potential.moves`, not in the header and not beside a win chance ("with streaming 41%" is a
number, not a plan), and no single-league category table. The summary's Best stream cell is the
one move a status answer may name per league, as "<add> for <drop> (<gain>)" with no day: drop
its Best long-term upgrade column. When that stream is `contested`, the cell adds "(contested:
add first, today)", the one timing a status answer gives. Then a cross-league summary:

```markdown
| League | Win chance as is -> with streaming | Adds left | Best stream | Best long-term upgrade |
|---|---|---|---|---|
| League A | 58% (with their likely adds) | 3 | Hot Pickup for Bench Wing (+3 pts) | Steady Big for Spare Guard (+1.3 ROS) |
| League B | 5.1 cats | 0 | none (no adds left) | none qualify |
```

**In a deck** (`deck/kit.md`), the Opponent line is the `verdict` slide's last line, below
`row3`. When `opponent_activity.adds` is not empty, the `cover`'s win-chance stat says it counts
the opponent's likely adds, with the as-rostered chance beside it. A contested add's `chain` step and its `checklist` row say
"contested: add first, today".

A league whose entry is null failed entirely: name it and relay its notice. An entry whose
`analysis` is null but has other fields means the week could not be analysed (relay the notice);
still show any `upgrades` and claims it has, and say the status table is unavailable.
