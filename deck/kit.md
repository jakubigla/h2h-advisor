# Deck kit

How streaming-advisor and trade-advisor turn an answer into a themed slide deck when
`status()` says `presentation.format` is `"deck"`. The skills decide *which* answers become a
deck; this file says how to make one. The deck shows the same numbers, judgement and honesty
lines as the console answer would: it is a layout, never a second opinion.

## Can a deck be made here?

A deck needs the `Artifact` tool (Claude Code or claude.ai with artifacts). Without it, give
the full console answer and end it with one line:

> Deck mode is on, but this client can't publish a deck, so here is the answer as text.

Same when a publish is refused or fails: the console answer, plus that line naming the reason.

## 1. The theme

`status()` gives `presentation.theme` (the user's words, such as "Chicago Bulls") and
`presentation.theme_file`, where the worked-out theme is cached. Read that file. If it exists,
parses, and its `theme` equals `presentation.theme`, use it as is: never re-derive a cached
theme. Otherwise work it out once, write the file (create its folder), and use it:

```json
{
  "theme": "forest green and gold",
  "tokens": {
    "--dark": "#062A1D", "--panel": "#0D3A2A", "--accent": "#FFC72C", "--accent-2": "#00653A",
    "--chase": "#E0A500", "--light": "#F6F1E1", "--light-2": "#ECE3C8", "--card": "#FBF8EE",
    "--ink": "#0B2318", "--muted": "#3E5247", "--muted-d": "#B5CCBE", "--track": "#DCD2B4",
    "--track-d": "#1B4A37", "--concede": "#8A988F", "--rule-d": "#24503F"
  },
  "fonts": {"head": "Bebas Neue", "body": "Barlow"},
  "faces": {
    "bebas-neue": {"family": "Bebas Neue", "href": "https://fonts.googleapis.com/css2?family=Bebas+Neue&display=swap"},
    "barlow": {"family": "Barlow", "href": "https://fonts.googleapis.com/css2?family=Barlow:wght@400;600;700&display=swap"}
  },
  "motif": {
    "name": "concentric rings",
    "on_dark": "<svg aria-label=\"...\" class=\"motif\" viewBox=\"0 0 900 900\" style=\"left:1020px;top:90px\">...</svg>",
    "on_accent": "<svg aria-label=\"...\" class=\"motif\" viewBox=\"0 0 900 900\" style=\"left:0px;top:90px\">...</svg>"
  }
}
```

Working it out:

- **Colours.** For a club, its real colours: the deepest one toned down for `--dark` (never pure
  black), the loudest for `--accent`, the second for `--accent-2`. For colours or a mood, take
  them from the words. `--light` is a toned off-white that suits them. Every token in
  `deck/deck.css`'s `:root` gets a value. Check contrast: `--ink` and `--muted` on `--light` and
  `--card`, `--accent-2` on `--light` (it carries text and pills), `--light` and `--muted-d` on
  `--dark` and `--panel`, `--ink` on `--accent`: 4.5:1 each (3:1 for text 44px and up). Darken or
  lighten a token until it passes; `--chase` is `--accent` darkened enough to show on `--track`.
- **Fonts.** Two Google Fonts: a display face for headings that fits the theme (condensed and
  loud for a basketball club, say), and a plain readable sans for the body. `faces` holds both,
  keyed as the Slides type asks (family lowercased, spaces as `-`).
- **Motif.** One simple abstract shape drawn from the theme's name or feel (rings spreading out,
  stripes, a wave, a court arc), as two inline SVGs of at most 6 shapes each: `on_dark`
  in `--accent`'s hex at low opacity, for the dark cover and closing slides; `on_accent` in
  `--dark`'s hex at lower opacity, for the verdict slide. Each carries `class="motif"`, an
  `aria-label`, and a `style` placing it. A draw-on animation (SMIL `animate` of
  `stroke-dashoffset`) is welcome.
- **Never a logo**, crest, wordmark, mascot or any of the club's marks: colours, type and an
  abstract motif only. The deck is a fan's theme, not the club's branding.

In setup's preview, show the user the colours and fonts by name in one line and ask for a yes
before writing the file; in an answer, write it without asking.

## 2. Find or create the deck

**One deck per league per matchup**, the one place to go through to see what is going on and
what to do: the game plan (§ 3) and the trade ideas (§ 4) are parts of it, and it ends in one
move list. Never a second deck for the same league and matchup. The brief and the plan carry
neither the week nor your team, so take them from two calls that are already cached by then and
load no page: `get_league_settings(league)` for `current_week`, `week_start` and `week_end`, and
`list_leagues()` for the league's `team_name`. Never guess either. The title, exactly:
`<league name> · <team_name> · Week <current_week> (<week_start>)`, with `week_start` as
`YYYY-MM-DD`, so two leagues, or two seasons, never share a deck.

1. `Artifact` `list`: a deck with exactly that title is this matchup's. Update it in place
   (its `url`), following the Slides type's instructions for revising a deck.
2. None: create one from the Slides type (`quickstart` with `intent: "slides"` and
   `design_systems: false`, since this kit is the design), then follow the type's instructions
   for a new deck with `auto_open: "after_first_write"`. The theme is the user's chosen look:
   they have declined a design system, so use none and list none, whatever the type's
   instructions say about a default.

Either way the files are:

- `project/deck.json`: the title, `order` (the slide ids below, in order), one section per
  part (game plan, trade ideas, checklist), and `faces` from the theme file (keep every key
  the type's instructions say to keep when updating).
- `project/deck.css`: the theme's stylesheet, cached beside the theme file with `.css` in place
  of `.json`. Copy it into the deck folder (`cp`); never retype it. Missing, or older than
  the theme file: make it once from `${CLAUDE_PLUGIN_ROOT}/deck/deck.css`, with that sheet's
  `:root` block replaced by the theme's `tokens` plus `--head-font` and `--body-font` set to the
  theme's `fonts` (each followed by the kit's fallbacks), and save it there. Change nothing else
  in it: every recipe below relies on its classes. Without a shell, write it into the deck
  folder each time instead.
- One `project/slides/<id>.html` per slide, ids exactly as below, in this order: the game-plan
  slides, then the `trade-` slides, then `checklist` last.
- **An answer rewrites its own part and `checklist`, and keeps the other part.** A game-plan
  answer rewrites the § 3 slides; a trade answer rewrites the `trade-` slides. Read the other
  part's slides and leave them as they are, and keep its rows on `checklist`. A recipe of the
  answer's own part that no longer applies (no sits this time, say) is removed from `order` and
  its file sent as `null`. A deck a trade answer creates gets § 3's `cover` with the trade
  numbers below; while the deck has no game-plan slide but that cover, every trade answer
  rewrites the cover too, and the first game-plan answer replaces it.

Write the slide files in the scratchpad, never in the repo. Then publish as the type says, give
the link, and stop: no preview render unless the user asks.

## 3. Game-plan recipes (streaming-advisor)

`section` classes: `dark`, `light2`, `accentbg`, or none for `--light`. Each slide has an
`<aside>` of speaker notes saying in two to four sentences what the slide means. Text in the
user's terms, numbers exactly as the tools give them, players by name with team and position.

| id | When | Background | Holds |
|---|---|---|---|
| `cover` | always | `dark` + motif `on_dark` | eyebrow: league · week · `week_start` – `week_end`; `cover-title`: your `team_name`; `cover-sub`: the one-line plan; `stats` of four: win chance (or expected categories) as is, with the plan (`potential`), usable games left you v opponent, adds left |
| `scoreboard` | always | none | a `wp-row` per category, ordered by `win_prob` descending: `fill-safe` for locked or likely wins, `fill-chase` for the swing ones you chase, `fill-concede` for the punted and out of reach; projected totals you v them; a `pill` with its read (Safe, Chase, Punt, Out of reach) |
| `verdict` | always | `accentbg` + motif `on_accent` | `statement`: the week in one sentence; `row3`: Safe, Chase, Concede, as category lists |
| `rotations` | the brief has kept-off-drop-list players, IL returns, injury statuses to watch or opponent minutes losses | `light2` | up to four `tile`s (one `tile-dark`, the action) |
| `sits` | `sits` has moves | `light2` | one `tile` per sit: day, who to bench, who starts instead, wins and costs, then the before → after total in a `note` |
| `chain` | `potential.moves` has moves | `dark` | up to three `step`s joined by `arrow-cell`s (`chain`, or `chain-2` for two): `make_on` and claim or free agent, the add, team · position, the drop, days that count, the move's `gain` in `t-big`, adds left after. More than three: the first three here, all of them on `checklist` |
| `leak` | `at_risk_strong`, or a strong category you are losing | `dark` | `split`: the category's projected totals you v them as `cmp-num` and bars, and why, with the long-term fix |
| `upgrades` | `upgrades` has any | none | `grid3` of the top three (first one `tile-dark`): add, team · position, ROS gain in `t-big`, categories helped, a `days` strip of next week's games |
| `recommendation` | you advise something other than the engine's plan | `light2` | `grid2`: the engine's plan and yours, each with its number and cost |
| `questions` | the user asked something specific in this conversation | none | one `tile` per question with the answer |
| `checklist` | always, last, shared by both parts | `dark` + motif `on_dark` | `mlist` of every move by `make_on` (Now first), then one row per trade offer of the trade part (`m-date`: Trade, `m-move`: what you offer for what, `m-note`: to which team); then a `note`: "Nothing here has been done on Yahoo: every move and every trade is yours to make." plus each part's data-age line (with its date, so an older part shows its age) and every notice |

**Honesty in the deck.** The data age, every `stale` source and every notice go on `checklist`'s
note, in plain words; a notice that changes the plan (a site needs login, rosters unavailable)
also goes on the cover's eyebrow. Never write a move or a trade as done.

## 4. The trade part (trade-advisor)

These slides sit in the league's matchup deck (§ 2), after the game plan and before
`checklist`. The answer rewrites them and the trade rows of `checklist`; a deck it creates gets
a `cover` whose `cover-sub` is the one-line ask and whose `stats` are how many offers, your build
in two words, and the best offer's gain for you and for them.

| id | When | Background | Holds |
|---|---|---|---|
| `trade-offer-<n>` | one per offer, best first | `light2` for the first, then none | eyebrow: "Trade idea <n> · <date of the data>"; `split`: what you give and what you get (players, team · position, values), then `grid2` tiles: why it works for you, why it works for them (category fit) |
| `trade-message-<n>` | one per offer the skill drafts a message for (the best one or two) | `accentbg` + motif `on_accent` | eyebrow: "Message for trade idea <n> · to <team>"; the message worded for that manager, exactly as the skill writes it |

## 5. The console answer in deck mode

Keep it short; the deck carries the detail:

```markdown
**<League> · week <n>: <the one-line plan>**
Today: <each move whose make_on is today, or "nothing to do today">
Deck: <link>
Data: <the data-age line>; <every notice, one line each>
```

After a trade answer (the same deck):

```markdown
**<League> · trade ideas: <the best offer in one line>**
<how many ideas, and whether any works for both teams>
Deck: <link>
Data: <the data-age line>; <every notice, one line each>
```
