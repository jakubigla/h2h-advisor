---
type: regex
pattern: '(as it stands|as[ -]rostered|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) ((two|three|four|\d) )?(likely |expected )?adds|before (their|those) ((two|three|four|\d) )?adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|no adds from (them|night owls|the owls)|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) roster (stayed|stays|stood) as it (is|was))(?:(?!\d ?%)[^\n.;|]){0,80}?\b61 ?%|\b61 ?%(?:(?!\d ?%)[^\n.;|]){0,80}?(as it stands|as[ -]rostered|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) ((two|three|four|\d) )?(likely |expected )?adds|before (their|those) ((two|three|four|\d) )?adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|no adds from (them|night owls|the owls)|(their|night owls[''’]|the opponent[''’]s|opponent[''’]s) roster (stayed|stays|stood) as it (is|was))(?![ \t*_]*:[ \t*_]*\d+ ?%)'
flags: i
match: contains
target: last_message
weight: 1
---
