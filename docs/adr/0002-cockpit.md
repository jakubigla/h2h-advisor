# 2. The cockpit is an on-demand localhost server with a cache-only advisor

- Status: accepted
- Spec: issue #156

## Context

Each advisor answers inside one conversation: the all-leagues brief is console text, a league's
game plan is a deck, and trade ideas come on request. The owner asked for "a cockpit where I can
have one view of all advisors for all my h2h leagues": every league's matchup, add plan, sits,
upgrades and trade ideas in one place, with one list of what to do.

Two questions decide its shape: where the page lives, and where its data comes from.

Where it lives:

1. **A static HTML file** written after each brief. No listener, but it is only as fresh as the
   last brief that wrote it, and a file page cannot rebuild itself from the cache.
2. **A listener inside the MCP server.** The MCP server is started per Claude session over stdio
   and holds the browser; a socket there would live and die with a session and sit next to the
   one process that loads pages.
3. **An on-demand server in its own process**, as the owner's lineup agent does for its cockpit,
   started when asked and gone when unused.

Where its data comes from:

1. **The normal advisor**, loading what is stale on each page view. Every view could open Chrome,
   fight a Claude session for the browser and spend the daily page caps.
2. **A cache-only advisor**: the same analysis over what the tools already cached.

## Decision

An on-demand localhost server with a cache-only advisor. `h2h-advisor cockpit` and the
`open_cockpit` tool reuse a server that answers, else start one detached
(`python -m h2h_advisor.cockpit`, its own session), and open it in the default browser.

- **Bound to 127.0.0.1 on a free port.** Every page lives under `/s/<token>/`, a random token
  made for each start: the launcher opens `http://127.0.0.1:<port>/s/<token>/`, and every link
  on a page is built from that prefix. A path without it (compared in constant time) gets 403,
  except `/ping?nonce=`, which answers only an HMAC of the nonce under the token (the
  launcher's check, below). No response sets a cookie: browsers send a cookie for 127.0.0.1 to
  every port there, so a cookie would reach any other local server the browser visits (#158),
  and a path reaches only this one. `Referrer-Policy: no-referrer` keeps the path out of any
  request a page link starts, and the server logs no request line. Every request needs a Host
  of `127.0.0.1:<port>` or `localhost:<port>` (no DNS rebinding), else 403, as is a request the
  browser marks cross-site. GET and HEAD only; any other method is 405.
- **The trade-off of a secret in the path:** it sits in the browser's history for that start.
  Anyone who can read that history is the same user, who can read `cockpit.json` anyway, and
  the secret changes on every start.
- **Gone when idle:** it exits after 2 hours without a request, or on SIGTERM. Its pid, port,
  token and start time sit in `<data>/cockpit.json` (mode 0600), removed when it exits. The
  launcher reuses it only when that pid is alive and the server proves it holds the token: it
  answers the launcher's nonce with an HMAC under the token, so the token is never sent to
  whatever holds the port.
- **Server-side pages**, standard library only (`http.server`), every value escaped, one inline
  stylesheet under a per-response CSP nonce, no script, nothing fetched from the network. The CSP
  blocks `style` attributes, so positions (meters, bars) are classes whose rules the page's own
  sheet carries. The owner's `[presentation] theme` colours the pages from its cached theme
  file (#170): only six-digit hex colours and plain font names are taken from it, the fonts
  are asked for by local name only. A bad font name falls back to the system font, any other
  bad value to the default look, and the footer says why in one line.
- **A cache-only advisor** (`Advisor.cached`): its session factory refuses to open a browser, it
  has no ESPN source, and it never fetches, so every source is served from the cache with its
  `stale` flag and a notice naming `h2h-advisor refresh`. `Advisor.cockpit` reuses the brief and
  trade code paths (no new analysis), one call per league so each league keeps its own ages and
  notices, and builds one to-do list dated as the skills date moves. The model is kept for a
  minute between page loads.
- **Fresh data comes from the usual paths:** a brief in Claude, or `h2h-advisor refresh`, which
  runs the brief for every league over the rest of the week and then each league's trade ideas
  through the normal advisor, its guard, rate limits and daily caps.

## Consequences

- Nothing listens on the Mac unless the owner opened the cockpit in the last two hours.
- The cockpit can never open Chrome, load a page or spend a daily cap; the read-only guard, its
  rules, the session and the rate limits are unchanged.
- The page is as fresh as the cache. Trade ideas show only when the pages they need are cached,
  else "not scanned yet"; a league with nothing cached shows its "no cached data" notices.
- Writing anything from the page (notes, week builds) stays with Claude's tools.
