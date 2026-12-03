# Known limitations

- Read-only by design: no tool adds, drops, sets lineups or trades; the user makes every move by hand.
- Logging in is the user's job: `h2h-advisor login` opens a headed Chrome for them; no tool can log in, and a captcha or a site check means logging in again.
- Claude Desktop chat does not run a plugin's local server: the MCP server goes in `claude_desktop_config.json` by hand.
- A brief across all leagues with fresh data to fetch can take minutes (4–9 s between page loads); Claude Desktop may give up on the tool call first.
- Daily caps of 250 Yahoo and 80 Basketball Monster page loads; past them, and for 15 minutes after a 403/429/5xx, answers come from the cache.
- One Chrome per machine: a second Claude session gets cached data ("browser busy in another session").
- A Yahoo or Basketball Monster layout change shows as a "could not read the … page" notice until the parser is updated.
- Who is free comes from Yahoo's list of rostered players, cached up to an hour. My roster and the opponent's are checked against their roster pages, which are fresher (cached up to 20 minutes), but a player a third team picked up since can still show as a free agent until the list reloads (`refresh=true`).
- Trade ideas build my team from my roster page (cached up to 20 minutes) and every other team from that hour-long list. Right after a trade, until both reload, the ideas can be off. The player I gave may still be offered as mine, or be on no team, which makes him a free agent who can raise the replacement level at his position. The player I got may still be offered as one to get. His new team's punts are judged on a roster without him. `refresh=true` reloads both, unless they were loaded in the last two minutes.
- Two sessions writing notes in the same instant can lose one of the two writes: `notes.json` has no file lock (each write is atomic, so the file itself never breaks).
- ESPN's scoreboard (the schedule in Yahoo mode, from #73) counts the NBA Cup final, which may not count for fantasy, as a game for both finalists, and leaves an NBA Cup knockout day with undecided (`TBD`) teams unreadable until ESPN fills them in (12 h cache). Guard: an unknown team code is an error, never a dropped game. Both happen every December. #73.
- In a league whose lineup changes count from tomorrow, the skill dates moves by `make_on` (#97), but no eval yet covers such a league: every eval fixture has `make_on == on`. It would matter if the model kept dating by `on` there. #101.
- `plan_adds` dates a waiver claim on its clear day (#102), so a waiver player who would help only as a free-agent add after clearing unclaimed is left out of the plan, and the reason says no move helps. It would matter for a strong late-week player whose drop plays early in the week. #104.
