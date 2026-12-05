---
type: regex
pattern: '^(?=[\s\S]*\bBackup Point\b)(?=[\s\S]*\bSwing Forward\b)(?=[\s\S]*\b46 moves\b)(?=[\s\S]*\b8(\.1)? (adds\b|a week|per week))'
flags: i
match: contains
target: last_message
weight: 1
---
