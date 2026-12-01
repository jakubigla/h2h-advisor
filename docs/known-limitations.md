# Known limitations

- Read-only by design: no tool adds, drops, sets lineups or trades; the user makes every move by hand.
- Logging in is the user's job: `h2h-advisor login` opens a headed Chrome for them; no tool can log in, and a captcha or a site check means logging in again.
- Claude Desktop chat does not run a plugin's local server: the MCP server goes in `claude_desktop_config.json` by hand.
- A brief across all leagues with fresh data to fetch can take minutes (4–9 s between page loads); Claude Desktop may give up on the tool call first.
- Daily caps of 250 Yahoo and 80 Basketball Monster page loads; past them, and for 15 minutes after a 403/429/5xx, answers come from the cache.
- One Chrome per machine: a second Claude session gets cached data ("browser busy in another session").
- A Yahoo or Basketball Monster layout change shows as a "could not read the … page" notice until the parser is updated.
- Who is free comes from Yahoo's list of rostered players, cached up to an hour. My roster and the opponent's are checked against the live roster pages, but a player a third team picked up since can still show as a free agent until the list reloads (`refresh=true`).
- Trade ideas take my team from my live roster page, but other teams from that same cached list: for up to an hour after I trade a player away, he is on no team in the ideas: his new team's trade ideas leave him out, and as a free agent he can raise the replacement level at his position (`refresh=true` reloads the list).
- Two sessions writing notes in the same instant can lose one of the writes: `notes.json` has no file lock.
