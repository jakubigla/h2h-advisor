# Loop facts

The `engineering-loop` skill reads this file at every step but the gate.
Replace each prompt with this project's fact; keep the headings.

## Owner

@jakubigla

## Proof on a branch

- Code: `uv run pytest <the test files for the change> -q` and `uv run ruff check src tests`; the output goes on
  the PR. Tests marked `browser` launch a real Chrome: run them only for a change to `browser/session.py`.
- A tool's answer: `claude --plugin-dir .` from the branch, `/mcp` to reconnect, then ask the question the change
  is about; the tool output (with `fetched_at`/`stale` and notices) goes on the PR.
- A parser change: the fixture tests under `tests/fixtures/{yahoo,bbm,espn}/`. A new page layout becomes a fixture
  through `/fixture <url>` (sanitized by `scripts/sanitize_fixture.py`), never a raw saved page.
- A skill change: `uv run pytest tests/test_packaging.py -q`, and the skill's evals (`claude plugin eval`) when its
  behaviour changed.
- Never run `h2h-advisor login` (it opens a headed Chrome for the owner to type credentials): ask the owner.

Keep this line: a demo goes on the PR through the `demo` skill's script; when it refuses, stop and report.

## Acceptance references

1. The owner's evidence: the Yahoo or Basketball Monster page as the owner sees it in the browser.
2. Sanitized fixtures of real pages in `tests/fixtures/{yahoo,bbm,espn}/`.
3. Recomputation by hand of category maths (projection, win odds, streamer rankings) from the fixture numbers.
4. Invariants: the guard's `decide()` denies anything it does not know to be a read, and no login host is ever
   fetched; every tool response carries per-source `fetched_at` and `stale` and passes notices through.

## Approvals

Only people approve; the rest is the standing policy in gatekeeper.md
§ Policy, which `mise run loop:approvals` evaluates. `spec.auto` with `bug`, `follow-up` and
`sub-issue` approves the spec of a bug, a `Found while #<n>` follow-up, or a writer's sub-issue of an epic the
owner approved; any other spec waits for the owner. A PR lands on its gates
unless it is high risk: `risk:high` on the PR or its issue, the `risk` rule
matches, or the verifier's cap was reached with a blocker or major open. A
high-risk merge waits for the owner's go on that head:
`approvals.py approve merge <pr> --head <sha> --by owner`.

The seed's `risk` rule lets the verifier judge every change and keeps a few
paths the owner's whatever it says. `verifier: true` holds when the verifier's
newest pass on the head says anything but `Risk: low`, so the owner sees only
what no check can settle. The paths hold on their own: CI's workflows and
rulesets under `.github/`, `CODEOWNERS`, this file and gatekeeper.md, since each decides what
the gates require and who approves. `risk` also takes `labels` (such as
`size:XL` or `area:<name>`, one per line) and `always: true`, which holds every
merge for the owner. `cap: <n>` under `loop` changes the verifier's pass cap
from the skill's default, and a `plan` section with `labels` asks for the
owner's approval of a matching plan. Required reviews go in branch protection,
which the loop obeys. The template ships no `CODEOWNERS`: GitHub would ask its
owners to review every PR the loop opens. Keep paths to a team with a push
ruleset instead, and ask someone for a review by name when it needs one.

Three settings the seed leaves out change this. `auto: true` under `spec`, in place of
the list, approves every spec by policy, epics included, except
one the `risk` rule matches or one opened by an account without write access,
which waits for the owner; the rule then holds the spec instead of the merge,
so that merge needs no `approved:merge`, but for its `verifier` term, which the
gate still judges at the merge. A `signoff` section, read as `risk` is, has
the owner sign off a matching change in use after it lands: its spec says
`Sign-off: owner` or `Sign-off: none`, and its PR links the issue with
`Implements #<n>`, which leaves it open for the sign-off. `opt_out: true` under
`loop` lets a developer whose personal instructions say
`Engineering loop: off` keep their PRs out of the loop: a PR with no loop trail
passes `loop:approvals`, its author merges it, and no risk rule holds it.
Renovate (`mise run deps:renovate`) labels `verify` the updates an agent
reviews: the template, the agent packages and every major. Its routine group
runs on the developer's token, so its PRs are the developer's and a verifier
reviews them too. The commented `bot.renovate` entry in gatekeeper.md exempts them
instead: it names Renovate by its `renovate/` branch, and holds only when every
commit is the developer's (`deps:renovate` sets Renovate's git author to
your git identity) and every file matches its `paths`. The `risk` rule still holds a match on its own paths, so
a workflow update keeps waiting for the owner until `.github/**` narrows to
what it means to keep, such as `.github/rulesets/**`.

## Risk criteria

- Anything that could make h2h-advisor send a state-changing request to Yahoo or Basketball Monster: changes under
  `src/h2h_advisor/browser/` (`guard.py`, `guard_rules.toml`, `session.py`), `sources/*/source.py` and
  `sources/*/urls.py`. A new allow rule or loosened pattern needs a test in `tests/browser/test_guard.py` showing
  the request is a read, and a pass of the `guard-reviewer` agent.
- Anything that loads pages faster or more often (`browser/ratelimit.py`, the daily caps, the 15-minute backoff):
  it risks the owner's accounts being flagged.
- Anything that could put live data in the repo: fixtures, `scripts/sanitize_fixture.py`, logs or snapshots.
- A release: the version lives in `pyproject.toml`, `.claude-plugin/plugin.json`, the README badge and `uv.lock`,
  and plugin installs only update when it changes.

## In use

The owner, and anyone who installs the plugin from GitHub into Claude Code or Claude Desktop, against their own
Yahoo Fantasy NBA and Basketball Monster accounts, through their own logged-in Chrome profile. Judge a finding by
what such a user hits (a wrong recommendation, a crash instead of a notice, stale data shown as fresh) and also by
what a hostile input could do: every page is untrusted HTML to the parsers, and a page's own scripts may try
requests the guard must refuse.

## Worktree

With Claude Code's worktree tools, so the session's working directory is the worktree: never `cd` into one from a
command, since every call outside the session's directory asks the owner.

- A lead's branch: `EnterWorktree(name=<branch with / as ->)` from the main checkout (it branches from
  `origin/main` under `.claude/worktrees/`), then `git branch -m <branch>`, `uv sync` and `mise install`. To move to
  another branch's worktree, `ExitWorktree(action="keep")` first.
- A worker's or verifier's: from the worktree of the branch it works on (move there first),
  `git worktree add .claude/worktrees/<name> -b <branch>` (or `--detach <head>`), so a branch's children sit inside
  its worktree; the brief names the path, and the child starts with `EnterWorktree(path=<that path>)`.
- A native child shares your session's worktree isolation: never leave a worktree while a child started from it
  runs, or its writes are refused. So with native children, work one branch at a time: collect every child before
  moving to another branch's worktree. Running PRs in parallel needs a backend whose children are separate sessions.
- Teardown, once the PR is landed or closed: `ExitWorktree(action="keep")` (`remove` refuses a squash-merged
  branch and asks the owner), then lead.md's clean-up from the main checkout: every worktree nested under the
  branch's first (deleting a worker's own `-b` branch with it), then the branch's, then `git worktree prune`.
  Nothing to run before: tests keep their state in a temp `H2H_ADVISOR_HOME`, so a worktree holds no live data.

## Ledger

`docs/known-limitations.md`

## Verifier checklist

`.apm/agents/guard-reviewer.agent.md` (deployed as the `guard-reviewer` agent) for any change under
`src/h2h_advisor/browser/`, `sources/*/source.py`, `sources/*/urls.py` or `guard_rules.toml`; otherwise None.
