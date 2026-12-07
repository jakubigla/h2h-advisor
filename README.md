<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/readme/banner-dark.svg">
    <img alt="h2h-advisor: your H2H 9-cat fantasy NBA advisor, read-only, inside Claude" src="docs/assets/readme/banner-light.svg" width="100%">
  </picture>
</p>

<p align="center">
  <img alt="version 0.12.0" src="https://img.shields.io/badge/version-0.12.0-c2410c?style=flat-square">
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
  <a href="#what-you-can-ask">What you can ask</a> ·
  <a href="docs/guide/cockpit.md">The cockpit</a> ·
  <a href="docs/guide/decks.md">Slide decks</a> ·
  <a href="#docs">Docs</a> ·
  <a href="#what-it-will-never-do">What it will never do</a>
</p>

<p align="center">
  <img alt="The cockpit's home page on three made-up leagues: how many moves to make, one row per league with a meter from as is to with moves, adds left and the next move, then one to-do list across leagues grouped by day" src="docs/assets/readme/cockpit-home.png" width="100%">
</p>

<table>
  <tr>
    <td width="50%" valign="top"><b>Every league on one page.</b> The cockpit opens in your browser with each league's outlook, its next move and one to-do list for all of them. <a href="docs/guide/cockpit.md">More</a></td>
    <td width="50%" valign="top"><b>Or a slide deck per matchup</b>, in a theme you name in plain words: a club, colours or a mood. <a href="docs/guide/decks.md">More</a></td>
  </tr>
  <tr>
    <td valign="top"><img alt="A league page in dark mode, in a made-up green and gold theme: the win chance as is and with moves, each category's win chance as a bar from 50%, and the league's to-do list" src="docs/assets/readme/cockpit-league-dark.png" width="100%"></td>
    <td valign="top"><img alt="Four slides of a made-up matchup deck in green and gold: the cover with the win chance as is and with the plan, the category scoreboard, the two-move add plan, and the move list to make on Yahoo" src="docs/assets/readme/deck.png" width="100%"></td>
  </tr>
</table>

<p align="center"><sub>Every picture here uses made-up leagues, teams and numbers.</sub></p>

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

**4.** Run `/h2h-advisor:refresh`. It loads every league into the cache without spending tokens
and generates the cockpit.

**5.** Ask: *"how am I doing in all my leagues?"*, or *"open the cockpit"* to see every league on
one page as that refresh left it.

Using Claude Desktop, or want the details? See [Install](docs/guide/install.md).

## What you can ask

- *"How am I doing in all my leagues?"*
- *"Who should I stream for the rest of the week in my big-man league?"*
- *"Which categories should I chase and which should I punt this week?"*
- *"Find me a fair trade in my main league: who should I sell high?"*
- *"Open the cockpit."*

Claude answers with options, not verdicts: the add, the drop, which days the pickup plays, the
categories it moves and the adds you would have left. You make every move and offer every trade
in Yahoo yourself. [More you can ask](docs/guide/asking.md).

**Slash commands** in Claude Code: `/h2h-advisor:refresh` fills the cache for every league
without spending tokens on answers and generates the cockpit, `/h2h-advisor:cockpit` opens what
the last refresh generated, `/h2h-advisor:login`
logs you in again, and `/h2h-advisor:setup` changes your settings.

## Why h2h-advisor

<table>
  <tr>
    <td width="33%" valign="top"><b>🛡️ Read-only by construction</b><br><sub>A request guard blocks every add, drop, trade, claim, lineup and settings request before it leaves the browser. No tool can navigate, click or type.</sub></td>
    <td width="33%" valign="top"><b>🐢 Polite to the sites</b><br><sub>One page at a time, 4–9 s between loads, daily caps of 250 Yahoo and 80 Basketball Monster page loads.</sub></td>
    <td width="33%" valign="top"><b>🗄️ Cached</b><br><sub>Matchups and rosters for 20 min, free agents 60 min, daily projections 3 h, rest-of-season 12 h, settings 7 days. A repeat question opens no browser.</sub></td>
  </tr>
  <tr>
    <td valign="top"><b>🏀 All leagues in one prompt</b><br><sub>One call covers the week outlook, top streamers, upgrades and waiver claims for every league, and the cockpit, which each refresh generates, shows them all on one local page with one to-do list.</sub></td>
    <td valign="top"><b>📅 This week vs Long-term</b><br><sub>Streaming options for the days left are kept apart from rest-of-season upgrades.</sub></td>
    <td valign="top"><b>🎯 Plays your format</b><br><sub>Ranks moves by expected categories won, or by the chance of winning the matchup in One Win leagues. Respects your build and never-drop list.</sub></td>
  </tr>
  <tr>
    <td valign="top"><b>⏳ Waivers labelled</b><br><sub>A waiver player is never shown as an immediate add: "on waivers, clears &lt;date&gt;", a claim or bid in FAB leagues, next to the best free agent you can add now.</sub></td>
    <td valign="top"><b>🕒 Honest about data age</b><br><sub>Every answer says how old the numbers from each source are and flags stale ones.</sub></td>
    <td valign="top"><b>🏠 Local</b><br><sub>Runs on your Mac. Your cookies, cache and config stay there.</sub></td>
  </tr>
</table>

## Docs

| | |
|---|---|
| [Install](docs/guide/install.md) | What you need, Claude Code, Claude Desktop, and logging in |
| [Yahoo or Basketball Monster](docs/guide/projections.md) | Where the projections come from, and what Yahoo mode gives up |
| [What you can ask](docs/guide/asking.md) | Questions to try, and how Claude answers |
| [The cockpit](docs/guide/cockpit.md) | Every league on one local page: what it shows, fresh data, who can reach it |
| [Slide decks](docs/guide/decks.md) | Answers as a themed deck per matchup |
| [Configuration](docs/guide/configuration.md) | `config.toml`, notes and week builds |
| [Tools](docs/guide/tools.md) | The MCP server's 20 tools |
| [How it works](docs/guide/how-it-works.md) | The pieces, the cache, the guarded browser and ESPN |
| [Troubleshooting](docs/guide/troubleshooting.md) | What each message means and what to do |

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
