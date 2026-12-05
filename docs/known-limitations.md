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
- A config that sets a table name as a plain key (`global = 1`, `limits = "x"`) stops the server with a TypeError instead of a config error; `presentation = "deck"` is refused properly (#113). Matters when someone hand-edits the config that way. #115.
- The opponent's adds used this week are counted by the dates the transactions page shows, in the account's own clock; on an account ahead of US Eastern, adds made Sunday 18:00–24:00 ET count toward the new week, so their adds left can read one or two low early on Monday and the modelled adds too few (#118). Would matter for an opponent who streams late on Sunday.
- In a matchup longer than a week (the opener, NBA Cup, All-Star), the opponent's adds left are the league's weekly cap less every add since the matchup began; if Yahoo resets the cap each week inside it, their adds left read low in the second week (#118). Would matter in those weeks only.
