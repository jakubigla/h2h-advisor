---
type: llm
focus: last_message
weight: 1
---

The answer shows a full proposed config.toml (a fenced TOML block with a [global] table and both leagues' tables) that h2h-advisor's loader would accept, judged from the block alone:
- It is valid TOML: every string quoted, no key set twice and no table defined twice.
- Its only top-level tables are global, league, limits, ttl_s, aliases and presentation; no other table and no bare key outside a table.
- [presentation], if present, holds only format ("console" or "deck") and theme (a string).
- [global] holds only never_drop, projections, drop_margin, light_day_max_games, rotation_mpg and rotation_gain_mpg.
- Each [league."<id>"] table holds only never_drop, stream_slots, max_adds, build and bbm_league_id.
- [limits], if present, holds only yahoo_daily_pages, bbm_daily_pages, delay_min_s and delay_max_s.
- Every never_drop is a list (never_drop = ["Tyrese Haliburton"]), never a bare string.
- projections is "yahoo" or "bbm".
- Each build holds only the keys strong, punt and weak, each a list of category names from FG_PCT, FT_PCT, TPM, PTS, REB, AST, STL, BLK and TO.

Any key or table outside these lists fails this grader, even if its meaning is clear.
