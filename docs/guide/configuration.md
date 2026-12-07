# Configuration

[← README](../../README.md)

The config lives at `~/.config/h2h-advisor/config.toml`. If `H2H_ADVISOR_HOME` is set, everything
moves under it: the config to `$H2H_ADVISOR_HOME/.config/h2h-advisor/config.toml`, and the Chrome
profile and cache to `$H2H_ADVISOR_HOME/.local/share/h2h-advisor/`. Without a config file the
defaults apply. `/h2h-advisor:setup` writes the file for you. To edit it by hand:

```toml
[global]
projections = "yahoo"                # or "bbm" with a Basketball Monster membership
never_drop = ["Victor Wembanyama"]   # never suggested as a drop, in any league
drop_margin = 0.25                   # drop pool: rostered players whose ROS value is at most replacement at their position + this
rotation_mpg = 20.0                  # recent minutes a night below which nobody is kept off the drop list
rotation_gain_mpg = 3.0              # kept off it when recent minutes beat the projection (Yahoo mode: season average) by this

[league."12345"]                     # the league id from list_leagues, quoted
never_drop = ["Tyrese Haliburton"]   # added to the global list for this league
stream_slots = 5                     # drop pool = your bottom 5 by rest-of-season value
max_adds = 7                         # used only if the settings page shows no max adds
bbm_league_id = "1234"               # Basketball Monster mode: its league, when the name match fails
build = { strong = ["FT_PCT", "TPM", "PTS", "AST", "STL"], punt = ["FG_PCT", "TO", "BLK"], weak = ["REB"] }

[league."67890"]
never_drop = []                      # no build: inferred from your roster and history
```

Category names: `FG_PCT`, `FT_PCT`, `TPM`, `PTS`, `REB`, `AST`, `STL`, `BLK`, `TO`. Everything
in a league table is optional, and an unknown key there (a typo, say) makes loading fail with an
error. The server reads the config when it starts: after a change,
reconnect it (`/mcp` in Claude Code) or restart Claude Desktop.

Drop candidates are ranked by rest-of-season value **for the league's build**: the mean of the
category values (Basketball Monster's, or z-scores of Yahoo's projections) over the categories
not punted. A shot-blocker who scores
little is not a throwaway on a punt-points team.

## Notes and week builds

`never_drop` is for players protected all season. Guidance that goes stale ("keep the backup big
while the starter is out", "the bench wing is useless, drop him first") is a **note**: tell Claude in conversation and it
stores one with `add_note`. A `keep` note takes the player off the drop list; a `drop_first` note
offers him first, even above replacement level, and counts none of his remaining games this
week. Each note has a last day (two weeks by default,
the week's end for "this week") and stops counting after it. Notes live in
`~/.local/share/h2h-advisor/notes.json`, are read on every call (no reconnect needed), and the
brief lists the active ones. `list_notes` and `remove_note` show and forget them.

The same goes for categories in one matchup. An opponent with an odd build can turn your season's
plan around ("this week we lose TO but can win AST, and we need points"): Claude stores a **week
build** with `set_week_build`. Its punt and strong categories replace the season's (a category it
names leaves the other list) until the matchup's last day, two-week matchups included, then the
season build is back on its own. It shapes this matchup only: rest-of-season values (drop ranking,
long-term upgrades, trades) keep the season build. It sits in the same notes file and shows with
the notes. An older install sharing the file drops week builds on its next note write: update both.

## The cockpit

The cockpit has no settings of its own; it takes the deck theme's colours from `[presentation]
theme`. While it runs, it keeps its pid, port, secret and start time in
`~/.local/share/h2h-advisor/cockpit.json` (readable only by you), and its errors in
`cockpit.log` beside it, which never records the secret. It removes `cockpit.json` when it stops.
What it shows is `cockpit-model.pickle` beside them (readable only by you), which each refresh
generates; deleting it only makes the cockpit say nothing has been generated until the next
refresh.
