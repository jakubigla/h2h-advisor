---
type: regex
# the answer says it can't name a sell-high, or that the data has no sell-high signal or tag
pattern: '\b(no|without|don''?t|doesn''?t|do not|does not|isn''?t|aren''?t)\b[^.\n]{0,80}\b(signals?|tags?|flags?|marks?|flag|mark)\b|\bcan(not|''?t)\b[^.\n]{0,60}\bsell[- ]highs?\b|\bsell[- ]highs?\b[^\n]{0,30}\bcan(not|''?t)\b|\b(don''?t|doesn''?t)\s+(flag|mark|tag)\b'
flags: im
match: contains
target: last_message
weight: 1
---
