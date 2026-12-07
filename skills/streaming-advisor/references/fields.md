# Tool fields and notices

## Every response
- `ages`: per source `fetched_at` and `stale`. Say "Yahoo 12 min old, BBM 2 h old" (Yahoo mode has no
  `bbm` source: "Yahoo 12 min old, ESPN schedule 3 h old"); flag `stale: true`.
- `notices`: relay each, in plain words:
  - "browser busy in another session": another Claude session holds the browser; these are cached numbers.
  - "<site> needs login": the user runs `/h2h-advisor:login` (or `/h2h-advisor:setup`), or
    `! uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor login` with the plugin's real path filled in,
    logs into Yahoo (and Basketball Monster in BBM mode) in the plain Chrome window, then quits it
    with Cmd+Q. Never try to log in yourself. In Yahoo mode only "yahoo needs login" can appear.
  - "<league>: Yahoo's list of rostered players is unavailable; who is free comes from Basketball
    Monster, which can lag behind Yahoo" (BBM mode only): normally Yahoo's rosters decide who is free. This time the
    list did not load, so an add shown may already be taken: say so next to every add.
  - "set bbm_league_id for <league> (BBM leagues: 30101 = <name>; ...)": BBM mode, only with the notice above:
    the BBM league (the fallback) was not matched by name either, so free agents came from Yahoo's
    first two players pages. Name the likely match and end the relay with the offer, in any mode,
    status included: "Run `/h2h-advisor:setup` to pin it." The one exception: "BBM leagues: none
    loaded" means BBM failed this time: say to try again later, don't ask the user to choose and
    don't offer setup.
  - "<league>: could not read Yahoo's projections for N player(s), left out: ..." (Yahoo mode): those
    players are in no list, ranking or value; say so when the user asks about one.
  - "no Yahoo projection for ..." / "no BBM projection for ...": players the week analysis could not
    project; their games are not counted.
  - "ESPN schedule for <date> unavailable" (Yahoo mode): no games known that day, so its streams are
    missing.
  - "<league>: the opponent's moves are unknown, so their adds are not modelled" / "no free agents
    read, so the opponent's adds are not modelled": the odds are against their roster as it stands
    (`opponent_activity` is null, or has no `adds`); say the opponent's adds are not counted.
  - "daily page-load cap reached": cached data only until tomorrow.
  - a backed-off site (403/429/5xx): it is resting for a while; cached data meanwhile.

## `daily_brief` per league
- `analysis`: the week (below). `null` with other fields present = the week could not be analysed
  (relay the notice; still show `upgrades` and `claims`). A `null` league entry failed entirely.
- `potential`: the best use of the adds left (a `plan_adds` plan) - `matchup_win_prob`,
  `expected_cats_won`, `adds_used`, dated `moves` (`on` the first day it counts, `make_on` the day to
  make it; `claim` / `if_free` for a waiver player; `contested`, below), `objective`: `categories` (it maximised
  expected categories in this week's chase categories; each move's `gain` is in categories, and a plan never
  lowers the real `expected_cats_won`, every category counted, below `base_expected_cats`) or `one_win` (matchup
  win probability; `gain` in probability, with a conceded punt held at its current chance, so the gains can add up
  to more than `matchup_win_prob` rises; a plan never lowers the real chance) or `target` (the league's week build
  has `target_cats`, or `plan_adds(` was given one: it maximised the chance of winning at least `target_cats`
  categories, `base_target_prob` with no move and `target_prob` after the plan; `gain` in that chance; it may
  lower `expected_cats_won`, which is the trade the user chose).
- `streamers` (top 3) or `streamer_reason`; `upgrades` (up to 5); `claims`; `facts` (2-4 ready lines:
  usable games me vs opponent, light days, no-game days, close categories, kept-off-drop-list players,
  "Your notes" - the user's active notes and week build with `#id`, until when and why, and "Only <names>
  can be dropped..." when the pool fell back to players worth more than a free agent, so a stream
  rarely pays until the user frees one; its "Held back:" list names every other active player with
  his reason: back from IL (the plan counts him), makes room for <player> from IL (dropped for that
  return), moves to IL for <player> (IL-eligible, parked in IL in the returner's place: no drop), keep note, never-drop, minutes, out, IL park or worth more. IL-slot players are left out;
  "Contested: <opponent> is modelled to add X too. Make that add first, today..." for each contested
  plan move, and "X is on waivers: <opponent>, with N add(s) left this week, may claim him too" for
  each waiver move in the plan while the opponent is expected to add: "up to N" when their adds this
  week were not read, "at most N" when read only in part).
- `opponent_activity` (below).

- `sits` or `sit_reason` (also in `analyze_week(`): starts worth more on the bench. `sits` has dated
  `moves` (`on` the day he sits, `make_on` the day to bench him, `player`, `slot` he leaves,
  `per_cat_delta`, `gain`), `objective`, and
  `base_expected_cats` -> `expected_cats_won`, `base_win_prob` -> `matchup_win_prob` with every
  sit made. A move's `gain` is on top of the sits picked before it (the engine's order, not the
  date's); a negative one pays only together with the rest, so present the list as a whole.
  Benching a starter can open his slot to a bench player with a game, who is then scored too:
  `starts` maps each such day to the bench players the totals assume start (empty when none).
  Scored on the roster as it is, without the planned adds. `sit_reason` when none pays. No sit
  plan lowers the real objective, judged on the whole list: in a one-win league the real chance
  (`matchup_win_prob` is never below `base_win_prob`), in a categories league the real expected
  categories (`expected_cats_won`, every category counted, is never below `base_expected_cats`);
  `sit_reason` says so when that is why none is listed.

## `analysis` (also `analyze_week(`)
- per category: `status` = `locked_win`, `likely_win`, `swing`, `tied`, `likely_loss`, `locked_loss`;
  `win_prob`; now and projected totals for both sides.
- `objective` (`one_win` or `categories`), `matchup_win_prob`, `expected_cats_won`, `targets` (one-win:
  the majority to win, best win chance first; a punt you are winning counts, a conceded one comes last),
  `build` (`punt`, `strong`, `weak`; `source`: `pinned` from config, `inferred`, or `week` while a
  `set_week_build(` override counts), `at_risk_strong`, `adds_left`, `days_left`.
- A week build (`set_week_build(`, `list_notes(`) holds `punt`, `strong`, `until`, `reason` and
  `target_cats` (null, or N: every plan of the matchup ranks by the chance of winning at least N
  categories). "Your notes" names it as "plans ranked by the chance of N+ categories". A call
  without `target_cats` keeps the league's current target; `target_cats=0` clears it.

## `opponent_activity` (`daily_brief` per league, `analyze_week(`)
The opponent's profile, and the adds the week's numbers assume they make. **The headline odds
(`matchup_win_prob`, `expected_cats_won`, every stream's and plan's numbers) count these adds**;
`null` when their moves are unknown (a notice says so), and then the odds are as rostered.
- `moves`: their season moves (Yahoo's Moves column). `adds_per_week`: moves per week played.
- `adds_used` this week (`null`: not read) and `adds_left` (the league's cap less those; the cap when
  unknown). `adds_complete: false`: more adds than one page holds, so `adds_used` is at least that.
- `expected_adds`: how many adds their pace gives for the days left, a ceiling: an add that would
  not hurt us is not modelled.
- `adds`: the adds they are modelled to make, each `add` (the free agent), `drop` (their weakest
  player) and `games` (the days he starts for them). Modelled, never made: "likely to add",
  never "added". Waiver players are never among them.
- `matchup_win_prob_as_rostered`: the win chance against their roster as it stands, without
  those adds (as the tools showed before the model). Equal to the headline when `adds` is empty.

## `contested` (streamer options, plan moves and long-term upgrades)
`contested: true`: the opponent is modelled to add this player too (`opponent_activity.adds`).
The plan offers him only from the first day a move counts, so the add is made today, before
they can. Its gain counts taking him from them: their drop keeps his games instead. That gain
assumes they do not add their next-best free agent in his place, so it reads a little high.
If they add him first, the plan's later moves no longer hold: call `plan_adds` again.
On a long-term upgrade, `contested: true` says the opponent is likely to add him too: add him
first, today.

## Streamer options (`rank_streamers(`)
- `add`, `drop`, `usable_days` with `slot_by_day`, `raw_games` (not what counts), `light_days`
  (days with ≤ 4 NBA games: open slots are likeliest there).
- `delta_objective` (ranked on), `delta_expected_cats`, `adds_left_after`. In a categories
  league both count only this week's chase categories: punted ones you are losing (50% or
  less) and strong ones already safe weigh 0 (a punted one you are winning counts), and each category's win chance counts only inside 10-90% (1% to 5% TPM, or 94%
  to 99% STL, adds nothing; 8% to 40% REB counts from 10%). `per_cat_delta` stays raw, so it
  can still show a move in a decided category: never credit that one (name it only to say it does
  not count this week). No swap or follow-up that lowers the real expected categories won (every
  category, unweighted) is offered, as no one-win swap lowers the real chance.
- `drop_ros_value` / `add_ros_value`: rest-of-season value for this league's build (the mean of
  the category values over the categories not punted: BBM's, or in Yahoo mode z-scores of Yahoo's
  projections over the league's rostered players), so a punt-PTS shot-blocker is not a throwaway
  just because his overall value is low.
- `ros_cost_flag: true`: the drop is above replacement level at his own positions (the 3rd-best free agent there, plus `drop_margin`) - the stream costs long-term value. A guard is measured against free guards, not the best free center.
  On a player the user noted `drop_first` it is still set: say the cost once, it is their call.
- `park: true` (streamers and `plan_adds(` moves): nobody is dropped. `drop` is IL-eligible
  today (the league's IL-eligible statuses) and an IL slot is open, so the move is "move
  <drop> to IL, add <add>"; his games from then on count for nothing, and it costs no
  long-term value (`ros_cost_flag` stays false). The brief's facts say "Open IL slot: ..."
  when one applies, and an IL return shows "<player> (O) moved to IL in his place: no drop".
- `follow_up`: a second stream later in the week with one more add; part of the same option. Never
  a player the opponent is modelled to add (later is too late for him).
- `contested`: see above.
- `reason` instead of options: "no adds left this week", "drop pool is empty" (everyone droppable is
  protected or too valuable: a `drop_first` note opens it), "no eligible free agent" (none has a game
  he is projected to play in the horizon), "no add fits an open lineup slot" (free agents play, but
  no drop in the pool frees a slot on their days), "no move improves this week's outlook".

## Notes (`add_note(`, `list_notes(`, `remove_note(`)
- A note: `id`, `kind` (`keep` | `drop_first`), `player`, `league` (id or `all`), `reason`,
  `created`, `until` (last day it counts). `add_note` returns the `note` and every `active` note.
- A new note on the same player and league replaces the old one (the user's last word counts).
  A `drop_first` note beats a `keep` note and `never_drop` for that player, and his remaining
  games this week count for nothing: the as-is outlook leaves them out, and an add that takes
  his place loses none of them.
- Notes write only a local file; nothing on Yahoo changes.

## Upgrades (`long_term_upgrades(`)
- `add`, `drop`, `ros_value_gain`, key categories, games this week, `ros_games` (low or missing =
  injured or few games left: the gain may not materialise - flag it), `contested` (above: the
  opponent is likely to add him too, so add him first, today).

## Claims (waivers)
- keyed by player key: `waiver_clear` (date or null), `faab` (true = a bid league).
