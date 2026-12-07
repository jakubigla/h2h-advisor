# 3. The cockpit shows a snapshot the refresh generates

- Status: accepted
- Spec: issue #190
- Supersedes, in [ADR 0002](0002-cockpit.md): where the pages' model comes from and when it is
  built. The server, its token, its guards and its idle exit stand as ADR 0002 decided them.

## Context

ADR 0002 built the cockpit's model on a page load, with a cache-only advisor, and kept it for a
minute. Building it analyses every league (briefs, add plans, sits, trade ideas): tens of
seconds on five leagues. A page load after the minute, or after a notes change, waited for
that. The owner asked for a local page that answers "in milliseconds like all local html
pages", and decided that the cockpit analyses nothing, ever.

## Decision

- **`h2h-advisor refresh` is the only thing that generates the cockpit.** At its end it builds
  the model with the same cache-only advisor (`model.build`) and saves it to
  `<data>/cockpit-model.pickle`: mode 0600, written to a temp file and `os.replace`d, so a
  server never reads half a file and a failed save leaves the last snapshot in place. A failed
  generate is a refresh notice, never a failed refresh.
- **The server only loads the snapshot.** Each request stats the file and re-reads it when its
  modification time changed, then renders it. A request never builds, never calls the advisor
  and never analyses.
- **No usable snapshot is a page, not an error:** none yet, one from another version of
  h2h-advisor, or one that cannot be read each say why and to run `/h2h-advisor:refresh`.
- **Each page says when the snapshot was generated** (*Generated*). Data ages are worked out
  when the page is served, from the fetch times the snapshot holds, so they say how old the
  data is now, and so are the *fresh* and *due for refresh* tags beside them: a source is due
  once its age now is past its cache limit. Notices are as of the refresh.
- **The snapshot is tied to the package version.** The server's state file records its
  version, and the launcher stops a server of another version (one left running across an
  update) and starts this one's. A request answered with "another version's snapshot" does
  not count as use, so reloads never keep an old server alive.
- **A pickle** is safe enough here: the file sits in the owner's data folder, beside the
  cache, `config.toml` and the Chrome profile with the session cookies. Anyone who can plant a
  file there already holds the account.

## Consequences

- Every page load takes milliseconds, whatever the number of leagues.
- The cockpit is as fresh as the last refresh, not the cache: a brief in Claude, a new note,
  a week build or a theme change shows up only after the next refresh.
- Each refresh takes longer by one cache-only analysis of every league.
- After installing or updating h2h-advisor, the cockpit shows nothing until the first refresh.
