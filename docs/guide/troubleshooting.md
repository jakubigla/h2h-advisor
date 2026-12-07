# Troubleshooting

[← README](../../README.md)

| Claude says | What it means and what to do |
|---|---|
| **yahoo needs login** / **bbm needs login** | (**bbm** only with `projections = "bbm"`.) The session expired, or the site asked for a captcha or a check. Run `/h2h-advisor:login` (or `/h2h-advisor:setup`), or `uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login` in a terminal. |
| **browser busy in another session** | Another Claude session (Code or Desktop) is using the browser. You get cached data. Ask again when that session is idle. |
| **&lt;site&gt; answered 403/429/5xx: backing off** / **&lt;site&gt; backed off until** | The site refused or failed a page load. h2h-advisor stops loading from it for 15 minutes and shows cached data meanwhile; `status` shows `backed_off_until`. Ask again later. |
| A brief takes minutes, other questions wait | A brief holds the advisor (and its one browser) while it loads every league's pages, and other tool calls wait until it ends. `status` still answers. If it is too slow, ask about one league at a time. |
| **daily page-load cap reached** | The day's 250 Yahoo or 80 Basketball Monster page loads are used up. You get cached data until the next day. |
| **Yahoo's list of rostered players is unavailable** | Basketball Monster mode only. Who is free normally comes from Yahoo's rosters (every player on no team). The list did not load this time, so it came from Basketball Monster's league view, which only follows Yahoo when you sync it there. An add shown may already be taken. |
| **set bbm_league_id for &lt;league&gt;** | Basketball Monster mode, only with the notice above: the league's name did not match a Basketball Monster league either, so free agents came from Yahoo's first two players pages. The notice lists each Basketball Monster league as `<value> = <name>`. Run `/h2h-advisor:setup` to pick it, or set `bbm_league_id` to that value in the config. |
| **could not read the &lt;page&gt; page** | The site changed its layout and the parser no longer reads it. That piece of data is missing until the parser is updated. |
| The cockpit says **the cockpit shows cached data and loads no pages** | Something it shows is past its cache time or missing, and the cockpit never loads pages. Each source's age is in the league's data table. For fresher numbers run `/h2h-advisor:refresh` (or `h2h-advisor refresh` in a terminal), then reload the page. Only a refresh updates the cockpit. |
| The cockpit says **Nothing to show yet** | No refresh has generated the cockpit on this Mac yet, or h2h-advisor was updated since the last one. Run `/h2h-advisor:refresh` (or `h2h-advisor refresh` in a terminal), then reload. If it names another version and a refresh already ran since the update, open the cockpit again (`/h2h-advisor:cockpit`): that replaces the old version's page server. |
| The cockpit shows older numbers than Claude's brief | The cockpit shows what the last refresh generated (its *Generated* age); a brief in Claude doesn't change it. Run `/h2h-advisor:refresh`, then reload. |
| A league says **No week analysis from the cache** | Something its week needs (the matchup, a roster, the projections) is not cached. Its notices name what. A refresh fills it. |
| Trade ideas say **Not scanned yet** | A page they need (the league's rosters or projections) was not cached when the cockpit was generated. Run `/h2h-advisor:refresh` (or `h2h-advisor refresh` in a terminal), then reload. Asking Claude for trade ideas answers in Claude but doesn't change the cockpit. |
| The cockpit's footer names **/h2h-advisor:setup** | Your deck theme isn't set, isn't cached yet, or has a colour or font the cockpit can't use, so it shows the default look or the system font. Run `/h2h-advisor:setup` to set or preview the theme, then `/h2h-advisor:refresh`: the cockpit shows a new theme from the next refresh. |
| The cockpit link stopped working | The page stops after two hours unused, or at logout. Ask Claude to open the cockpit again, type `/h2h-advisor:cockpit`, or run `h2h-advisor cockpit`. A copied link from earlier will not work, because each start has a new secret. |
| **That Chrome profile is already open** (from `login`) | The h2h-advisor Chrome is still running. Quit it with Cmd+Q and run `login` again. |
| The tools do not show up | In Claude Code, run `/mcp` to see the server's error. In Claude Desktop, check that both paths in `claude_desktop_config.json` are absolute, then quit and reopen the app. |
