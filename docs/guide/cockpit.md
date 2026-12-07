# The cockpit: every league on one page

[← README](../../README.md)

Ask Claude to *"open the cockpit"* (or *"show me everything"*), type `/h2h-advisor:cockpit` in
Claude Code, or run it in a terminal:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor cockpit            # opens it in your browser
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor cockpit --no-open  # prints its URL
```

A second ask, or a second `cockpit`, reuses the page already running rather than starting
another.

<p align="center">
  <img alt="The cockpit's home page on three made-up leagues: how many moves to make, one row per league with a meter from as is to with moves, adds left and the next move, then one to-do list across leagues grouped by day" src="../assets/readme/cockpit-home.png" width="100%">
  <br><sub>Made-up leagues, teams and numbers, as in every picture here.</sub>
</p>

**Every page** has a switcher along the top: *All leagues*, then one tab per league. The page
follows your Mac's light or dark mode, and when your deck theme is set up (`[presentation]
theme`, previewed once by `/h2h-advisor:setup`) it takes that theme's colours. When it can't,
its footer says why in one line.

## The home page

It is headed by how many moves you have to make, with the projection source, your
login to each site and the age of the oldest data shown beside it. Below that:

- **One row per league:** the matchup (week, opponent, scoring), and a meter from **as is** to
  **with moves** (the add plan's own total, never recalculated): the win chance in a One Win
  league, expected categories out of the league's categories otherwise. Then adds left, the next
  move, the oldest data's age with a stale count, and a badge for each league's notices.
- **To do:** every move across your leagues, grouped by the day to make it, today's first. Each
  names its league and links to it. It holds the add plan's moves, claims to place now
  (a waiver add must be claimed before he clears), "add if he is still free" moves, IL parks and
  sits. A move your opponent is likely to make too is flagged *contested: make it first*.

## A league's page

<p align="center">
  <img alt="A league page in dark mode, in a made-up green and gold theme: the win chance as is and with moves, each category's win chance as a bar from 50%, and the league's to-do list" src="../assets/readme/cockpit-league-dark.png" width="100%">
</p>

It holds everything for that matchup:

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

## It shows what the last refresh generated

The cockpit analyses nothing and loads nothing: it shows the page the last refresh generated,
so every load is instant, and each page says when that was (*Generated*). It never opens
Chrome or loads a page from Yahoo, Basketball Monster or ESPN, and it changes nothing anywhere:
every move on it is yours to make by hand. Each age on the page is worked out when you load
it, from the fetch times the refresh saved, so it says how old the data is now, and so is its
tag: *due for refresh* once that age is past the source's cache limit, even if it was fresh at
the refresh. *Generated* says how old the page itself is. Notices are as of that refresh: when something shown was past
its cache time or missing, the league says so and how to get fresher numbers. A source with nothing cached reads *never fetched* and counts as stale, never as
fresh. Before the first refresh, or after an update to h2h-advisor, the page says nothing has
been generated yet and to run a refresh.

**Fresh data** comes from a refresh, `/h2h-advisor:refresh` in Claude Code or the command below
in a terminal. It runs the same guarded reads as the tools without Claude, so it costs no
tokens: the rest-of-week brief for every league, then each league's trade ideas, and last it
generates the cockpit from the fresh cache. It loads only what is out of date and counts
against the same daily page caps. Asking Claude for the brief refreshes the cache the tools
read, but not the cockpit, until the next refresh:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor refresh
```

## Only you can reach it

- The page is served on 127.0.0.1 only, on a free port.
- Every page sits under a secret made for each start, in the link it opens
  (`http://127.0.0.1:<port>/s/<secret>/`). Every page needs that secret in its address and a
  `127.0.0.1` or `localhost` address. A request without it, or from another website, gets 403.
- It sets no cookie, so no other local server you open in the same browser receives the secret.
- It answers only GET and HEAD and loads nothing from the network.
- It stops after two hours without a visit, or when the Mac logs out.

A trade-off: the link, secret and all, stays in your browser's history. It works only until
that cockpit stops, because each start makes a new secret. Only you can read that history, and
you can read the secret in `cockpit.json` (see [Configuration](configuration.md)) anyway.
