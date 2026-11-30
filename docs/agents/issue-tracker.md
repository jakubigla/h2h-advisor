Tracker: GitHub (engineering-loop's github.md)

## Settings

The loop's label and board facts, a block `mise run loop:approvals`,
`mise run setup:github` (the labels) and the loop's board moves read; the
engineering loop's SKILL.md § Settings has every key. It is YAML, each section
`name: text` lines; a section or key the loop doesn't know is refused, naming
it. Uncomment an optional section to use it.

- `components`: where a change lands, each an `area:` label (`area:<name>`
  or the bare name) and what it covers. Every issue carries at least one. Edit
  the list to the project's parts; `mise run setup:github` creates each label.
- `categories`: optional, categories beyond the method's four (`kind:bug`,
  `kind:enhancement`, `kind:chore`, `kind:documentation`), each `kind:<name>`
  and what it means.
- `labels`: optional, labels this project adds beyond the pack's, each in
  full and what it means.
- `renames`: optional, labels to rename in place so every issue keeps them,
  the old name then the new, such as `frontend: area:web`. The pack's own
  renames (`bug`, `enhancement`, `chore` and `documentation` to their `kind:`
  names) need no line.
- `board`: the board column each loop column shows in. Rename the right side
  to the board's own column; several loop columns may share one, and a loop
  column left out keeps its own name.

```yaml
components:
  area:server: the MCP tools in `server.py` and their orchestration in `service.py`
  area:analysis: the maths under `analysis/` (projection, win odds, streamers, outlook, build)
  area:sources: the Yahoo, Basketball Monster and ESPN URLs, parsers and fetching, and the schedule
  area:guard: the read-only guard, the browser session and the rate limits under `browser/`
  area:skills: the plugin skills under `skills/`, their references and evals
  area:tests: the tests and sanitized fixtures under `tests/`
  area:tooling: mise tasks, git hooks, CI workflows, the release and agent configuration
  area:docs: the README and the docs outside `docs/agents/`

# categories:
#   kind:ops: runbooks and alerts.

# labels:
#   customer-reported: filed from a support ticket.

# renames:
#   frontend: area:web

board:
  Intent: Intent
  Needs owner: Needs owner
  Ready: Ready
  Build: Build
  Verify: Verify
  Sign-off: Sign-off
  Done: Done
```

## Never on GitHub

Live fantasy data and anything that identifies a person or an account: real league ids, team or manager
names, emails, cookies, crumbs, `__VIEWSTATE` or other tokens, raw saved pages, and screenshots of a league. Write
synthetic ids and names instead (as the sanitized fixtures do), and attach a page only after
`scripts/sanitize_fixture.py`.
