---
description: Open the h2h-advisor cockpit, every league on one local page as the last refresh generated it, or reuse the one already running
allowed-tools: ["Bash(uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor cockpit)"]
---

# Open the cockpit

Run exactly this with Bash, and nothing else:

```
uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor cockpit
```

It starts the cockpit, or reuses the one running, opens it in the browser and prints its link.
Give the link on its own line. If it printed "no browser could be opened", say to open the link by
hand. The page shows what the last `/h2h-advisor:refresh` generated, and when; it analyses and loads
nothing. For fresher numbers, `/h2h-advisor:refresh`, then reload.

If it exits non-zero, show its error line and stop.
