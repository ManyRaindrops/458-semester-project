# Bread: Pantry-Aware Recipe and Meal Prep Assistant

Bread is a prototype for helping students plan meals around ingredients on hand, dietary exclusions, kitchen equipment, and free time. The project currently includes a React frontend and a FastAPI backend. The frontend can run with canned mock responses for a UI demonstration or call the backend locally.

## Current progress

- The frontend has Pantry, Recipes, Plan, and Saved screens. It supports pantry text, exclusion and equipment selections, free-time windows, recipe cards, servings, a checkable/editable prep plan, a shopping checklist, and saved plans in browser `localStorage`.
- The frontend mock mode provides canned UI responses. FastAPI mode calls calculated local ranking and schedule logic.
- `POST /api/rank` normalizes pantry terms through aliases and character 2–4-gram TF-IDF/cosine similarity, retrieves candidates through SQLite's ingredient index, applies exclusion/equipment/time filters, and uses a weighted score. Rating quality contributes only where a source rating exists.
- `POST /api/schedule` looks up the selected recipe and validates Gemini schedule output independently. When Gemini is unconfigured or output is invalid, the backend uses a deterministic fallback schedule.
- The runtime now uses the processed Food.com sample when `bread-api/data/processed/recipes.db` exists; otherwise it initializes the three original fixtures. The root `Recipes.csv` uses the older Food.com interactions schema and is explicitly rejected by the importer because it lacks ingredient quantities.

## Run the frontend mock

Requirements: Node.js and npm.

```sh
cd bread-ui
npm install
npm run dev:mock
```

Open the local URL printed by Vite (usually `http://localhost:5173`). The mock mode is configured in `bread-ui/.env.mock` and does not require the API server.

## Run the FastAPI backend

From the repository root (the verified Conda environment):

```sh
PY=/Users/hanhtoozin/miniforge3/envs/bread/bin/python
cd bread-api
"$PY" -m uvicorn main:app --reload
```

The API is available at `http://localhost:8000`; FastAPI's interactive API page is at `http://localhost:8000/docs`.

The first catalog access creates the SQLite database from the bundled fixture source. To build it explicitly:

```sh
cd bread-api
python -c 'from database import initialize_database; print(initialize_database())'
python -m unittest discover -s tests -v
```

To call the backend from the frontend, open a second terminal:

```sh
cd bread-ui
npm install
npm run dev
```

The default frontend mode is `fastapi`, which sends requests to `http://localhost:8000`. The backend CORS configuration currently permits `http://localhost:5173`.

## Optional Gemini scheduling

The scheduler reads `GEMINI_API_KEY` from the backend process environment or a `.env` file loaded by `python-dotenv`. To enable the Gemini call, create `bread-api/.env` with:

```dotenv
GEMINI_API_KEY=your_key_here
```

Keep the key private and do not commit `.env`. Copy `bread-api/.env.example` to `bread-api/.env` and add a key only to enable Gemini. Without a key, the backend uses its deterministic schedule fallback.

## Architecture

```mermaid
flowchart LR
  D[Food.com recipes Parquet] --> P[Bounded preprocessing]
  P --> S[(SQLite recipes and ingredient index)]
  S --> M[TF-IDF ingredient matcher]
  M --> C[Indexed candidate retrieval]
  C --> R[Constraint filtering and weighted ranking]
  R --> A[FastAPI]
  A --> U[React Pantry / Recipes / Plan / Saved]
  U --> L[(Browser localStorage)]
  A --> G[Optional Gemini scheduler]
  G --> V[Schedule validation and local fallback]
```

The offline fixture path needs no dataset download. SQLite replaces the need for Supabase credentials or hosting for this single-user MVP.

## Food.com data and preprocessing

The preferred source is [Food.com Recipes and Reviews on Kaggle](https://www.kaggle.com/datasets/irkaal/foodcom-recipes-and-reviews). The local `recipes.parquet` footer contains the expected ingredient parts, quantities, recipe instructions, durations and serving fields. The separate reviews Parquet is not used. File version and publisher license metadata were not available in the local file, so verify those on Kaggle before redistribution or commercial use. Recipe text remains subject to its original source's rights.

Using the dedicated Conda environment, run from the repository root (dependencies are already installed):

```sh
PY=/Users/hanhtoozin/miniforge3/envs/bread/bin/python
"$PY" bread-api/data/preprocess.py \
  --input "$HOME/Downloads/archive (1)/recipes.parquet" \
  --output bread-api/data/processed/recipes.db \
  --limit 10000 --seed 42 --batch-size 256
```

This run scanned 522,517 source rows and retained 6,672 recipes across six practical categories after duration, ingredient-count, instruction, duplicate-content, and category filters. The 10,000 value is an upper bound, not a target. The importer validates the quantity-bearing schema and rejects the older `Recipes.csv` format. It streams Parquet batches, preserves quantity/ingredient alignment, builds a temporary SQLite database, verifies it, then atomically replaces the output. It never reads or alters raw dataset files. The generated DB and preprocessing stats are Git-ignored.

## Fixture and database

On first backend access, `bread-api/database.py` builds SQLite from the curated source `bread-api/recipes.json` if no processed dataset DB exists. SQLite stores recipes, ingredient aliases and indexed recipe/ingredient relations. The fixtures have explicit quantities and servings; the Food.com source may omit them and the UI displays that as unknown instead of fabricating values. Imported Food.com allergen metadata is unverified, so selecting an allergen exclusion conservatively filters those recipes.

To prepare candidates from a RecipeNLG CSV, first download it yourself from [the Kaggle dataset](https://www.kaggle.com/datasets/wilmerarltstrmberg/recipe-dataset-over-2m) and review the [official RecipeNLG terms](https://recipenlg.cs.put.poznan.pl/dataset). Those terms restrict use to non-commercial research and education. Do not commit the downloaded dataset or redistribute generated candidates without confirming permission. From `bread-api`, run:

```sh
python import_recipenlg.py /path/to/RecipeNLG.csv --limit 100 --source Gathered --output /private/tmp/recipe_candidates.json
```

The script creates a staging file, not live recipes. Review ingredient names and quantities, instructions, time, equipment, dietary tags, and allergens manually before adding any record to `recipes.json`. Unknown allergen metadata is treated conservatively by the ranker.

## Main files

| Path | Purpose |
| --- | --- |
| `bread-ui/src/App.jsx` | App state and navigation between screens; API flow and saving plans |
| `bread-ui/src/api.js` | Mock responses and HTTP calls to FastAPI |
| `bread-ui/src/screens/` | Pantry, recipe results, plan, and saved-plan UI |
| `bread-ui/src/utils.js` | Formatting helpers and browser local-storage persistence |
| `bread-api/main.py` | FastAPI request models and `/api/rank`, `/api/schedule` routes |
| `bread-api/scheduler.py` | Gemini scheduling, deterministic fallback, and independent schedule validation |
| `bread-api/recipes.json` | Original fixture source |
| `bread-api/database.py` | SQLite schema, fixture initialization, indexed candidate retrieval |
| `bread-api/data/preprocess.py` | Bounded CSV/Parquet preprocessing and atomic database build |
| `bread-api/ranker.py` | Cached alias/TF-IDF matcher, constraints, and weighted ranking |
| `bread-api/import_recipenlg.py` | Converts a local RecipeNLG CSV into review-only candidates |

## Known limitations and next work

The processed local SQLite catalog takes precedence over the three-entry fixture after import. FastAPI/TestClient and the frontend API adapter contract have been verified against it; full browser end-to-end testing and a live port-bound server check remain unverified in this sandbox. Food.com allergen metadata is unverified, and some equipment is inferred from instructions; do not treat recommendations as allergen-safe. Only 21.65% of retained ingredient rows had a quantity that could be safely aligned to its ingredient. The weighted ranker is a heuristic, not a trained neural model. See [EVALUATION.md](EVALUATION.md) for measured results and limits.

See [IMPLEMENTATION_PROGRESS.md](IMPLEMENTATION_PROGRESS.md), [EVALUATION.md](EVALUATION.md), and [DEMO_GUIDE.md](DEMO_GUIDE.md) for completed work, observed fixture results, and remaining limitations.
