# `find_trades(` fields

Top level:

| Field | Meaning |
|---|---|
| `name`, `my_team` | The league and the user's team. |
| `build.punt`, `build.source` | Categories the user punts (`pinned` in config, else `inferred` from past weeks), left out of every gain. |
| `replacement` | Per position (`PG` .. `C`, and `any` for a player with none of them), the build value the user's build gets from the free-agent pool there: the 3rd-best free agent eligible (fewer: the last one; nobody: the worst free agent). High means the waiver wire is full of such players; low means they are scarce. Empty when there is no free-agent pool (a notice says so). |
| `proposals` | Trade ideas, best first: every `works_for_both` idea comes before any `works_for_me` one; within each, the user's gain, the tags, and the other side's gain or loss in its build decide the order. |
| `reason` | Why there are none, when `proposals` is empty. |

Each proposal:

| Field | Meaning |
|---|---|
| `give`, `get` | The user's player and the one they would receive: `player` (name, `nba_team`, `positions`, `status`), `team_id`, `team_name`, `rank` and `value` (rest-of-season: BBM's, or in Yahoo mode the order by value and the mean of the category z-scores), `cats` (per-game category values: BBM's, or z-scores of Yahoo's projections over the league's rostered players), `games` (games left), `tags` (BBM mode only). |
| `team_id`, `team_name` | The other manager's team. |
| `my_gain` | How much more the received player is worth to the user's build per game **over replacement level**: each player's build value (the mean of his category values over unpunted categories) minus the `replacement` of his scarcest position, received minus given. At least 0.03. |
| `replacement_gap` | `replacement` of the received player minus that of the given one, already taken off `my_gain`. Positive: what the user gets is easier to find on waivers than what they give (a big for a guard in a punt-AST build); the raw gain is `my_gain + replacement_gap`. |
| `their_gain` | The same for the other team, over the categories it doesn't punt and its own replacement levels. |
| `fit` | `works_for_both` when `their_gain` is above zero, else `works_for_me`. |
| `my_per_cat_delta` | Per category, received minus given (category values). Positive helps the user (TO included: signed so higher is better, BBM's `toV` and Yahoo mode's z-score alike). |
| `their_per_cat_delta` | The other side's view: given minus received. |
| `their_punt` | The other team's punts, inferred from its roster: categories where its total is in the league's bottom quarter (rounded up) and below the league's mean (at most three, the furthest below; none in leagues of fewer than four teams). A guess, not their config. |
| `tag_reasons` | "sells high on X" / "buys low on Y" when a BBM tag favours the trade. Empty in Yahoo mode. |
| `tags` | BBM mode only (empty in Yahoo mode): BBM analysts' badges: `analyst`, `tag` (`Buy Low`, `Sell High`, `Hold`, ..., some with a league size such as `Droppable 12 teams`) and `note` (ends with its age, `(23.6h)`). |
| `flags` | Injury statuses of either player. |

Never in `proposals`: a pair outside the same band (ranks within max(8, 20% of the better
rank), values within 0.15, and the one with fewer games left has at least 75% of the other's);
a player ranked below the number of rostered players in the league (waiver level: stream
instead); the user's `Buy Low` or `Must Add` player sent; another team's `Sell High` or
`Droppable` player received; a player with no games left received; a protected player sent.
A player appears at most twice on either side of the list.
