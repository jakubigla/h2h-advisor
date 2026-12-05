---
type: regex
pattern: '(as it stands|as[ -]rostered|(their|night owls''|the opponent''s|opponent''s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|(they|owls|opponent)\W+(do|does)(n.t| not) add (anyone|anybody)|no adds from (them|night owls|the owls))(?:(?!\d ?%)(?:vs\.|[^\n.;|])){0,80}?(from \d+ ?% to )?\b61 ?%|\b61 ?%(?:(?!\d ?%)(?:vs\.|[^\n.;|])){0,80}?(as it stands|as[ -]rostered|(their|night owls''|the opponent''s|opponent''s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|(they|owls|opponent)\W+(do|does)(n.t| not) add (anyone|anybody)|no adds from (them|night owls|the owls))(?!\s*:?\s*\d+ ?%)|(as it stands|as[ -]rostered|(their|night owls''|the opponent''s|opponent''s) current roster|(they|owls|opponent)\W+stands? pat|without (their|those|the opponent''s) (likely |expected )?adds|before (their|those) adds|(they|owls|opponent)\W+(made|make|makes) no (more )?adds|(they|owls|opponent)\W+(do|does)(n.t| not) add (anyone|anybody)|no adds from (them|night owls|the owls))\W{0,4}\|\W{0,4}61 ?%'
flags: i
match: contains
target: last_message
weight: 1
---
