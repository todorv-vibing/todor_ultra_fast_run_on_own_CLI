# TUF weekly digest

One dealflow email per LAUNCHub market every Friday, built from the market's Clay tables and its Harmonic Scout
list, plus a summary to Todor. It runs as a scheduled task in the Claude desktop app on Todor's Mac.

Rebuilt in Dec 2026 after the original Windows task and its folder were deleted. The design, selection rules and
quality gates were reconstructed from the emails it sent between 12 Oct and 30 Nov 2026. `python3 tuf_weekly.py
fidelity <sent email.html>` rebuilds a sent email from its own content and compares it with the original; the
30 Nov Serbia and Greece emails both come back as MATCH (text and every link).

| File | Purpose |
|---|---|
| `tuf_weekly.py` | Window and skip logic, selection and caps, the HTML, gate 1 (check), gate 3 (preflight), draft comparison, send log. Stdlib only. `selftest` must pass before any run. |
| `markets.json` | Markets, Scout lists, caps and mode (`test` sends every market email to Todor only; switch to `live` once approved). Clay table IDs come from `../harmonic_clay_ingest/markets.json` (home + diaspora table per ingest code). |
| `REVIEW.md` | Gate 2: the independent reviewer's rules and the blocking/polish round rules. |
| `PROMPT.md` | The scheduled task prompt. The recipients block is kept out of this public repo. |

## Layout on the Mac

```
~/TUF/repo/                     this repository (git pull at the start of each run)
~/TUF/config/recipients.json    written by the task from its prompt (not in git)
~/TUF/runs/<YYYY-MM-DD>/        one folder per run: plan.json, prev.json, sent.json, and per market
                                raw/, clay.json, scout.json, candidates.json, content.json, review.json,
                                preflight.json, email.html, draft.json, verify.json
```

## Run logic

- SINCE is the last live send (test sends don't count). The first live run starts from `bootstrap_last_send`
  (30 Nov 2026, the last email the old task sent).
- If this week's emails already went out (the Mac woke up late, or the task fired twice), the run skips and tells
  Todor. A Friday that was missed is caught up on the next run.
- `lock` keeps two runs from overlapping; a lock older than 3 hours is taken over.
- Hot: up to 9 founders at 5.5+ (a thin week promotes the best of the rest down to 5.0, to 3 cards). Future: up to 6.
  Also: down to 4.5, 14 rows by default (Romania 11). Every Scout Active Founder of 4.5+ that Clay missed is shown.
  Ranking score is the higher of Clay's Overall and the Scout's Composite.
- Nothing is sent without check PASS, a clean review recorded against the current content hash, preflight PASS
  and a draft that matches the render (MATCH).

## Open points

- Scout list URNs for Croatia + Slovenia and Hungary are not known yet (`null`); those runs use the browser and
  report it until the URNs are filled in.
- The Croatia + Slovenia email reads the HR and SI Clay tables and their shared diaspora table.
- Clay column names are mapped by the task on its first run and reported; they can then be pinned in the prompt.
