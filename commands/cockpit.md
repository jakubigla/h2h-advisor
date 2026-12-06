---
description: Open the h2h-advisor cockpit, every league on one local page from the cache, or reuse the one already running
allowed-tools: ["Bash(uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor cockpit)"]
---

# Open the cockpit

Run exactly this with Bash, and nothing else:

```
uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor cockpit
```

It starts the cockpit, or reuses the one running, opens it in the browser and prints its link.
Give the link on its own line. If it printed "no browser could be opened", say to open the link by
hand. The page reads only the cache and loads nothing: for fresher numbers, `/h2h-advisor:refresh`.

If it exits non-zero, show its error line and stop.
