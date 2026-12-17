# Bread API

FastAPI service for BREAD. It uses a local SQLite recipe catalog, an indexed ingredient matcher/ranker, and optional Gemini scheduling with deterministic fallback.

## Setup and run

Using the verified Conda environment, from this directory:

```sh
PY=/Users/hanhtoozin/miniforge3/envs/bread/bin/python
"$PY" -m uvicorn main:app --reload
```

The API runs at `http://localhost:8000`; interactive documentation is at `http://localhost:8000/docs`. Browser requests from `http://localhost:5173` are allowed by the current CORS configuration.

## Recipe catalog

`recipes.json` is the bundled fixture source. On first access, `database.py` builds `data/processed/recipes.db` with recipes, ingredient aliases, and indexed recipe/ingredient relations. A dataset catalog is preserved across backend starts and is not silently replaced by the fixtures. Fixture entries are original examples with hand-authored quantities and servings; they are not validated for production use.

### Food.com dataset

Preferred source: [Food.com Recipes and Reviews](https://www.kaggle.com/datasets/irkaal/foodcom-recipes-and-reviews). The separate reviews file is not used. The file version and publisher license are not embedded in the local copy; verify those on the publisher page before redistributing. Do not commit the raw file or generated database.

Use the verified Conda environment (dependencies are installed):

```sh
PY=/Users/hanhtoozin/miniforge3/envs/bread/bin/python
"$PY" data/preprocess.py \
  --input "$HOME/Downloads/archive (1)/recipes.parquet" \
  --output data/processed/recipes.db --limit 10000 --seed 42 --batch-size 256
```

The importer streams batches, validates that ingredient-part and quantity columns are present, preserves their positional alignment, records mismatches, and keeps quantities nullable when missing or unparseable. It does not read reviews or accept the older `Recipes.csv` interactions schema, which lacks source quantities. It creates a temporary DB, checks integrity, then atomically replaces the output. Summary statistics are written to `data/processed/preprocessing_stats.json`.

The completed import scanned 522,517 rows and retained 6,672 recipes across six practical categories. The 10,000 limit is an upper bound. SQLite integrity passed with no foreign-key violations. See the root `EVALUATION.md` for catalog metrics, quantity alignment quality, API checks, and performance comparisons.

To prepare candidates from a locally downloaded RecipeNLG CSV, run:

```sh
python import_recipenlg.py /path/to/RecipeNLG.csv --limit 100 --source Gathered --output /private/tmp/recipe_candidates.json
```

The importer requires RecipeNLG columns `title`, `ingredients`, `directions`, `link`, `source`, and `NER`. It creates a review file and **does not** add data to the runtime catalog. Confirm the current [Kaggle listing](https://www.kaggle.com/datasets/wilmerarltstrmberg/recipe-dataset-over-2m) and [official RecipeNLG terms](https://recipenlg.cs.put.poznan.pl/dataset) before use. The official terms limit use to non-commercial research and education. Review every candidate's ingredient parsing, quantities, time, equipment, dietary tags, allergens, and directions before promotion. Do not commit the full downloaded dataset or redistribute candidates without confirming permission.

## Routes

### `POST /api/rank`

Accepts `pantry_text`, `exclusions`, `equipment`, and `free_windows`. Ingredient matching uses exact aliases followed by character 2–4-gram TF-IDF/cosine similarity (scikit-learn when installed, a sparse standard-library fallback otherwise). SQLite returns recipes that share matched ingredient IDs; the ranker enforces duration, known equipment and allergen-metadata policy. The weighted score uses pantry coverage, time efficiency, source rating when available, and category diversity. Missing ingredient quantities remain nullable.

### `POST /api/schedule`

Accepts `recipe_id`, `servings`, and `free_windows`; the recipe is looked up in the same local catalog. If `GEMINI_API_KEY` is configured, the scheduler asks Gemini for structured schedule blocks and independently validates times, windows, and overlaps. Invalid output or an unavailable service uses the deterministic fallback. A recipe that cannot fit an available window returns an empty schedule with a reason.

To enable Gemini, set `GEMINI_API_KEY` in the process environment or in a local `.env` file. Keep credentials private and out of source control.

## Modules

- `main.py` — FastAPI request models, CORS, and route handlers.
- `recipes.json` — bundled curated fixture source.
- `database.py` — SQLite catalog builder, ingredient vocabulary and indexed candidate queries.
- `data/preprocess.py` — bounded Food.com CSV/Parquet import and database verification.
- `ranker.py` — cached TF-IDF matcher, constraint filtering, and explainable weighted score.
- `import_recipenlg.py` — converts a local RecipeNLG CSV into a review-only candidate file.
- `scheduler.py` — optional Gemini structured output, window validation, and deterministic fallback.
