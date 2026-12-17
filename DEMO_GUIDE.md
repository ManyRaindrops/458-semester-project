# BREAD demo guide

## What this build uses

The normal backend uses the local Food.com SQLite sample when `bread-api/data/processed/recipes.db` exists. The sample contains **6,672 recipes** selected from 522,517 source rows, spread across breakfast, main dish, lunch, pasta/rice/grains, soups/stews, and vegetables. If the processed database is absent, the backend creates the three original fixture recipes instead.

Food.com quantity data is incomplete. Only 21.65% of the retained ingredient rows have a quantity that could be safely aligned to its ingredient. Missing quantities and servings stay unknown in the UI. Allergen metadata is unverified; selecting any allergen exclusion conservatively removes recipes with unknown allergen status, which can leave no results. For a real-data demo, leave exclusions off.

## Start the real-catalog demo

Use the installed Conda environment. In one terminal, from the repository root:

```sh
PY=/Users/hanhtoozin/miniforge3/envs/bread/bin/python
"$PY" -m uvicorn main:app --app-dir bread-api --reload
```

In another terminal:

```sh
cd bread-ui
npm run dev
```

Open the Vite URL, usually `http://localhost:5173`. The regular mode calls FastAPI on port 8000. To show canned UI responses without the backend, use `npm run dev:mock` from `bread-ui` instead; mock data is not Food.com output.

## Recommended real-data walkthrough

1. On Pantry, leave **Avoid** empty for this dataset and keep the default 45-minute window and skillet selection.
2. Enter `chicken, rice, garlic, onion, salt, mysteryfruitxyz`, then click **Find recipes**. If that specific pantry combination produces no candidates under the current data filters, try `rice, onion, salt` and keep the same time and equipment constraints.
3. The results screen shows matched pantry items and up to three ranked recipes. An unmatched term is shown as `mysteryfruitxyz → No match`; the screen remains usable when `normalized_id` is null. Ranking scores and pantry coverage are heuristics, not relevance guarantees.
4. Review **To buy**. A missing source amount displays as **Quantity not specified**. If the recipe has no source serving count, the UI says quantities cannot be scaled. A known zero remains zero.
5. Choose **Build prep plan**. With no `GEMINI_API_KEY`, the deterministic fallback schedules the recipe's ordered steps into the available window. Toggle steps and shopping items, then edit a step to demonstrate the plan controls.
6. Choose **Save plan**, open **Saved**, and reopen or delete the plan. Saved plans are kept in browser localStorage.

The matcher returns a pantry entry for each entered term, including unmatched terms. If no recipe satisfies the pantry, time, equipment, and exclusion constraints, the result screen explains that there are no matching recipes and offers **Edit pantry**.

## Verify the nullable-metadata regression

Use an ingredient string that does not match the imported vocabulary, such as `rice, mysteryfruitxyz`, and click **Find recipes**. Confirm that the pantry matching area shows `mysteryfruitxyz → No match`, results or the no-results message still render, and the console has no `prettyLabel(...).replace` TypeError. To exercise the unexpected-render fallback, the app-level error boundary displays a reload message if a render exception occurs.

Frontend regression checks:

```sh
cd bread-ui
npm test
npm run lint
npm run build
```

The four Node tests cover nullable pantry IDs, malformed label inputs, nullable time/safety values, and unknown versus zero quantities. These are utility-level regression checks; run the browser walkthrough above for a visual check.

## Fixture regression scenarios

These exact outcomes apply only to the original three hand-authored fixtures, not to the Food.com sample:

- Pantry `chicken breast, rice, eggs, garlic, onion, soy sauce`, dairy exclusion, skillet and rice cooker, Thu 18:00–18:45 → **Chicken and Scallion Rice Bowl**, 4/5 listed ingredients, 30 minutes.
- Pantry `eggs, rice, green onions, soy sauce`, skillet, Thu 18:00–18:20 → **Egg and Scallion Fried Rice**, 4/5 listed ingredients, 20 minutes.
- Pantry `chickpeas, tomatos, garlick, onion`, gluten exclusion, skillet, Thu 18:00–18:45 → **Chickpea and Tomato Skillet**, 4/5 listed ingredients; `tomatos` uses fuzzy matching and `garlick` uses a curated alias.

To use an isolated fixture database without replacing the imported Food.com database, start the backend with a separate path:

```sh
RECIPE_DB_PATH=/private/tmp/bread-fixture-demo.db \
  /Users/hanhtoozin/miniforge3/envs/bread/bin/python -m uvicorn main:app --app-dir bread-api --reload
```

## Evaluation and limits

FastAPI `TestClient` verified health, ranking, scheduling fallback, invalid-window validation, and CORS against the imported catalog. The frontend API adapter contract, build, and lint also pass. A manual browser walkthrough is still recommended for the visual flow. See [EVALUATION.md](EVALUATION.md) for catalog quality, comparative latency, and verification details. Check the dataset publisher's license and version before redistributing dataset-derived content.
