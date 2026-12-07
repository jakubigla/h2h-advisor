---
description: Fill h2h-advisor's cache for every league (briefs and trade ideas) through the guarded browser, without spending tokens on the answers, then generate the cockpit
allowed-tools: ["Bash(uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor refresh)"]
disable-model-invocation: true
---

# Refresh the cache

Runs `h2h-advisor refresh`: every league's rest-of-week brief, then each league's trade ideas,
through the same read-only guard, rate limits and daily page caps as the tools. It loads only what
is past its cache age. Nothing changes on Yahoo or Basketball Monster. Only the user can start
it, since it holds the browser and spends the day's page loads.

1. Say in one line that it can take a few minutes, since pages load one at a time at a polite pace.
2. Run exactly this with Bash, with a 600000 ms timeout, and nothing else:

   ```
   uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor refresh
   ```

3. Report, briefly:
   - how many leagues it refreshed, from its `brief n/N` and `trade ideas n/N` lines;
   - every `notice:` line, in plain words. "browser busy in another session" means another Claude
     session holds the browser, so it loaded nothing new: say so and do not run it again;
     "<site> needs login" means `/h2h-advisor:login`;
   - page loads used today against the daily caps, from the h2h-advisor `status` tool;
   - that it generated the cockpit (its `cockpit generated` line; a `notice:` says when it could
     not), so an open cockpit shows the new numbers on reload, or `/h2h-advisor:cockpit` opens it.

If it exits non-zero, show its error line and stop: a broken `config.toml` is fixed with
`/h2h-advisor:setup`. Never retry it in a loop.
