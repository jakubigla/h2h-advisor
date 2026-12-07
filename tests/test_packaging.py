"""Plugin packaging: manifests, MCP launcher and the skills."""

import asyncio
import hashlib
import json
import re
import subprocess
import tomllib
from pathlib import Path

import pytest
from selectolax.lexbor import LexborHTMLParser

from h2h_advisor import cli, server
from h2h_advisor.sources import espn

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ("streaming-advisor", "setup", "trade-advisor")
# Tool-like identifiers: a call `name(` or a name with a tool prefix.
TOOL_CALL = re.compile(r"`([a-z_]+)\(")
TOOL_PREFIXED = re.compile(r"`((?:get|list|rank|analyze|daily|long_term)_[a-z_]+)")


def load_json(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def server_tools() -> set[str]:
    return {t.name for t in asyncio.run(server.mcp.list_tools())}


def frontmatter(text: str) -> tuple[dict[str, str], str]:
    """The simple `key: value` YAML header of a SKILL.md, and the body after it."""
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.DOTALL)
    assert match, "SKILL.md must start with a --- frontmatter block"
    fields = {}
    for line in match.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields, match.group(2)


def skill(name: str) -> tuple[dict[str, str], str]:
    """Frontmatter of SKILL.md, and its body followed by every references/*.md file."""
    folder = ROOT / "skills" / name
    fields, body = frontmatter((folder / "SKILL.md").read_text(encoding="utf-8"))
    refs = sorted((folder / "references").glob("*.md"))
    return fields, "\n".join([body, *(r.read_text(encoding="utf-8") for r in refs)])


def test_skill_references_exist():
    """Every references/ file a SKILL.md points to exists, and every one is pointed to."""
    for name in SKILLS:
        folder = ROOT / "skills" / name
        body = (folder / "SKILL.md").read_text(encoding="utf-8")
        named = set(re.findall(r"`references/([\w.-]+\.md)`", body))
        present = {p.name for p in (folder / "references").glob("*.md")}
        assert named == present, name


def test_plugin_manifest_valid_json_and_name():
    manifest = load_json(".claude-plugin/plugin.json")
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert manifest["name"] == "h2h-advisor"
    assert manifest["version"] == project["project"]["version"]
    assert manifest["description"]
    assert manifest["author"] == {"name": "Jakub Igla"}  # name only, no email


def test_readme_badge_and_uv_lock_carry_the_version():
    """The README badge (alt text and URL) and uv.lock's own entry change with every release too."""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    badges = re.findall(r'<img alt="version ([^"]+)" src="https://img\.shields\.io/badge/version-([^-"]+)-', readme)
    assert badges == [(version, version)]
    assert readme.count("img.shields.io/badge/version-") == 1  # no second badge, in Markdown form either
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    assert [p["version"] for p in lock["package"] if p["name"] == "h2h-advisor"] == [version]


def test_plugin_declares_every_host_it_contacts():
    hosts = load_json(".claude-plugin/plugin.json")["network"]["hosts"]
    assert hosts == ["basketball.fantasysports.yahoo.com", "basketballmonster.com", espn.HOST]


def test_manifests_do_not_say_basketball_monster_is_required():
    plugin = load_json(".claude-plugin/plugin.json")["description"]
    market = load_json(".claude-plugin/marketplace.json")["plugins"][0]["description"]
    assert "Yahoo's projections, or Basketball Monster's for subscribers" in plugin
    assert "optional Basketball Monster" in market


def test_marketplace_lists_the_plugin_from_repo_root():
    market = load_json(".claude-plugin/marketplace.json")
    assert market["name"] == "h2h-advisor"
    assert [(p["name"], p["source"]) for p in market["plugins"]] == [("h2h-advisor", "./")]


def test_mcp_json_points_to_serve():
    servers = load_json(".mcp.json")["mcpServers"]
    assert servers == {
        "h2h-advisor": {
            "command": "uv",
            "args": [
                "run",
                "--directory",
                "${CLAUDE_PLUGIN_ROOT}",
                "h2h-advisor",
                "serve",
            ],
        }
    }


@pytest.mark.parametrize("name", SKILLS)
def test_skill_frontmatter_has_name_and_description(name):
    fields, body = skill(name)
    assert fields["name"] == name
    assert fields["description"].startswith("Use when")
    assert len(fields["description"]) <= 1024
    assert body.strip()


@pytest.mark.parametrize("name", SKILLS)
def test_skill_mentions_only_real_tools(name):
    _, body = skill(name)
    named = set(TOOL_CALL.findall(body)) | set(TOOL_PREFIXED.findall(body))
    assert named, "the skill should name the tools it uses"
    assert named <= server_tools()


def test_streaming_skill_covers_the_core_tools_and_rules():
    _, body = skill("streaming-advisor")
    for tool in ("status", "daily_brief", "analyze_week", "rank_streamers",
                 "long_term_upgrades"):  # fmt: skip
        assert f"`{tool}(" in body, tool
    for phrase in ("This week", "Long-term upgrades", "on waivers", "never claim",
                   "targets", "ros_cost_flag", "negligible", "at_risk_strong"):  # fmt: skip
        assert phrase.lower() in body.lower(), phrase


COMMANDS = ("refresh", "cockpit", "login")  # the CLI's user commands; serve and discover stay terminal-only
# Only the user may start these: login opens a window for credentials, refresh holds the browser
# and spends the day's page loads. The cockpit reads the cache only, so Claude may open it.
USER_ONLY = ("refresh", "login")
# What each command must say, beyond running its one call.
COMMAND_RULES = {
    "refresh": (
        "Say in one line that it can take a few minutes",
        "how many leagues it refreshed",
        "every `notice:` line",
        "If it exits non-zero, show its error line and stop: a broken `config.toml`",
        "do not run it again",
        "Never retry it in a loop",
        "600000 ms",
        '"<site> needs login" means `/h2h-advisor:login`',
        "page loads used today against the daily caps",
        "shows the new numbers on reload",
    ),
    "cockpit": (
        "and nothing else",
        "loads nothing",
        "Give the link on its own line",
        'If it printed "no browser could be opened", say to open the link',
        "If it exits non-zero, show its error line and stop.",
    ),
    "login": (
        "before running anything",
        "A plain Google Chrome window will open",
        "ask them to log in to both",
        '"That Chrome profile is already open"',
        "quit it with Cmd+Q, then run `/h2h-advisor:login` again",
        "Cmd+Q",
        "`run_in_background: true`",
        "Never type credentials",
        "`sites.yahoo.logged_in` must be `true`",
    ),
}


def cli_commands() -> set[str]:
    sub = next(a for a in cli._parser()._actions if a.dest == "command")
    return set(sub.choices)


def command(name: str) -> tuple[dict[str, str], str]:
    return frontmatter((ROOT / "commands" / f"{name}.md").read_text(encoding="utf-8"))


def test_the_plugin_has_a_slash_command_for_each_user_command_and_no_other():
    assert sorted(p.stem for p in (ROOT / "commands").glob("*.md")) == sorted(COMMANDS)
    assert set(COMMANDS) < cli_commands()


@pytest.mark.parametrize("name", COMMANDS)
def test_a_slash_command_runs_only_its_own_cli_command_from_the_plugin_root(name):
    fields, body = command(name)
    run = f"uv run --directory ${{CLAUDE_PLUGIN_ROOT}} h2h-advisor {name}"
    assert fields["description"]
    assert json.loads(fields["allowed-tools"]) == [f"Bash({run})"]  # nothing else is pre-approved
    assert run in body
    others = cli_commands() - {name}
    assert not any(f"h2h-advisor {other}" in body for other in others), others


@pytest.mark.parametrize("name", COMMANDS)
def test_only_the_user_can_start_login_and_refresh(name):
    fields, _ = command(name)
    assert (fields.get("disable-model-invocation") == "true") == (name in USER_ONLY)


@pytest.mark.parametrize("name", COMMANDS)
def test_a_slash_command_states_its_rules(name):
    _, body = command(name)
    flat = " ".join(body.split())
    for rule in COMMAND_RULES[name]:
        assert rule in flat, rule


def test_every_text_that_names_a_terminal_command_names_its_slash_command_too():
    from h2h_advisor import service
    from h2h_advisor.cockpit import model, render
    from h2h_advisor.cockpit import server as cockpit_server

    tools = {t.name: t.description for t in asyncio.run(server.mcp.list_tools())}
    texts = {
        "LOGIN_HINT": (service.LOGIN_HINT, "login"),
        "CACHE_ONLY_NOTICE": (service.CACHE_ONLY_NOTICE, "refresh"),
        "render.EMPTY": (render.EMPTY, "refresh"),
        "render.NOT_SCANNED": (render.NOT_SCANNED, "refresh"),
        "FORBIDDEN": (cockpit_server.FORBIDDEN, "cockpit"),
        "NO_LEAGUE": (cockpit_server.NO_LEAGUE, "refresh"),
        "render.NOT_GENERATED_HINT": (render.NOT_GENERATED_HINT, "refresh"),
        "model.OTHER_VERSION": (model.OTHER_VERSION, "cockpit"),
        "INSTRUCTIONS": (server.INSTRUCTIONS, "login"),
        "INSTRUCTIONS cockpit": (server.INSTRUCTIONS, "refresh"),
        "open_cockpit": (tools["open_cockpit"], "refresh"),
    }
    for where, (text, name) in texts.items():
        flat = " ".join(text.split())
        assert f"h2h-advisor {name}" in flat, where  # the terminal form stays, for Claude Desktop
        assert f"/h2h-advisor:{name}" in flat, where


def test_no_cockpit_text_says_asking_claude_updates_it():
    """Only a refresh generates the cockpit: a brief or trade ideas in Claude never change it."""
    from h2h_advisor import service
    from h2h_advisor.cockpit import model, render
    from h2h_advisor.cockpit import server as cockpit_server

    texts = [
        service.CACHE_ONLY_NOTICE,
        render.READ_ONLY,
        render.EMPTY,
        render.NOT_GENERATED_HINT,
        render.NO_WEEK,
        render.NOT_SCANNED,
        cockpit_server.NO_LEAGUE,
        model.NOT_GENERATED,
        model.OTHER_VERSION,
        model.UNREADABLE,
        (ROOT / "docs" / "guide" / "troubleshooting.md").read_text(encoding="utf-8"),
    ]
    for text in texts:
        flat = " ".join(text.split()).lower()
        assert "ask claude for the" not in flat and "ask claude for trade" not in flat, text[:80]
        assert "reads only h2h-advisor's local cache" not in flat, text[:80]


@pytest.mark.parametrize("name", COMMANDS)
def test_the_readme_and_the_guide_each_name_each_slash_command(name):
    guide_pages = "".join(p.read_text(encoding="utf-8") for p in GUIDE.glob("*.md"))
    assert f"/h2h-advisor:{name}" in readme()
    assert f"/h2h-advisor:{name}" in guide_pages


def test_streaming_skill_routes_the_cockpit_and_offers_it_after_the_all_leagues_brief():
    _, body = skill("streaming-advisor")
    row = next(line for line in body.splitlines() if "Open the cockpit" in line)
    assert "show me everything" in row and "`open_cockpit()`" in row
    assert "h2h-advisor refresh" in body
    assert "open_cockpit" in server_tools()


@pytest.mark.parametrize("name", SKILLS)
def test_skill_commands_use_the_plugin_root_variable(name):
    _, body = skill(name)
    assert "<plugin root>" not in body
    for command in re.findall(r"uv run --directory (\S+)", body):
        assert command == "${CLAUDE_PLUGIN_ROOT}", command


def test_streaming_skill_defines_modes_and_one_win_need():
    _, body = skill("streaming-advisor")
    assert "none qualify" in body
    assert "3PM" not in body  # Yahoo/engine name is TPM
    for status in ("locked_win", "likely_win"):
        assert f"`{status}`" in body
    assert "you need n of" in body.lower()


def test_trade_skill_covers_its_tool_and_rules():
    _, body = skill("trade-advisor")
    assert "`find_trades(" in body
    for phrase in ("Buy Low", "Sell High", "works_for_both", "same band", "never claim", "none qualify"):
        assert phrase.lower() in body.lower(), phrase
    # Spec #38: gains are over replacement level, and a scarce player is never sold for a replaceable one.
    for phrase in (
        "`replacement`",
        "`replacement_gap`",
        "Never trade a scarce player for one the waiver wire replaces",
    ):
        assert phrase in body, phrase


def test_skill_folders_are_the_packaged_skills():
    assert {p.name for p in (ROOT / "skills").iterdir() if p.is_dir()} == set(SKILLS)


def test_setup_skill_never_logs_in_through_tools():
    _, body = skill("setup")
    assert "h2h-advisor login" in body
    assert "Cmd+Q" in body
    assert "bbm_league_id" in body
    assert "config.toml" in body
    assert "build_from_config" in body  # bad category names are caught before use
    assert "Victor Wembanyama" in body


def test_setup_skill_asks_the_projection_source_before_any_login():
    _, body = skill("setup")
    assert body.index("## Source") < body.index("## Login") < body.index("## Choices")
    assert '| First run, or "set it up" | Source → Login' in body
    for line in ('projections = "yahoo"', 'projections = "bbm"', "skip every BBM step below"):
        assert line in body, line
    assert "BBM mode only; skip it in Yahoo mode" in body  # the bbm_league_id step


@pytest.mark.parametrize("name", ["streaming-advisor", "trade-advisor"])
def test_advisor_skills_do_not_assume_basketball_monster(name):
    fields, body = skill(name)
    text = " ".join(body.split())
    assert "Basketball Monster" not in fields["description"]
    assert "+ Basketball Monster" not in text  # the title
    assert re.search(r"Yahoo(?:\*\*|'s)? \(the default", text)
    assert "ask the user to log in to" in text  # ... BBM in Yahoo mode: never
    assert "in Yahoo mode" in text


GUIDE = ROOT / "docs" / "guide"


def readme() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def guide(page: str) -> str:
    return (GUIDE / page).read_text(encoding="utf-8")


def test_config_example_loads(tmp_path):
    from h2h_advisor.analysis.build import build_from_config
    from h2h_advisor.config import load_config

    pages = [readme(), *(p.read_text(encoding="utf-8") for p in sorted(GUIDE.glob("*.md")))]
    blocks = [b for text in pages for b in re.findall(r"```toml\n(.*?)```", text, re.DOTALL)]
    assert len(blocks) == 1, "the docs hold exactly one config example"
    assert "```toml" in guide("configuration.md")
    path = tmp_path / "config.toml"
    path.write_text(blocks[0], encoding="utf-8")
    config = load_config(path)
    assert config.projections == "yahoo"
    assert config.never_drop
    assert config.leagues
    for league in config.leagues.values():
        build_from_config(league.build)


def test_docs_say_basketball_monster_is_optional_and_what_yahoo_mode_gives_up():
    assert "A Basketball Monster membership: optional" in guide("install.md")
    section = guide("projections.md").split("# Yahoo or Basketball Monster\n", 1)[1]
    for phrase in (
        '`projections = "yahoo"`, the default',
        "No Basketball Monster tags",
        "No projected minutes",
        "A coarser value scale",
        "The ESPN schedule",
        "Per-game lines from season totals",
    ):
        assert phrase in section, phrase


@pytest.mark.parametrize("page", ["README.md", *(f"docs/guide/{p.name}" for p in sorted(GUIDE.glob("*.md")))])
def test_doc_links_point_to_repo_files_and_headings(page):
    path = ROOT / page
    text = path.read_text(encoding="utf-8")
    links = re.findall(r'(?:src|srcset|href)="([^":]+)"', text) + re.findall(r"\]\(([^):\s]+)\)", text)
    assert links
    for link in links:
        target, _, anchor = link.partition("#")
        file = (path.parent / target).resolve() if target else path
        assert file.exists(), link
        if anchor and file.suffix == ".md":
            heads = re.findall(r"^#+ (.+)$", file.read_text(encoding="utf-8"), re.MULTILINE)
            slugs = {re.sub(r"[^a-z0-9 -]", "", h.lower()).replace(" ", "-") for h in heads}
            assert anchor in slugs, link


def test_readme_links_every_guide_page_and_each_links_back():
    for page in GUIDE.glob("*.md"):
        assert f"docs/guide/{page.name}" in readme(), page.name
        assert "[← README](../../README.md)" in page.read_text(encoding="utf-8"), page.name


def test_docs_name_every_tool_and_desktop_config():
    tools = guide("tools.md")
    for tool in server_tools():
        assert f"`{tool}`" in tools, tool
    assert "claude_desktop_config.json" in guide("install.md")
    for text in (readme(), guide("install.md")):
        assert "claude plugin install h2h-advisor@h2h-advisor" in text
        assert "/h2h-advisor:setup" in text


# SHA-256 of the casefolded real league and team names that must never be
# committed (the names themselves are not written down anywhere in the repo).
PRIVATE_NAME_HASHES = frozenset(
    {
        "836111611220587b15e181a6ad2c497f6cd4de8d277c6cc5e3ebb95561a35095",  # pragma: allowlist secret
        "f58d2c4c9903b958c4602ff1ffc9d54a8247680778d611c2e92a78a59a9e384f",  # pragma: allowlist secret
        "b566c1850ed8b2868601460d01d19dda04acc1801e1f9752c6132a0551a7c4ce",  # pragma: allowlist secret
        "e52da15f92c74149b756f3fa2a06982d274a155778fc15681c465c650a6a5980",  # pragma: allowlist secret
        "f4d9b5e134142ab7aa3871cb217f7e1267db2374a1cc7c96ec94e4fe9e9fd044",  # pragma: allowlist secret
        "1573952f87c33fdedc95a44039f36eb470c103708ac4f7f8ddd2b8ad1e2071ad",  # pragma: allowlist secret
        "b6e36ddb1128e517fc6fd3591eca065485aa32308072de6302aaef737aff808b",  # pragma: allowlist secret
        "8cba27dc9dcaa45d68344bf3258b216a7f4a943373dd978eb3fef213d6b52742",  # pragma: allowlist secret
        "8090d0d2a15a62adf2d3a5bab97e6605b8fec048cff686f0042a137e2a8f8e5d",  # pragma: allowlist secret
    }
)
# League ids are short numbers, so a hash would not hide them: instead every league id
# the code, tests, skills and docs use must be a synthetic one from this list. Only
# the shapes below are seen; scripts/check_private_ids.py (lint:private-ids) catches
# a configured real id anywhere, on a machine that has the config.
SYNTHETIC_LEAGUE_IDS = frozenset(
    {
        # Yahoo, in the fixtures (same order as the ids they replaced).
        "52201", "55501", "58801", "220201", "250501",
        # BBM league switch values in the fixtures.
        "703", "4401", "4402", "4403", "30101",
        "21101", "21102", "21103", "21104", "21105", "21106", "21107", "21108",
        # Yahoo's placeholder in a watch list button ("w-0-0").
        "0",
        # Made up for unit tests, evals and examples.
        "1", "123", "456", "1001", "1002", "1003", "1234", "2002", "4321", "4567",
        "11111", "12345", "22222", "24680", "33333", "41234", "48213", "51001", "51002", "67890",
    }
    | {str(n) for n in range(90001, 90100)}  # scripts/sanitize_fixture.py's ids
)  # fmt: skip
LEAGUE_ID_DIRS = {"tests", "skills", "docs", "src", "scripts", ".claude", ".agents", "README.md"}


class MarkdownLeagueIdColumns:
    """A shape like the patterns below: the ids in a markdown table's league id columns.

    A column counts when its header names a league ("League id", "Yahoo league"), or is
    "Value" in a table about BBM. finditer() yields one match per id cell, as re does.
    """

    HEADER = re.compile(r"(?:yahoo |bbm )?league(?: id)?", re.IGNORECASE)
    CELL = re.compile(r"\s*(\d+)\s*")

    def finditer(self, text: str):
        columns = None
        for line in text.splitlines():
            if not line.startswith("|"):
                columns = None
                continue
            cells = line.strip().strip("|").split("|")
            if columns is None:
                bbm = "bbm" in line.casefold()
                columns = [
                    bool(self.HEADER.fullmatch(cell.strip())) or (bbm and cell.strip().casefold() == "value")
                    for cell in cells
                ]
                continue
            for cell, is_id in zip(cells, columns, strict=False):
                match = self.CELL.fullmatch(cell)
                if is_id and match:
                    yield match


LEAGUE_ID_SHAPES = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"/nba/(\d+)",
        r"%2Fnba%2F(\d+)",
        r"\b(?:nba|\d+)\.l\.(\d+)",
        r"[?&;]lid=(\d+)",
        r"\bname=\"lid\"[^<>]*?\bvalue=\"(\d+)",
        r"league[_-]?id(?:[\"']|&quot;)?\s*[:=]\s*(?:[\"']|&quot;)?(\d+)",
        r"pageTitleRowLeague\W{1,8}(\d+)",
        r"(?<![\w.])(\d+) = _?\d+\. ",  # BBM's league list in a notice: "<value> = _2. <name>"
        r"League ID#?:\s*</td>\s*<td\b[^<>]*>(?:\s*<[^<>]*>)*\s*(\d+)",  # Yahoo settings table
        r"\[league\.[\"']?(\d+)[\"']?\]",  # config.toml: [league."<id>"]
        r"\bname=\\?[\"']w-(\d+)-\d+",  # Yahoo watch list button: name="w-<league>-<player>"
        r"\b(?:get|list|rank|analyze|plan|daily|long_term|find|set|add)_\w*\(\s*\\?[\"'](\d+)",  # a tool call
        r"\"(\d+)\":\s*\{\s*\"name\":",  # daily_brief's map keyed by league
        r"BBM leagues: (\d+) = ",  # the notice's first BBM league, with or without an ordinal
    )
] + [MarkdownLeagueIdColumns()]
BBM_LEAGUE_SWITCH = "select[name='pageTitleRowLeague'] option, div[data-name='pageTitleRowLeague'] [data-value]"
# A Yahoo fixture is named after its league: "team_<id>.html", "team_<id>_empty_slot.html".
FIXTURE_NAME_ID = re.compile(r"_(\d+)(?=[_.])")
MAX_NAME_WORDS = 5
# Letters and digits only: "_", "/", "-" and "." split words, so a name inside a
# file name or a path ("x_name.html") is still a word of its own.
WORD = re.compile(r"[^\W_]+")
SKIPPED_DIRS = {".git", ".venv", ".superpowers", "__pycache__", ".pytest_cache",
                ".ruff_cache"}  # fmt: skip
TEXT_SUFFIXES = {".md", ".py", ".toml", ".json", ".html", ".svg", ".txt", ".lock",
                 ".yml", ".yaml", ".cfg", ".ini", ""}  # fmt: skip


def name_hashes(text: str) -> set[str]:
    """SHA-256 of every run of 1..MAX_NAME_WORDS consecutive casefolded words."""
    words = WORD.findall(text.casefold())
    found = set()
    for size in range(1, MAX_NAME_WORDS + 1):
        for start in range(len(words) - size + 1):
            gram = " ".join(words[start : start + size])
            found.add(hashlib.sha256(gram.encode()).hexdigest())
    return found


def repo_text_files() -> list[Path]:
    files = []
    for path in ROOT.rglob("*"):
        relative = path.relative_to(ROOT)
        if set(relative.parts) & SKIPPED_DIRS or not path.is_file():
            continue
        if path.suffix.lower() in TEXT_SUFFIXES or path.name.startswith("."):
            files.append(path)
    return files


def test_name_check_finds_names_in_text_and_paths():
    # Self-check with a stand-in hash: words, case, n-grams and path parts.
    def probe(text: str, name: str) -> bool:
        target = hashlib.sha256(name.casefold().encode()).hexdigest()
        return target in name_hashes(text)

    assert probe("tests/fixtures/x_Quokka.html", "quokka")
    assert probe("<b>H2H Red-Quokka/Wombat Cup</b>", "red quokka")
    assert probe("a b c d e", "A B C D E")
    assert not probe("a b c d e f", "a b c d e f")  # longer than MAX_NAME_WORDS
    assert not probe("quokkas", "quokka")


def test_repo_names_no_real_leagues_or_teams():
    hits = []
    for path in repo_text_files():
        relative = str(path.relative_to(ROOT))
        text = path.read_text(encoding="utf-8", errors="ignore")
        if name_hashes(relative + "\n" + text) & PRIVATE_NAME_HASHES:
            hits.append(relative)
    assert not hits, f"private league/team names in: {hits}"


def league_ids(text: str) -> set[str]:
    """Every number the text uses as a Yahoo or Basketball Monster league id."""
    found = {match.group(1) for shape in LEAGUE_ID_SHAPES for match in shape.finditer(text)}
    if "pagetitlerowleague" in text.casefold():  # BBM's league switch, in a page or a snippet
        tree = LexborHTMLParser(text)
        for node in tree.css(BBM_LEAGUE_SWITCH):
            found.add(node.attributes.get("value") or node.attributes.get("data-value") or "")
    return {league_id for league_id in found if league_id.isdigit()}


def test_league_id_check_flags_ids_outside_the_synthetic_set():
    # Self-check with a real-looking id that is not synthetic, put in at run time so this
    # file itself passes the check below.
    probe = "13579"
    templates = [
        '<a href="/nba/<ID>/6">',
        "redir=%2Fnba%2F<ID>%2Fplayers",
        'data-key="nba.l.<ID>.t.6"',
        '{"team_key": "466.l.<ID>.t.6"}',
        "/report?tid=6&amp;lid=<ID>&amp;crumb=X",
        '<input type="hidden" name="lid" value="<ID>">',
        '{"league_id": "<ID>"}',
        "leagueId: <ID>",
        '<div data-league-id="<ID>">',
        'bbm_league_id = "<ID>"',
        '("pageTitleRowLeague", "<ID>")',
        "BBM leagues: <ID> = _2. Some League (Yahoo!)",
        '<select name="pageTitleRowLeague"><option value="<ID>">_2. League 2</option></select>',
        '<div data-name="pageTitleRowLeague"><div data-value="<ID>">_2. League 2</div></div>',
        "<tr><td>League ID#:</td>\n    <td><b><ID><b></b></b></td></tr>",
        '[league."<ID>"]\nnever_drop = []',
        '<a class="watchn" name="w-<ID>-6014" data-yga="x">',
        '"get_free_agents(\'<ID>\', limit=1)": {"data": {}}',
        '{"data": {\n  "<ID>": {"name": "Hoops League A", "analysis": {}}}}',
        "| League id | Team id | League name |\n|---|---|---|\n| <ID> | 9 | League 1 |\n",
        "| Value | BBM label | Yahoo league |\n|---|---|---|\n| 1001 | `_1. L` | <ID> |\n",
        "| Value | BBM label |\n|---|---|\n| <ID> | `_1. L` |\n",
        "(BBM leagues: <ID> = <name>; ...)",
    ]
    for template in templates:
        snippet = template.replace("<ID>", probe)
        assert league_ids(snippet) - SYNTHETIC_LEAGUE_IDS == {probe}, snippet
        assert not league_ids(template.replace("<ID>", "90042")) - SYNTHETIC_LEAGUE_IDS  # the sanitizer's
    assert FIXTURE_NAME_ID.search(f"team_{probe}_empty_slot.html").group(1) == probe
    assert FIXTURE_NAME_ID.search(f"settings_{probe}.html").group(1) == probe
    assert FIXTURE_NAME_ID.search("daily_2026-11-25.html") is None
    # Numbers in other tables and columns are not league ids.
    assert not league_ids("| Team id | Max adds |\n|---|---|\n| 9 | 5 |\n\n| League id |\n|---|\n| x |\n")


def test_league_id_check_reads_fixture_names_and_skips_other_dirs(tmp_path):
    probe = "13579"
    for relative, text in [
        (f"tests/fixtures/yahoo/team_{probe}.html", "<p>no id inside</p>"),
        (f"docs/notes_{probe}.md", "a file name outside the fixtures"),
        ("elsewhere/page.html", f'<a href="/nba/{probe}/6">'),
    ]:
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_text(text, encoding="utf-8")
    paths = sorted(path for path in tmp_path.rglob("*") if path.is_file())
    assert nonsynthetic_league_ids(paths, tmp_path) == {f"tests/fixtures/yahoo/team_{probe}.html": [probe]}


def nonsynthetic_league_ids(paths: list[Path], root: Path) -> dict[str, list[str]]:
    """Per file under LEAGUE_ID_DIRS, the league ids it uses that are not synthetic."""
    hits = {}
    for path in paths:
        relative = path.relative_to(root)
        if relative.parts[0] not in LEAGUE_ID_DIRS:
            continue
        ids = league_ids(path.read_text(encoding="utf-8", errors="ignore"))
        named = FIXTURE_NAME_ID.search(path.name) if relative.parts[:2] == ("tests", "fixtures") else None
        ids |= {named.group(1)} if named else set()
        if ids - SYNTHETIC_LEAGUE_IDS:
            hits[str(relative)] = sorted(ids - SYNTHETIC_LEAGUE_IDS)
    return hits


def test_repo_league_ids_are_synthetic():
    hits = nonsynthetic_league_ids(repo_text_files(), ROOT)
    assert not hits, f"league ids that are not synthetic (real ones must never be committed): {hits}"


@pytest.mark.parametrize("cwd", [".", "tests", "src/h2h_advisor"])
def test_git_ignores_the_live_pages_discover_saves(cwd):
    # discover writes live pages (league ids, team names, tokens) under the folder it runs from;
    # a `git add .` must not take them
    page = ROOT / cwd / cli.RAW_FIXTURES_DIR / "20261205-120000.html"
    ignored = subprocess.run(["git", "check-ignore", "-q", str(page)], cwd=ROOT, check=False)
    assert ignored.returncode == 0, f"{page.relative_to(ROOT)} is not ignored by .gitignore"


def test_shared_agent_settings_ask_the_owner_for_nothing():
    # The owner turned the ask-before prompts off (#32); login and the Chrome profile stay denied.
    permissions = load_json(".claude/settings.json")["permissions"]
    assert "ask" not in permissions
    assert "Bash(uv run h2h-advisor login:*)" in permissions["deny"]


def test_deck_kit_ships_and_the_skills_point_to_it():
    """Deck mode (#113): the kit is in the plugin, and every skill that makes a deck names it."""
    kit = (ROOT / "deck" / "kit.md").read_text(encoding="utf-8")
    assert "${CLAUDE_PLUGIN_ROOT}/deck/deck.css" in kit
    for name in SKILLS:
        _, body = skill(name)
        assert "${CLAUDE_PLUGIN_ROOT}/deck/kit.md" in body, name


def test_deck_kit_stylesheet_declares_every_token_it_uses_and_the_theme_example_sets_them():
    """A theme file replaces deck.css's :root block, so it must set every token the sheet reads."""
    css = (ROOT / "deck" / "deck.css").read_text(encoding="utf-8")
    root = re.search(r":root\s*\{(.*?)\}", css, re.DOTALL)
    assert root
    declared = set(re.findall(r"(--[\w-]+)\s*:", root.group(1)))
    used = set(re.findall(r"var\((--[\w-]+)\s*\)", css))  # var(--i, 0) is a slide's own, with a fallback
    assert used <= declared, sorted(used - declared)
    kit = (ROOT / "deck" / "kit.md").read_text(encoding="utf-8")
    block = re.search(r"```json\n(.*?)```", kit, re.DOTALL)
    assert block
    example = json.loads(block.group(1))
    assert set(example["tokens"]) == declared - {"--head-font", "--body-font"}
    assert set(example) == {"theme", "tokens", "fonts", "faces", "motif"}
