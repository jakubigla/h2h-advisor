# How it works

[← README](../../README.md)

```mermaid
flowchart LR
    claude["Claude Code / Claude Desktop<br>+ streaming-advisor skill"] <-->|"MCP (stdio)"| server["h2h-advisor<br>MCP server"]
    server <--> advisor["Advisor<br>analysis engine"]
    advisor <--> cache[("SQLite cache<br>TTLs · page counts")]
    advisor --> chrome["Guarded Chrome<br>read-only guard · 4–9 s · daily caps"]
    chrome --> yahoo["Yahoo Fantasy NBA"]
    chrome -.->|"projections = bbm"| bbm["Basketball Monster"]
    advisor -->|"plain GET"| espn["ESPN public API<br>schedule · game logs"]
    refresh["/h2h-advisor:refresh or h2h-advisor refresh<br>(no Claude analysis)"] --> advisor
    refresh --> cached["Cache-only advisor<br>no browser · no ESPN"]
    cache --> cached
    cached --> snapshot["Generated cockpit<br>cockpit-model.pickle"]
    snapshot --> cockpit["Cockpit page<br>127.0.0.1 · your browser"]
```

Claude calls a tool. The advisor answers from the cache when it is fresh. Otherwise it loads
the pages it needs in a headless Chrome on h2h-advisor's own profile, where every request goes
through the read-only guard. In Yahoo mode the projections come from Yahoo's players pages
and the game schedule from ESPN's public scoreboard; with Basketball Monster, from its
projection pages and the games table of its daily pages. Then it projects the rest of the week
from those projections and the games each player has left, and ranks the moves. Only one Claude session drives the browser at a time.
Other sessions answer from the cache.

A refresh (`/h2h-advisor:refresh`, or `h2h-advisor refresh` in a terminal) runs the tools' own
advisor, guard and caps to fill the cache, then generates the cockpit: an advisor with no
browser and no ESPN source runs the same brief and trade analysis on what the cache holds,
marks every source past its cache time as stale, and saves the result. The cockpit is a
separate process that only serves that saved result as plain HTML on 127.0.0.1, so it answers
at once and never analyses, opens Chrome, competes with a Claude session for the browser or
uses up a daily page cap.

ESPN is read outside the browser, with no login and nothing about you. Besides the Yahoo-mode
schedule, its public game logs give one signal. Projections lag a role change, so a player
they rate as a throwaway can be playing 25 minutes a night. For the few weakest players that
could be offered as a drop, the advisor reads their last five games' minutes (plain GET to
`site.web.api.espn.com`, cached 6 h per player) and keeps anyone playing at least
`rotation_gain_mpg` above Basketball Monster's projected minutes (in Yahoo mode, his season
average) off the drop list. The endpoint is unofficial: if it fails, the check is skipped with
a notice and everything else works.
