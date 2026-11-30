---
applyTo: "**"
description: No live data in the repo - every fixture is sanitized before it is committed
---

# Fixtures and live data

- **No live data in the repo.** Every fixture goes through `scripts/sanitize_fixture.py`. No real
  league ids, team or manager names, emails, cookies, crumbs or `__VIEWSTATE`.
