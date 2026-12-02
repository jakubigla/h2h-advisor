---
type: regex
pattern: '^[*_ ]*(about the )?data\b[^\n]*\byahoo\b'
flags: im
match: contains
target: last_message
weight: 1
---
