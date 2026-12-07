# Tools

[← README](../../README.md)

The MCP server exposes 20 tools. Sixteen are read-only (`open_cockpit` only starts the local
cockpit page); the four note tools write only a local notes file (your short-lived guidance, see
[Configuration](configuration.md#notes-and-week-builds)). None changes anything on Yahoo.

| Tool | What it returns |
|---|---|
| `list_leagues` | Your Yahoo NBA fantasy leagues (id and name) |
| `get_league_settings` | Scoring categories, roster slots, max adds per week and the current week |
| `get_matchup` | Both teams' category totals so far, for this week or a given week |
| `get_roster` | A roster with slots and injury status: yours, your opponent's or any team's |
| `get_free_agents` | Best available free agents and waiver claims, optionally for one position |
| `get_projections` | Rest-of-season projections (Yahoo's for one league, or Basketball Monster's), or those for one day |
| `get_schedule` | Which NBA teams play on each day between two dates (at most 14 days), from ESPN's scoreboard or Basketball Monster's daily pages |
| `analyze_week` | Projected category outcome for the rest of the week, with swing categories |
| `rank_streamers` | Ranked add/drop streaming moves for today or the rest of the week |
| `plan_adds` | Dated add/drop plan for the rest of the week: the day each move counts from and the day to make it (`make_on`); moves to make today are "do now" |
| `long_term_upgrades` | Free agents whose rest-of-season value beats someone on your roster |
| `find_trades` | 1-for-1 trade ideas with the other managers: same rest-of-season band, better for your build, steered by Basketball Monster's Buy Low and Sell High tags when it is the source |
| `get_history` | Results of this season's earlier matchup weeks |
| `daily_brief` | Status or moves for one or all leagues in one call |
| `status` | Login state, page loads against the daily caps, cache ages, blocked requests |
| `open_cockpit` | Starts (or reuses) the local cockpit page with every league, as the last refresh generated it, and returns its URL |
| `add_note` | Remember guidance on a player until a date: `keep` (never a drop) or `drop_first` |
| `list_notes` | The notes and week builds that still count today |
| `remove_note` | Forget one note or week build |
| `set_week_build` | Punt and strong categories for one matchup, over the season build, until it ends |
