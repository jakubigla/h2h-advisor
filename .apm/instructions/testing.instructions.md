---
applyTo: "tests/**"
description: Keep tests hermetic - no live sites, saved fixtures only, a temp H2H_ADVISOR_HOME
---

# Testing

- No test touches a live site. Keep it that way: parsers are tested against saved fixtures in
  `tests/fixtures/{yahoo,bbm,espn}/`.
- **Tests stay hermetic.** The autouse fixture in `tests/conftest.py` points `H2H_ADVISOR_HOME` at
  a temp dir. Never read the real `~/.config/h2h-advisor` or `~/.local/share/h2h-advisor`.
  Without it, `paths.home()` raises `RealHomeInTests` under pytest: a test run outside `tests/`
  (a probe, `--noconftest`) sets `H2H_ADVISOR_HOME` itself.
