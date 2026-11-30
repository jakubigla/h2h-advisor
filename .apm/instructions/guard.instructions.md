---
applyTo: "src/h2h_advisor/{browser,sources}/**"
description: The read-only request guard - deny by default, test every new allow rule, review with guard-reviewer
---

# The read-only guard

- **Guard first.** The guard denies when in doubt. Do not add an allow rule, loosen a pattern or
  bypass `decide()` without a test in `tests/browser/test_guard.py` that shows the new request is
  a read. Login hosts are never fetched.
- The `guard-reviewer` subagent reviews a diff for anything that could make a request change state.
  Use it on any change under `browser/` or `sources/*/source.py`.
