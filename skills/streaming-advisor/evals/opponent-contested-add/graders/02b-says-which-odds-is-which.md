---
type: regex
pattern: '(as it stands|as[ -]rostered|current roster|stand pat|without (their|any|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no adds)(?:(?!\d ?%)[^\n.;|]){0,80}?\b61 ?%|\b61 ?%(?:(?!\d ?%)[^\n.;|]){0,80}?(as it stands|as[ -]rostered|current roster|stand pat|without (their|any|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no adds)'
flags: i
match: contains
target: last_message
weight: 1
---
