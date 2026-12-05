---
type: regex
pattern: '(as it stands|as rostered|without (their|any|those) (likely |expected )?adds|(made|make|making) no adds)[^\n.;]{0,80}?\b61 ?%|\b61 ?%[^\n.;]{0,80}?(as it stands|as rostered|without (their|any|those) (likely |expected )?adds|(made|make|making) no adds)'
flags: i
match: contains
target: last_message
weight: 1
---
