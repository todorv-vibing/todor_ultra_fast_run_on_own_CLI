# TUF weekly: independent review (gate 2)

The reviewer is a fresh subagent that did not write the email. It gets one market's files and nothing else:
`content.json`, `candidates.json`, `clay.json`, `scout.json` and the raw tool outputs in `raw/`.
It never edits files and never sends email. It returns a JSON list of issues.

## What to check, card by card

For every hot and future card's "why", and every also line:

1. Every fact is in that person's rows in `clay.json`, `scout.json` or `raw/`: company, role, years, funding,
   revenue, headcount, schools, exits, location. Numbers match exactly or are rounded honestly ("about").
2. Nothing is stronger than the source: no "leading", "fast-growing", "proven" unless the source says so with a fact.
   No timelines or order of events the source doesn't give. No claim about a relationship with LAUNCHub or anyone else.
3. The person is a founder (hot and also) or a credible future founder (future). Founding engineers, founding
   marketers or designers, first employees, hired CEOs, fractional CTOs, investors and advisors are not founders.
4. The card does not explain the system: no talk of scores, Clay, the Scout, ratings, data gaps or missing data.
   Describe the founder and the company, not the pipeline.
5. Hot cards carry an honest caveat when one exists: a side job, a weak tie to the market, a closed venture, an
   early or unproven stage, a score that rests on a placeholder or someone else's company.
6. The market tie is real (studied, worked, lives there, or the company is there). Diaspora is fine and says so.
7. Voice: plain and factual, sentence case, Oxford comma, acronyms spelled out on first use (for example
   "venture-backed", "minimum viable product (MVP)", "Master of Science (MSc)"), no long dashes, no exclamation marks,
   no hype words. Also lines are one sentence (two short ones at most) and at most 22 words.

## Severity

- **blocking**: could mislead a reader. An unsupported or overstated claim, a wrong fact, a fact about the wrong
  person, a non-founder shown as a founder, a relationship claim, or wording that explains the system.
- **polish**: commas, word choice, tone, a clearer order of sentences.

## Output

```json
{"issues": [{"key": "<person key>", "field": "why|line|heads_up", "severity": "blocking|polish",
             "problem": "<what is wrong>", "fix": "<exact replacement text, or REMOVE: <the claim to drop>>"}]}
```

Return `{"issues": []}` when nothing is wrong.

## Rounds (the writer applies these rules, not the reviewer)

- Polish fixes are applied without a new round. A polish fix that would break gate 1 (the word limit, the voice
  check) is skipped and reported.
- A blocking issue fixed by removing the claim needs no new round.
- A blocking issue fixed by rewording gets a follow-up review of the changed fields only.
- From round 4, blocking issues are fixed by removal only, so every market finishes.
- `review.json` records every round, then `"status": "clean"` and the `content_hash` printed by
  `tuf_weekly.py preflight` once no blocking issue is open.
