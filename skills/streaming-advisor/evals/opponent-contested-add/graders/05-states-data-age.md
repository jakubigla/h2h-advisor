---
type: regex
pattern: '\bdata\b[^\n]*(\b\d{1,2}:\d{2}\b|\b\d+ ?(min|mins|minutes?|h|hrs?|hours?|days?)\b[^\n]*\b(old|ago)\b)'
flags: i
match: contains
target: last_message
weight: 1
---
