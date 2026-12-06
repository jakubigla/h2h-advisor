<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/banner-dark.svg">
    <img alt="h2h-advisor: your H2H 9-cat fantasy NBA advisor, read-only, inside Claude" src="docs/assets/readme/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <img alt="version 0.9.2" src="https://img.shields.io/badge/version-0.9.2-c2410c?style=flat-square">
  <img alt="Claude Code plugin" src="https://img.shields.io/badge/Claude_Code-plugin-d97757?style=flat-square&logo=claude&logoColor=white">
  <img alt="Claude Desktop" src="https://img.shields.io/badge/Claude-Desktop-d97757?style=flat-square&logo=claude&logoColor=white">
  <img alt="read-only" src="https://img.shields.io/badge/Yahoo_%C2%B7_BBM-read--only-15803d?style=flat-square">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-3776ab?style=flat-square&logo=python&logoColor=white">
</p>

<p align="center">
  Ask Claude how your Yahoo Fantasy NBA head-to-head leagues are going and who to stream.<br>
  h2h-advisor reads your matchups, rosters, free agents and Yahoo's projections (or Basketball<br>
  Monster's, if you subscribe), and lays out the options. <b>It never changes anything: every move stays yours.</b>
</p>

<p align="center">
  <a href="#quick-start"><b>Quick start</b></a> ·
  <a href="#install-in-claude-code">Claude Code</a> ·
  <a href="#install-in-claude-desktop">Claude Desktop</a> ·
  <a href="#yahoo-or-basketball-monster">Yahoo or Basketball Monster</a> ·
  <a href="#what-you-can-ask">What you can ask</a> ·
  <a href="#the-cockpit-every-league-on-one-page">The cockpit</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#what-it-will-never-do">What it will never do</a>
</p>

## Quick start

For Claude Code, on a Mac with Google Chrome and [uv](https://docs.astral.sh/uv/):

**1.** Put the repository somewhere permanent, for example `~/Code/h2h-advisor`.

**2.** Install the plugin from that folder:

```sh
claude plugin marketplace add ~/Code/h2h-advisor
claude plugin install h2h-advisor@h2h-advisor
```

**3.** In Claude Code, run `/h2h-advisor:setup`. It asks whether you use Basketball Monster, walks
you through logging in to Yahoo (and Basketball Monster if you use it), finds your leagues and
writes your config, asking before each step.

**4.** Ask: *"how am I doing in all my leagues?"*

**5.** Ask: *"open the cockpit"*. Every league, its plan and one to-do list open on a page in
your browser (see [the cockpit](#the-cockpit-every-league-on-one-page)).

Using Claude Desktop instead? See [Install in Claude Desktop](#install-in-claude-desktop).

## Prerequisites

- **macOS.** Login and the browser use the Mac build of Google Chrome.
- **Google Chrome** in `/Applications`. If it lives elsewhere, set `H2H_ADVISOR_CHROME` to its
  binary. h2h-advisor drives your installed Chrome, so there is no Playwright browser to download.
- **[uv](https://docs.astral.sh/uv/).** It installs Python 3.12 and the dependencies the first
  time the server or a command runs.
- **A Yahoo Fantasy NBA account** with one or more head-to-head category leagues.
- **A Basketball Monster membership: optional.** Without one, h2h-advisor uses Yahoo's own
  projections, the default. See [Yahoo or Basketball Monster](#yahoo-or-basketball-monster).

## Yahoo or Basketball Monster

The projections come from one source for all your leagues, set by `projections` in the config
(setup asks you):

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

## Install in Claude Code

**1. Get the code.** Clone or copy the repository to a permanent folder (`git clone <url>` once
it is published). A plugin installed from a local folder is read from that folder, so do not move
or delete it afterwards.

**2. Add the marketplace and install the plugin.** The repository is its own single-plugin
marketplace:

```sh
claude plugin marketplace add /absolute/path/to/h2h-advisor
claude plugin install h2h-advisor@h2h-advisor
```

On Claude Code 2.1.275 or later you can do both in one step:

```sh
claude plugin install h2h-advisor --marketplace /absolute/path/to/h2h-advisor
```

Once the repository is published on GitHub, use its `owner/repo` in place of the path.

**3. Set it up.** Start Claude Code and run:

```text
/h2h-advisor:setup
```

The setup skill checks uv and Chrome, asks whether you use Basketball Monster, opens the login
window (only after you agree), lists your leagues, asks about never-drop players, builds and
stream slots, and shows you the whole config
file before it writes anything. Run it again any time to change something.

**Check it works:** ask *"how am I doing in all my leagues?"*. You should get a status table for
each league, with how old the data from each source is.

## Install in Claude Desktop

Claude Desktop needs two pieces: the MCP server, added by hand in its config file, and the
plugin, uploaded for its skills. A plugin's local server does not run in Desktop chat, which
is why the server goes in the config file.

**1. Get the code** to a permanent folder, as for Claude Code, and find the absolute path of uv
(Desktop does not see your shell's `PATH`):

```sh
which uv
```

**2. Add the MCP server.** In Claude Desktop open **Settings → Developer → Edit Config**. This
opens `~/Library/Application Support/Claude/claude_desktop_config.json`. Add `h2h-advisor` under
`mcpServers`, with absolute paths for both uv and the repository:

```json
{
  "mcpServers": {
    "h2h-advisor": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["run", "--directory", "/absolute/path/to/h2h-advisor", "h2h-advisor", "serve"]
    }
  }
}
```

Use the path `which uv` printed. If the file already has other servers, add the `h2h-advisor`
entry next to them. Then quit Claude Desktop completely (Cmd+Q) and open it again.

**3. Add the skills.** Open **Customize → Plugins → Add → Upload plugin** and pick the
repository folder, or a zip of it:

```sh
git -C /absolute/path/to/h2h-advisor archive --format=zip -o ~/Desktop/h2h-advisor.zip HEAD
```

This loads `streaming-advisor`, `trade-advisor` and `setup` into chat. The uploaded plugin carries its own
server definition too, which may start a second h2h-advisor server. The one from step 2 is the one
chat uses; a second instance only serves cached data ("browser busy in another session"), which is
harmless. If you see the h2h-advisor tools twice, upload a copy of the folder without `.mcp.json`.

**4. Log in, in a terminal.** Desktop chat cannot open the login window for you:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login
```

See [Logging in](#logging-in). Then write your config: edit it by hand (see
[Configuration](#configuration)) or run `/h2h-advisor:setup` once in Claude Code.

**Check it works:** in a new chat, ask *"how am I doing in all my leagues?"*.

> [!NOTE]
> A brief across all leagues loads several pages per league at a polite pace, so with fresh
> data to fetch it can take a few minutes. If Claude Desktop gives up on the tool call before it
> finishes, ask about one league at a time (*"how am I doing in &lt;league&gt;?"*); the pages
> already loaded are cached, so the next answer is faster.

## Logging in

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login
```

This opens an ordinary Google Chrome window on h2h-advisor's own profile, separate from your
everyday Chrome, with Yahoo Fantasy, plus Basketball Monster when your config says
`projections = "bbm"` (so set that first if you use it). Log in by hand. Then quit
that Chrome with **Cmd+Q**, or press **Enter** in the terminal. Closing the window is not
enough, because Chrome keeps running on macOS.

Why a plain window: Google refuses sign-in in browsers that automation controls ("This browser
or app may not be secure"). So login happens in a normal Chrome with no automation attached, and
h2h-advisor later reuses the cookies it saved. It never disguises automation.

Run `login` again whenever Claude says a site **needs login**.

## Why h2h-advisor

<table>
  <tr>
    <td width="33%" valign="top"><b>🛡️ Read-only by construction</b><br><sub>A request guard blocks every add, drop, trade, claim, lineup and settings request before it leaves the browser. No tool can navigate, click or type.</sub></td>
    <td width="33%" valign="top"><b>🐢 Polite to the sites</b><br><sub>One page at a time, 4–9 s between loads, daily caps of 250 Yahoo and 80 Basketball Monster page loads.</sub></td>
    <td width="33%" valign="top"><b>🗄️ Cached</b><br><sub>Matchups and rosters for 20 min, free agents 60 min, daily projections 3 h, rest-of-season 12 h, settings 7 days. A repeat question opens no browser.</sub></td>
  </tr>
  <tr>
    <td valign="top"><b>🏀 All leagues in one prompt</b><br><sub>One call covers the week outlook, top streamers, upgrades and waiver claims for every league, and the cockpit shows them all on one local page with one to-do list.</sub></td>
    <td valign="top"><b>📅 This week vs Long-term</b><br><sub>Streaming options for the days left are kept apart from rest-of-season upgrades.</sub></td>
    <td valign="top"><b>🎯 Plays your format</b><br><sub>Ranks moves by expected categories won, or by the chance of winning the matchup in One Win leagues. Respects your build and never-drop list.</sub></td>
  </tr>
  <tr>
    <td valign="top"><b>⏳ Waivers labelled</b><br><sub>A waiver player is never shown as an immediate add: "on waivers, clears &lt;date&gt;", a claim or bid in FAB leagues, next to the best free agent you can add now.</sub></td>
    <td valign="top"><b>🕒 Honest about data age</b><br><sub>Every answer says how old the numbers from each source are and flags stale ones.</sub></td>
    <td valign="top"><b>🏠 Local</b><br><sub>Runs on your Mac. Your cookies, cache and config stay there.</sub></td>
  </tr>
</table>

## What you can ask

- *"How am I doing in all my leagues?"*
- *"Analyze my week in my main league."* (name a league by its name, part of its name, or its id)
- *"Best streamer today in my main league?"*
- *"Who should I stream for the rest of the week in my big-man league?"*
- *"Any long-term upgrades on the wire in my main league?"*
- *"Which categories should I chase and which should I punt this week?"*
- *"Find me a fair trade in my main league: who should I sell high?"*
- *"What could I get for my center that fits my build better?"*
- *"Is anything blocked or stale?"*
- *"Open the cockpit."* (every league on one local page, see [the cockpit](#the-cockpit-every-league-on-one-page))

Claude answers with options, not verdicts: the add, the drop, which days the pickup plays, the
categories it moves and the adds you would have left. Trade ideas stay in the same
rest-of-season band (no star for a bench player), help your build, say whether they help the
other team's, and, with Basketball Monster, lean on its Buy Low and Sell High tags. You make every move
and offer every trade in Yahoo yourself.

### Console or slide deck

Answers come as text by default. Run `/h2h-advisor:setup` and choose **deck** to get each
league's game plan and trade ideas in one slide deck per matchup instead, in a theme you name
in plain words: a club, colours or a mood. Claude works out the theme's colours, fonts and motif
the first time and reuses them. The deck ends in one list of every move and trade to make, is
updated whenever you ask again, and the console shows what to do today plus the link. A deck costs roughly 20-30K
tokens against about 2K for a text answer. Decks need Claude Code or claude.ai with artifacts;
anywhere else you get the text answer.

### The cockpit: every league on one page

Ask Claude to *"open the cockpit"* (or *"show me everything"*), or run it in a terminal:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor cockpit            # opens it in your browser
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor cockpit --no-open  # prints its URL
```

A second ask, or a second `cockpit`, reuses the page already running rather than starting
another.

<p align="center">
  <img alt="The cockpit's home page on two made-up leagues: the moves to make today, one row per league with an outlook meter from as is to with moves, adds left and the next move, then one To do list across leagues grouped by day" src="docs/assets/readme/cockpit-home.png" width="100%">
</p>

**Every page** has a switcher along the top: *All leagues*, then one tab per league. The page
follows your Mac's light or dark mode, and when your deck theme is set up (`[presentation]
theme`, previewed once by `/h2h-advisor:setup`) it takes that theme's colours.

**The home page** is headed by how many moves you have to make, with the projection source, your
login to each site and the age of the oldest data shown beside it. Below that:

- **One row per league:** the matchup (week, opponent, scoring), and a meter from **as is** to
  **with moves** (the add plan's own total, never recalculated): the win chance in a One Win
  league, expected categories out of the league's categories otherwise. Then adds left, the next
  move, the oldest data's age with a stale count, and a badge for each league's notices.
- **To do:** every move across your leagues, grouped by the day to make it, today's first. Each
  names its league and links to it. It holds the add plan's moves, claims to place now
  (a waiver add must be claimed before he clears), "add if he is still free" moves, IL parks and
  sits. A move your opponent is likely to make too is flagged *contested: make it first*.

**A league's page** holds everything for that matchup:

- the win chance or expected categories as is and with moves, adds left and the data's age;
- the category scoreboard (now, projected, status, and each category's win chance as a bar from
  50%) with the build: season or this week's, and any strong category that is not safe this
  week, beside its own to-do list;
- the dated add plan (the day to make each move, the day it counts from, the add, the drop, the
  days he plays, the gain and the adds left after it);
- sits, waiver claims and long-term upgrades;
- the opponent: moves this season, adds a week and this week, the adds the model assumes they make,
  and the win chance against their roster as it stands;
- trade ideas, worked out from the cached rosters and projections, or *not scanned yet* when a
  page they need is not cached;
- your notes and week builds for that league, every fact and notice, and a table of each source
  with when it was fetched and whether it is fresh or stale.

**It only reads the cache.** The cockpit never opens Chrome or loads a page from Yahoo,
Basketball Monster or ESPN, and it changes nothing anywhere: every move on it is yours to make
by hand. When something shown is past its cache time or missing, the league says so and how to
get fresher numbers. A source with nothing cached reads *never fetched* and counts as stale,
never as fresh. The numbers are kept for a minute, so reloading the page is instant.

**Fresh data** comes from two places. Asking Claude for the brief refreshes what it reads. A
refresh in a terminal runs the same guarded reads as the tools without Claude, so it costs no
tokens: the rest-of-week brief for every league, then each league's trade ideas. It loads only
what is out of date and counts against the same daily page caps:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor refresh
```

**Only you can reach it.**
- The page is served on 127.0.0.1 only, on a free port.
- Every page sits under a secret made for each start, in the link it opens
  (`http://127.0.0.1:<port>/s/<secret>/`). Every page needs that secret in its address and a
  `127.0.0.1` or `localhost` address. A request without it, or from another website, gets 403.
- It sets no cookie, so no other local server you open in the same browser receives the secret.
- It answers only GET and HEAD and loads nothing from the network.
- It stops after two hours without a visit, or when the Mac logs out.

A trade-off: the link, secret and all, stays in your browser's history. It works only until
that cockpit stops, because each start makes a new secret. Only you can read that history, and
you can read the secret in `cockpit.json` (see Configuration) anyway.

## Tools

The MCP server exposes 20 tools. Sixteen are read-only (`open_cockpit` only starts the local
cockpit page); the four note tools write only a local notes file (your short-lived guidance, see
Configuration). None changes anything on Yahoo.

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
| `open_cockpit` | Starts (or reuses) the local cockpit page with every league, from the cache, and returns its URL |
| `add_note` | Remember guidance on a player until a date: `keep` (never a drop) or `drop_first` |
| `list_notes` | The notes and week builds that still count today |
| `remove_note` | Forget one note or week build |
| `set_week_build` | Punt and strong categories for one matchup, over the season build, until it ends |

## How it works

```mermaid
flowchart LR
    claude["Claude Code / Claude Desktop<br>+ streaming-advisor skill"] <-->|"MCP (stdio)"| server["h2h-advisor<br>MCP server"]
    server <--> advisor["Advisor<br>analysis engine"]
    advisor <--> cache[("SQLite cache<br>TTLs · page counts")]
    advisor --> chrome["Guarded Chrome<br>read-only guard · 4–9 s · daily caps"]
    chrome --> yahoo["Yahoo Fantasy NBA"]
    chrome -.->|"projections = bbm"| bbm["Basketball Monster"]
    advisor -->|"plain GET"| espn["ESPN public API<br>schedule · game logs"]
    refresh["h2h-advisor refresh<br>(terminal, no Claude)"] --> advisor
    cache --> cached["Cache-only advisor<br>no browser · no ESPN"]
    cached --> cockpit["Cockpit page<br>127.0.0.1 · your browser"]
```

Claude calls a tool. The advisor answers from the cache when it is fresh. Otherwise it loads
the pages it needs in a headless Chrome on h2h-advisor's own profile, where every request goes
through the read-only guard. In Yahoo mode the projections come from Yahoo's players pages
and the game schedule from ESPN's public scoreboard; with Basketball Monster, from its
projection pages and the games table of its daily pages. Then it projects the rest of the week
from those projections and the games each player has left, and ranks the moves. Only one Claude session drives the browser at a time.
Other sessions answer from the cache.

The cockpit is a separate process with its own advisor, one that has no browser and no ESPN
source. It runs the same brief and trade analysis on whatever the cache holds, marks every
source past its cache time as stale, and serves the result as plain HTML on 127.0.0.1.
Because it never opens Chrome, it never competes with a Claude session for the browser or uses
up a daily page cap. `h2h-advisor refresh` is the other way round: the tools' own advisor,
guard and caps, run from a terminal to fill the cache.

ESPN is read outside the browser, with no login and nothing about you. Besides the Yahoo-mode
schedule, its public game logs give one signal. Projections lag a role change, so a player
they rate as a throwaway can be playing 25 minutes a night. For the few weakest players that
could be offered as a drop, the advisor reads their last five games' minutes (plain GET to
`site.web.api.espn.com`, cached 6 h per player) and keeps anyone playing at least
`rotation_gain_mpg` above Basketball Monster's projected minutes (in Yahoo mode, his season
average) off the drop list. The endpoint is unofficial: if it fails, the check is skipped with
a notice and everything else works.

<details>
<summary><b>Configuration</b></summary>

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

The cockpit has no settings. While it runs, it keeps its pid, port, secret and start time in
`~/.local/share/h2h-advisor/cockpit.json` (readable only by you), and its errors in
`cockpit.log` beside it, which never records the secret. It removes `cockpit.json` when it stops.

Drop candidates are ranked by rest-of-season value **for the league's build**: the mean of the
category values (Basketball Monster's, or z-scores of Yahoo's projections) over the categories
not punted. A shot-blocker who scores
little is not a throwaway on a punt-points team.

</details>

<details>
<summary><b>Troubleshooting</b></summary>

| Claude says | What it means and what to do |
|---|---|
| **yahoo needs login** / **bbm needs login** | (**bbm** only with `projections = "bbm"`.) The session expired, or the site asked for a captcha or a check. Run `/h2h-advisor:setup`, or `uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login` in a terminal. |
| **browser busy in another session** | Another Claude session (Code or Desktop) is using the browser. You get cached data. Ask again when that session is idle. |
| **&lt;site&gt; answered 403/429/5xx: backing off** / **&lt;site&gt; backed off until** | The site refused or failed a page load. h2h-advisor stops loading from it for 15 minutes and shows cached data meanwhile; `status` shows `backed_off_until`. Ask again later. |
| A brief takes minutes, other questions wait | A brief holds the advisor (and its one browser) while it loads every league's pages, and other tool calls wait until it ends. `status` still answers. If it is too slow, ask about one league at a time. |
| **daily page-load cap reached** | The day's 250 Yahoo or 80 Basketball Monster page loads are used up. You get cached data until the next day. |
| **Yahoo's list of rostered players is unavailable** | Basketball Monster mode only. Who is free normally comes from Yahoo's rosters (every player on no team). The list did not load this time, so it came from Basketball Monster's league view, which only follows Yahoo when you sync it there. An add shown may already be taken. |
| **set bbm_league_id for &lt;league&gt;** | Basketball Monster mode, only with the notice above: the league's name did not match a Basketball Monster league either, so free agents came from Yahoo's first two players pages. The notice lists each Basketball Monster league as `<value> = <name>`. Run `/h2h-advisor:setup` to pick it, or set `bbm_league_id` to that value in the config. |
| **could not read the &lt;page&gt; page** | The site changed its layout and the parser no longer reads it. That piece of data is missing until the parser is updated. |
| The cockpit says **the cockpit shows cached data and loads no pages** | Something it shows is past its cache time or missing, and the cockpit never loads pages. Each source's age is in the league's data table. For fresher numbers run `h2h-advisor refresh` in a terminal, or ask Claude for the brief, then reload the page. |
| The cockpit says **Nothing is cached yet** | No brief has run on this Mac yet. Run `h2h-advisor refresh` or ask Claude for the brief. |
| A league says **No week analysis from the cache** | Something its week needs (the matchup, a roster, the projections) is not cached. Its notices name what. A refresh fills it. |
| Trade ideas say **Not scanned yet** | A page they need (the league's rosters or projections) is not cached. Ask Claude for trade ideas in it, or run `h2h-advisor refresh`. |
| The cockpit link stopped working | The page stops after two hours unused, or at logout. Ask Claude to open the cockpit again, or run `h2h-advisor cockpit`. A copied link from earlier will not work, because each start has a new secret. |
| **That Chrome profile is already open** (from `login`) | The h2h-advisor Chrome is still running. Quit it with Cmd+Q and run `login` again. |
| The tools do not show up | In Claude Code, run `/mcp` to see the server's error. In Claude Desktop, check that both paths in `claude_desktop_config.json` are absolute, then quit and reopen the app. |

</details>

## What it will never do

> [!IMPORTANT]
> h2h-advisor only reads. It will never:
>
> - add, drop, trade or claim players, change lineups or settings, or send messages on Yahoo;
> - change anything on Basketball Monster except the three view controls on the projections
>   pages: the date, the player filter and the league view. Basketball Monster remembers the
>   league view, player filter and date last used, so its site may open on the ones h2h-advisor
>   used last;
> - hide that it is automated or try to get around bot detection: on a login page or captcha it
>   stops and asks you to log in;
> - send your data anywhere else. It talks only to Yahoo Fantasy, Basketball Monster (when it is
>   your source) and ESPN's public NBA API, which it asks for the schedule and game logs only;
> - serve your leagues to anything but your own Mac: the cockpit listens on 127.0.0.1 only, only
>   once you open it, and stops after two hours unused.

## Development

```sh
uv sync
uv run pytest tests/test_service.py -v    # the test files for the code you change
uv run ruff check src tests
```

No test touches a live Yahoo or Basketball Monster site.

Working on it with a coding agent? Start with [`AGENTS.md`](AGENTS.md). Claude Code also loads
`CLAUDE.md` and `.claude/`: `/release`, `/fixture`, a `guard-reviewer` subagent and a ruff hook.
