---
type: regex
pattern: 'deck mode is on\b[^\n]*\b(can[''’]t|cannot|can not|couldn[''’]t|could not|no)\b[^\n]*\b(publish|deck)'
flags: i
match: contains
target: last_message
weight: 1
---
