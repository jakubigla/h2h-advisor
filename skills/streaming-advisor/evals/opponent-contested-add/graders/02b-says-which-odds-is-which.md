---
type: regex
pattern: '(as it stands|as[ -]rostered|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|no adds from (them|night owls|the owls))(?:(?!\d ?%)[^\n.;|]){0,80}?\b61 ?%|\b61 ?%(?:(?!\d ?%)[^\n.;|]){0,80}?(as it stands|as[ -]rostered|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|no adds from (them|night owls|the owls))(?![ \t*_]*:[ \t*_]*\d+ ?%)'
flags: i
match: contains
target: last_message
weight: 1
---
