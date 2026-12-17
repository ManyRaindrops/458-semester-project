# Bread evaluation

This file reports how well Bread's three AI components work compared with simple non-AI baselines. Every number below comes from `bread-api/evaluate.py` and is saved in [`evaluation/results.json`](evaluation/results.json). The charts are in [`evaluation/charts/`](evaluation/charts/).

- **Catalog:** the processed Food.com sample, 6,672 recipes (`--limit 10000 --seed 42`).
- **Gemini model:** `gemini-3.5-flash-lite`.
- **Inputs:** all synthetic or fictional, as the Phase 1 data plan requires. No personal data was sent to Gemini.

## How to reproduce

From the repository root, with the backend requirements and `matplotlib` installed:

```sh
python bread-api/evaluate.py              # full run, makes about 15 live Gemini calls if GEMINI_API_KEY is set
python bread-api/evaluate.py --no-gemini  # offline: matching, ranking and fallback only
python bread-api/evaluate.py --charts-only  # redraw charts from evaluation/results.json
```

The matching and ranking results are deterministic for a given catalog. The Gemini numbers vary from run to run, because the model output and Google's server load both change.

## Summary

| Component | Bread | Baseline | Main result |
|---|---|---|---|
| Pantry matching (34 entries) | **91%** correct | Exact-string lookup: 56% | The baseline cannot handle any misspelling, shorthand or extra words. |
| Recipe ranking (20 pantries) | **49%** of top-3 ingredients already on hand; **60%** of picks are useful | Filter-only: 16% on hand, 2% useful | Bread's picks need about 2 items bought instead of 8. |
| Prep scheduling (15 schedules) | **100%** of shipped schedules are valid | Raw Gemini output: 67% valid | The validator and fallback catch every bad Gemini answer. |

## 1. Pantry matching

![Pantry matching accuracy](evaluation/charts/1_matching_accuracy.png)

**Setup**
- **Task:** turn what a student types into one of the catalog's canonical ingredients.
- **Bread:** curated aliases, then multi-word phrase lookup, then character 2–4-gram TF-IDF cosine similarity. A confidence threshold and an ambiguity check sit on top.
- **Baseline:** exact lookup after lowercasing and removing punctuation. This is what a non-AI search box does.
- **Test set:** 34 hand-labelled entries in six groups: exact names, plurals or capitals, misspellings, shorthand, extra words, and non-food text that should return no match.

**Results**

| Input type | Exact baseline | Bread |
|---|---|---|
| Exact names (8) | 100% | 100% |
| Plurals and capitals (5) | 100% | 100% |
| Misspellings (9), e.g. "tomatos", "brocoli", "chiken breast" | 0% | 78% |
| Shorthand (2): "chx breast", "green onions" | 50% | 100% |
| Extra words (6), e.g. "leftover rice", "a can of black beans" | 17% | 100% |
| Not food or unknown (4): should match nothing | 100% | 75% |
| **Overall** | **56% (19/34)** | **91% (31/34)** |

**Failures**
- The baseline never guesses wrong; it just misses 15 entries.
- Bread made 3 mistakes:
  - "parmesean cheese" and "mozarella cheese" both matched plain **cheese**. The misspelled first word lowered the similarity, so the shared word "cheese" won.
  - "unicorn meat" matched **chicken meat**, a false positive.
- This is the trade-off for fuzzy matching: it gains recall and costs some precision. The pantry screen shows every match with its confidence so the student can spot a wrong match. Mean matching time is 0.32 ms per entry.

## 2. Recipe ranking

![Ranking vs baselines](evaluation/charts/2_ranking_vs_baselines.png)

**Setup**
- **Task:** given a pantry, the available equipment and a free time window, return three recipes.
- **Test set:** 20 synthetic student pantries, such as breakfast in a 15–20 minute window, dorm-microwave meals, and 90-minute weekend cooking.
- **Systems compared.** All three apply the same hard filters (the student's equipment and time window), so the comparison isolates the effect of the scoring.
  - **Bread ranker:** weighted score, normalised over the available signals: 0.60 pantry coverage, 0.20 time efficiency, 0.15 rating quality (when a rating exists) and 0.05 category variety.
  - **Filter-only baseline:** the first three recipes that pass the filters, in catalog order. This is the Phase 1 "filter-only baseline".
  - **Random baseline:** three recipes picked at random from those that pass the filters (seed 42).

**Results**

| Metric (averaged over the top 3, 19 answered pantries) | Random | Filter-only | Bread |
|---|---|---|---|
| Ingredients already on hand | 16% | 16% | **49%** |
| Items to buy per recipe | 7.0 | 8.0 | **2.2** |
| Useful picks (≥50% on hand and ≤3 to buy) | 4% | 2% | **60%** |
| Pantries with at least one useful pick | 2 / 20 | 1 / 20 | **16 / 20** |
| Equipment or time violations | 0 | 0 | 0 |

**Notes and limits**
- **"Useful" is an automatic proxy, not the two-reviewer relevance labels the Phase 1 plan called for.** By this proxy Bread reaches 60%, short of the 80% target. Measuring the real target needs human judgements, which we did not collect.
- **One pantry got no results:** tuna, mayo, celery and bread with no equipment in a 20-minute window. It returned a clear "no matching recipes" message. Most Food.com recipes need some equipment, and Bread drops recipes whose equipment needs are unknown rather than guess.
- **No ranker violated the equipment or time limits,** because all three share the same hard filters.
- **The ranking weights are hand-set, not learned.** They also differ from the Phase 1 proposal (0.50 / 0.30 / 0.20) because a rating-quality signal was added. Fitting the weights to labelled data is future work.
- **High-coverage picks can look odd.** For "chicken, rice, garlic, onion, salt" the top pick is "Scrambled eggs and olives": it uses only onion and salt, but it has just 4 ingredients and is very quick, so it scores high.
- **Speed:** a rank request takes 487 ms on average (median 446 ms, max 925 ms) over the full catalog.

## 3. Prep scheduling (Gemini)

![Scheduling validity](evaluation/charts/3_scheduling_validity.png)

**Setup**
- **Task:** fit a chosen recipe's steps into the student's free time windows.
- **Test set:** 15 fictional cases. Each takes the top recipe from a ranking case and pairs it with one of three window shapes: a single 60-minute evening slot, two 45-minute slots on different days, or a 90-minute weekend slot.
- **Validator:** every schedule must:
  - fit inside a window,
  - have no overlapping blocks,
  - have each block's duration match its start and end times,
  - cover the recipe's steps in their original order.

**Results**

| Output | Valid |
|---|---|
| Raw Gemini output | **67% (10/15)**: 4 rejected by the validator, 1 Google API error (503 "high demand") |
| Deterministic fallback alone | 100% (15/15) |
| **Shipped pipeline** (Gemini, then validator, then fallback) | **100% (15/15)**: 10 by Gemini, 5 by the fallback |

**Notes**
- **Why the validator matters.** One in three raw Gemini answers would have shown the student an impossible or incomplete plan. Each of those was caught and replaced with the fallback schedule. The UI labels which source made the plan ("Scheduled by Gemini" or "Offline fallback schedule").
- **Gemini is slow and variable:** mean 8.7 s, median 3.8 s, worst case 47.6 s, including retries after 503 errors. The fallback takes under 1 ms.
- **What Gemini adds:** it merges or splits steps and adds food-safety reminders.
- **What we did not measure:** the Phase 1 target of "at most one user edit for 80% of schedules" needs real users, so it is untested.

## 4. Response time

![Latency](evaluation/charts/4_latency.png)

## Overall limits

- **All test cases are synthetic and written by the team.** The results show the components behave as designed and beat simple baselines. They are not a user study.
- **Allergen data in Food.com is unverified.** Bread therefore removes every recipe with unknown allergen data when any exclusion is selected, which is safe but often leaves no results. The ranking evaluation runs without exclusions.
- **Only 21% of Food.com ingredient rows have usable quantities.** Unknown amounts are shown as "(amount not listed)" rather than invented.
- **The 20 ranking and 15 scheduling cases are small samples,** and the Gemini results will vary between runs.
