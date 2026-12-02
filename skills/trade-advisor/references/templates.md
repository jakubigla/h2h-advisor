# Answer template

Use a markdown table. Category names as the tools give them: `FG_PCT`, `FT_PCT`, `TPM`, `PTS`,
`REB`, `AST`, `STL`, `BLK`, `TO`. The per-category deltas are the projection source's category values
(BBM's, or Yahoo mode's z-scores), signed so that a positive number helps that side, TO included (fewer turnovers is positive). End every answer
with the data-age line.

```markdown
### <League name> - trade ideas
Your build punts: BLK, REB (pinned). Gains below leave those out, and count what the waiver
wire replaces: for your build, guards come off it at 0.10 and centers at 0.05.

| # | You give | You get | Team | Ranks | You gain | They gain | Tags |
|---|---|---|---|---|---|---|---|
| 1 | Big Center (DEN, C) #40, 0.50 | Steady Guard (BOS, PG) #42, 0.48 | Rivals | 40 vs 42 | +AST, +STL, +TPM (+0.57) | +BLK, +REB (works for both) | Buy Low on Steady Guard |
| 2 | ... | ... | ... | ... | ... | +0.0 (works for you only) | - |

1. **Big Center for Steady Guard (Rivals).** Same band: #40 for #42. You give up BLK and REB,
   which you punt, for AST, STL and TPM. Rivals punt AST and STL, so your big helps them where
   they compete. Guards are a little easier to find on waivers (gap +0.05, already counted).
   BBM tags Steady Guard Buy Low: "<BBM's note> (2.1d)".
2. ...

Flags: Steady Guard is GTD; Big Center has 6 fewer games left.

#### Offer for Rivals
> Hey - would you do Big Center for Steady Guard? You're light on BLK and REB and he'd give you
> about 2 blocks and 9 boards a night. Happy to talk.

Data: Yahoo 8 min old, BBM 1 h old.
```

- Ranks and values are the projection source's rest-of-season numbers; write `#<rank>, <value>`.
- In Yahoo mode there are no tags: drop the Tags column and the tag sentence, and the data line
  names Yahoo (and ESPN) only.
- "You gain" lists the unpunted categories that move most, with `my_gain` in brackets.
- The offer is two or three sentences from the user to that manager: what they get, in
  categories they don't punt, and nothing about the user's own gain or BBM's tags.
- With no ideas: keep the heading, write "none qualify", the `reason`, and one way to widen the search.
