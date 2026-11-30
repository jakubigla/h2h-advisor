---
applyTo: "**"
description: What h2h-advisor is, its read-only and freshness promises, and where the code lives
---

# h2h-advisor overview

Guide for coding agents working on h2h-advisor. Users install it through `README.md`. These
instructions are for changing it.

## What this is

A **read-only** fantasy basketball advisor shipped as a Claude Code plugin:

- An MCP server (`src/h2h_advisor/server.py`) over a stdio transport, started by `.mcp.json`.
- Three plugin skills: `skills/streaming-advisor/` (answers), `skills/trade-advisor/` (trade ideas)
  and `skills/setup/` (login and config).
- Data comes from Yahoo Fantasy NBA and Basketball Monster, loaded in a guarded headless Chrome
  (Playwright), plus ESPN's public game-log API for recent minutes.

The product promise is that it **never changes anything** on Yahoo or Basketball Monster. Treat
any change that could weaken that promise as a security change.

- **Every response is honest about freshness.** Keep `fetched_at`/`stale` and notices flowing
  through to tool output. The skills rely on them.

## Map

| Path | What lives there |
|---|---|
| `server.py` | MCP tool definitions. Thin: validates args, calls `service.py`. |
| `service.py` | The `Advisor`: orchestrates sources, cache, notes and analysis per tool call. |
| `analysis/` | Pure maths: `projection` (rest-of-week), `categories` (win odds), `streamers` (rankings, beam-search `plan_adds`), `outlook`, `build` (punt/strong categories), `trades` (1-for-1 trade proposals). |
| `sources/yahoo`, `sources/bbm` | `urls.py` builds URLs, `parsers.py` turns HTML into models (no I/O), `source.py` fetches through the browser. |
| `sources/espn.py`, `sources/schedule.py` | ESPN minutes check; the week's game schedule. |
| `browser/guard.py` + `guard_rules.toml` | **The read-only guard.** A pure `decide()` for every outgoing request. Deny by default. |
| `browser/session.py`, `browser/ratelimit.py` | One Chrome per machine, 4–9 s between loads, daily page caps, 15-minute backoff. |
| `cache.py`, `notes.py`, `config.py`, `paths.py` | SQLite cache with TTLs, notes JSON, `config.toml`. Every path hangs off `paths.home()`. |
| `skills/*/SKILL.md` + `references/` + `evals/` | Plugin skills, their lookup files, `claude plugin eval` cases. |
| `scripts/sanitize_fixture.py` | Strips tokens, emails and manager or team names from a saved page before it becomes a fixture. |
