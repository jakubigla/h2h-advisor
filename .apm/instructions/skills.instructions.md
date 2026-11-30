---
applyTo: "skills/**"
description: Plugin skills are checked by tests/test_packaging.py and their evals
---

# Plugin skills

- **Skills are tested.** `tests/test_packaging.py` checks the frontmatter (`description` starts with
  "Use when") and that every `references/*.md` file is linked from `SKILL.md`, and every link resolves.
  After a skill change, run it, and run the skill's evals if its behaviour changed.
