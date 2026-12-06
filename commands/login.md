---
description: Log in to Yahoo Fantasy (and Basketball Monster when it is the projection source) in h2h-advisor's own plain Chrome window
allowed-tools: ["Bash(uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor login)"]
disable-model-invocation: true
---

# Log in

Typing this command is the user's OK to open the login window. Only the user can start it:
Claude cannot invoke it on its own.

1. Tell the user, before running anything:

   > A plain Google Chrome window will open with Yahoo Fantasy. Log in by hand (Google sign-in
   > works there), then quit that Chrome with **Cmd+Q** (closing the window is not enough on
   > macOS). The cookies stay in h2h-advisor's own Chrome profile.

   When the h2h-advisor `status` tool says `projections` is `bbm`, the window opens Basketball
   Monster too: say so, and ask them to log in to both.

2. Run exactly this with Bash, with `run_in_background: true` (it waits until Chrome quits, which
   can take minutes), and nothing else:

   ```
   uv run --directory ${CLAUDE_PLUGIN_ROOT} h2h-advisor login
   ```

3. When it exits, check: `list_leagues(refresh=true)` (one Yahoo page), then `status()`;
   `sites.yahoo.logged_in` must be `true`. Say which sites are logged in.

"That Chrome profile is already open": the h2h-advisor Chrome is still running; ask the user to
quit it with Cmd+Q, then run `/h2h-advisor:login` again. Never type credentials or drive the
window yourself.
