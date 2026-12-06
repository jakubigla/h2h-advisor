# Yahoo or Basketball Monster

[← README](../../README.md)

The projections come from one source for all your leagues, set by `projections` in the
[config](configuration.md) (setup asks you):

- **Yahoo** (`projections = "yahoo"`, the default, free). Yahoo's rest-of-season projections from
  the players pages h2h-advisor already reads, and the NBA schedule from ESPN's public scoreboard.
  Basketball Monster is never opened, logged in to or loaded.
- **Basketball Monster** (`projections = "bbm"`, needs a membership). Its rest-of-season and daily
  projections, and the schedule from its daily pages.

What Yahoo mode gives up:

- **No Basketball Monster tags.** Trade ideas are not steered by its analysts' Buy Low and Sell
  High calls.
- **No projected minutes.** The check that keeps a player in a new, bigger role off the drop list
  compares his recent minutes with his season average instead.
- **A coarser value scale.** Yahoo gives no player value, so h2h-advisor computes one: the mean
  of each category's z-score over the league's rostered players.
- **The ESPN schedule.** Game days come from ESPN's public scoreboard; a day it cannot give has no
  games, with a notice.
- **Per-game lines from season totals.** Yahoo projects totals for the games left, so a per-game
  line is the total divided by the projected games, with no day-to-day changes for rest or matchups.
