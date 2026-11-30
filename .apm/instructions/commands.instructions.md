---
applyTo: "**"
description: Project commands, which tests to run, and commands an agent must never run
---

# Commands

```sh
uv run pytest tests/test_service.py -q         # run the test file(s) for the code you changed
uv run pytest tests/test_service.py -k notes   # or narrower
uv run ruff check src tests                    # lint (must be clean)
uv run h2h-advisor serve                       # MCP server on stdio
uv run h2h-advisor discover <url>              # save a page's HTML for parser work
```

- Run only the tests for what you changed, never the whole suite. Tests marked `browser` launch a
  real Chrome: skip them unless you changed `browser/session.py`.
- **Never run `h2h-advisor login`.** It opens a headed Chrome for a human to type credentials.
  Ask the user to run it.
