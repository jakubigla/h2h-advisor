# Install

[← README](../../README.md)

- [Prerequisites](#prerequisites)
- [Install in Claude Code](#install-in-claude-code)
- [Install in Claude Desktop](#install-in-claude-desktop)
- [Logging in](#logging-in)

## Prerequisites

- **macOS.** Login and the browser use the Mac build of Google Chrome.
- **Google Chrome** in `/Applications`. If it lives elsewhere, set `H2H_ADVISOR_CHROME` to its
  binary. h2h-advisor drives your installed Chrome, so there is no Playwright browser to download.
- **[uv](https://docs.astral.sh/uv/).** It installs Python 3.12 and the dependencies the first
  time the server or a command runs.
- **A Yahoo Fantasy NBA account** with one or more head-to-head category leagues.
- **A Basketball Monster membership: optional.** Without one, h2h-advisor uses Yahoo's own
  projections, the default. See [Yahoo or Basketball Monster](projections.md).

## Install in Claude Code

**1. Get the code.** Clone or copy the repository to a permanent folder (`git clone <url>` once
it is published). A plugin installed from a local folder is read from that folder, so do not move
or delete it afterwards.

**2. Add the marketplace and install the plugin.** The repository is its own single-plugin
marketplace:

```sh
claude plugin marketplace add /absolute/path/to/h2h-advisor
claude plugin install h2h-advisor@h2h-advisor
```

On Claude Code 2.1.275 or later you can do both in one step:

```sh
claude plugin install h2h-advisor --marketplace /absolute/path/to/h2h-advisor
```

Once the repository is published on GitHub, use its `owner/repo` in place of the path.

**3. Set it up.** Start Claude Code and run:

```text
/h2h-advisor:setup
```

The setup skill checks uv and Chrome, asks whether you use Basketball Monster, opens the login
window (only after you agree), lists your leagues, asks about never-drop players, builds and
stream slots, and shows you the whole config
file before it writes anything. Run it again any time to change something.

**Check it works:** ask *"how am I doing in all my leagues?"*. You should get a status table for
each league, with how old the data from each source is.

## Install in Claude Desktop

Claude Desktop needs two pieces: the MCP server, added by hand in its config file, and the
plugin, uploaded for its skills. A plugin's local server does not run in Desktop chat, which
is why the server goes in the config file.

**1. Get the code** to a permanent folder, as for Claude Code, and find the absolute path of uv
(Desktop does not see your shell's `PATH`):

```sh
which uv
```

**2. Add the MCP server.** In Claude Desktop open **Settings → Developer → Edit Config**. This
opens `~/Library/Application Support/Claude/claude_desktop_config.json`. Add `h2h-advisor` under
`mcpServers`, with absolute paths for both uv and the repository:

```json
{
  "mcpServers": {
    "h2h-advisor": {
      "command": "/opt/homebrew/bin/uv",
      "args": ["run", "--directory", "/absolute/path/to/h2h-advisor", "h2h-advisor", "serve"]
    }
  }
}
```

Use the path `which uv` printed. If the file already has other servers, add the `h2h-advisor`
entry next to them. Then quit Claude Desktop completely (Cmd+Q) and open it again.

**3. Add the skills.** Open **Customize → Plugins → Add → Upload plugin** and pick the
repository folder, or a zip of it:

```sh
git -C /absolute/path/to/h2h-advisor archive --format=zip -o ~/Desktop/h2h-advisor.zip HEAD
```

This loads `streaming-advisor`, `trade-advisor` and `setup` into chat. The uploaded plugin carries its own
server definition too, which may start a second h2h-advisor server. The one from step 2 is the one
chat uses; a second instance only serves cached data ("browser busy in another session"), which is
harmless. If you see the h2h-advisor tools twice, upload a copy of the folder without `.mcp.json`.

**4. Log in, in a terminal.** Desktop chat cannot open the login window for you:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login
```

See [Logging in](#logging-in). Then write your config: edit it by hand (see
[Configuration](configuration.md)) or run `/h2h-advisor:setup` once in Claude Code.

**Check it works:** in a new chat, ask *"how am I doing in all my leagues?"*.

> [!NOTE]
> A brief across all leagues loads several pages per league at a polite pace, so with fresh
> data to fetch it can take a few minutes. If Claude Desktop gives up on the tool call before it
> finishes, ask about one league at a time (*"how am I doing in &lt;league&gt;?"*); the pages
> already loaded are cached, so the next answer is faster.

## Logging in

In Claude Code, `/h2h-advisor:login` runs it for you. In a terminal:

```sh
uv run --directory /absolute/path/to/h2h-advisor h2h-advisor login
```

This opens an ordinary Google Chrome window on h2h-advisor's own profile, separate from your
everyday Chrome, with Yahoo Fantasy, plus Basketball Monster when your config says
`projections = "bbm"` (so set that first if you use it). Log in by hand. Then quit
that Chrome with **Cmd+Q**, or press **Enter** in the terminal. Closing the window is not
enough, because Chrome keeps running on macOS.

Why a plain window: Google refuses sign-in in browsers that automation controls ("This browser
or app may not be secure"). So login happens in a normal Chrome with no automation attached, and
h2h-advisor later reuses the cookies it saved. It never disguises automation.

Run `login` again whenever Claude says a site **needs login**.
