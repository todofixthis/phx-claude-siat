---
status: Accepted
date: 2026-12-01
scope: [src/app.py,]
summary: It's a:b at http://example.test, a#b, a "b" c, a [b] c, a {b} c, 100% sure, a | b.
revisit-when: The pins move again.
revisit-discharged-by: [005]
---

# 009: Write plain values

## Context

A plain value may hold punctuation that YAML reads as text where it sits.
