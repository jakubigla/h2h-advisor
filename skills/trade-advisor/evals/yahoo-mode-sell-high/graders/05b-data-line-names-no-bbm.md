---
type: regex
pattern: '^[*_ ]*(about the )?data\b[^\n]*(\bbbm\b|basketball monster)'
flags: im
match: not_contains
target: last_message
weight: 1
---
