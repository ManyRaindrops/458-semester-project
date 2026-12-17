# BREAD demo guide

This guide is written for the Windows + WSL setup used to record the demo:

- **Repository:** `C:\Users\smirz\458-semester-project`, which WSL sees as `/mnt/c/Users/smirz/458-semester-project`.
- **Backend:** Python virtual environment in WSL at `~/bread-venv`.
- **Frontend:** Node.js LTS on Windows at `C:\Program Files\nodejs`.
- **Gemini key:** in `bread-api/.env`, which is git-ignored and never committed.

## What this build uses

- **Catalog:** the backend uses the local Food.com SQLite sample, `bread-api/data/processed/recipes.db`. It contains **6,672 recipes** chosen from 522,517 source rows, covering breakfast, main dish, lunch, pasta/rice/grains, soups/stews and vegetables. If the database is missing, the backend falls back to the three original fixture recipes.
- **Scheduling:** done by **Gemini (`gemini-3.5-flash-lite`)** when `GEMINI_API_KEY` is set. Every Gemini answer is checked by a validator, and if it's invalid or the API fails, the deterministic fallback builds the plan instead. The Plan screen shows which source made the plan: "Scheduled by Gemini" or "Offline fallback schedule".
- **Quantities:** Food.com quantity data is incomplete. Only about 21% of ingredient rows have a usable amount, so missing amounts show as "(amount not listed)".
- **Allergens:** allergen data is unverified. Selecting any **Avoid** chip removes every recipe with unknown allergen data, which usually leaves no results. **Leave Avoid empty for the demo.**

## One-time setup (already done on this machine)

**Backend environment (WSL):**

```sh
cd /mnt/c/Users/smirz/458-semester-project
python3 -m venv ~/bread-venv
~/bread-venv/bin/pip install -r bread-api/requirements.txt -r bread-api/requirements-preprocess.txt matplotlib
```

**Gemini key:** copy `bread-api/.env.example` to `bread-api/.env` and set `GEMINI_API_KEY=...`.

**Food.com database.** Download the dataset from [Kaggle: Food.com Recipes and Reviews](https://www.kaggle.com/datasets/irkaal/foodcom-recipes-and-reviews) to `C:\Users\smirz\Downloads\archive.zip`. Then extract only `recipes.parquet` and build the database. This takes about a minute:

```sh
cd /mnt/c/Users/smirz/458-semester-project
mkdir -p bread-api/data/raw
unzip -o -j /mnt/c/Users/smirz/Downloads/archive.zip recipes.parquet -d bread-api/data/raw
~/bread-venv/bin/python bread-api/data/preprocess.py \
  --input bread-api/data/raw/recipes.parquet \
  --output bread-api/data/processed/recipes.db \
  --limit 10000 --seed 42 --batch-size 256
```

The run should report 6,672 recipes. `data/raw/` and `data/processed/` are git-ignored.

**Frontend packages (PowerShell):** run `npm install` from `C:\Users\smirz\458-semester-project\bread-ui`.

## Start the demo

**Terminal 1, the backend in WSL.** Port 8000 is shared with Windows, so the browser can reach it:

```sh
wsl -e bash -lc "cd /mnt/c/Users/smirz/458-semester-project && ~/bread-venv/bin/python -m uvicorn main:app --app-dir bread-api --host 0.0.0.0 --port 8000"
```

**Terminal 2, the frontend in PowerShell:**

```powershell
cd C:\Users\smirz\458-semester-project\bread-ui
npm run dev
```

Open `http://localhost:5173`. Check that the backend is up at `http://localhost:8000/docs`.

To show only the canned UI without the backend, run `npm run dev:mock` instead. Mock data is not Food.com output, and its "Gemini" label is fake, so don't use it for the AI part of the video.

## Recommended walkthrough (about 3 minutes of video)

1. **Pantry:** leave **Avoid** empty, keep **Skillet** selected and keep the default Thu 6:00–6:45 PM window. Type `chicken, rice, garlic, onion, salt, mysteryfruitxyz` and click **Find recipes**.
2. **Matching (AI component 1):**
   - Each typed item is mapped to a catalog ingredient with a confidence, e.g. `chicken → Chicken · 99%`.
   - Point out `mysteryfruitxyz → No match`: the matcher refuses to guess.
   - Optionally show fuzzy matching: on the Pantry screen, type misspellings such as `tomatos, brocoli, chx breast`.
3. **Ranking (AI component 2):**
   - Show the score breakdown bars (pantry match, time efficiency, variety, rating quality) and "Matches X of Y listed ingredients".
   - The first card ("Scrambled eggs and olives") is a heuristic quirk: it's very short and fast, so it scores high. **Open the second card, "Tex-Mex Mexican Rice recipe from Gigi", for the plan**, since it uses 4 of 6 ingredients.
4. **Servings:** change servings with + / −. Amounts the recipe lists will scale; unknown ones stay "(amount not listed)".
5. **Plan (AI component 3):** click **Build prep plan** and **wait for the progress bar to finish**. Gemini can take 5–15 seconds or more when Google is busy. Then show:
   - the **Scheduled by Gemini** badge,
   - the timeline inside the 6:00–6:45 window,
   - the food-safety warning,
   - checking off a shopping item and a step,
   - **Edit**, then changing a step.
6. **Save:** click **Save plan**, open **Saved**, reload the page and show the plan is still there. Plans are stored in browser localStorage.
7. **Evidence:** cut to the charts in `evaluation/charts/`. See the next section.

If Gemini is down or slow during recording, the plan still appears, labelled **Offline fallback schedule**. That's worth saying on camera: the validator and fallback are exactly what keep the app usable.

## Evidence to show (from EVALUATION.md)

| Chart | One-line takeaway |
|---|---|
| `1_matching_accuracy.png` | Bread matches 91% of messy pantry entries vs 56% for exact-string lookup. |
| `2_ranking_vs_baselines.png` | Bread's top 3 use 49% pantry ingredients vs 16% for filter-only; about 2 items to buy instead of 8. |
| `3_scheduling_validity.png` | Raw Gemini is valid 67% of the time; with the validator and fallback, 100% of shipped plans are valid. |
| `4_latency.png` | Ranking takes about 0.5 s; Gemini takes about 9 s on average, which is why the fallback exists. |

To regenerate the evaluation (it makes about 15 live Gemini calls and takes about 3 minutes):

```sh
wsl -e bash -lc "cd /mnt/c/Users/smirz/458-semester-project && ~/bread-venv/bin/python bread-api/evaluate.py"
```

## Checks before recording

```sh
wsl -e bash -lc "cd /mnt/c/Users/smirz/458-semester-project/bread-api && ~/bread-venv/bin/python -m unittest discover -s tests"
```

```powershell
cd C:\Users\smirz\458-semester-project\bread-ui
npm test; npm run lint; npm run build
```

Expected results:

- **Backend:** 14 tests covering matching, filters, the database build, the fallback and the schedule validator.
- **Frontend:** 4 tests covering unmatched pantry IDs, label formatting, nullable times and unknown vs zero quantities.

## Fixture regression scenarios

These outcomes apply only to the three hand-authored fixture recipes, not to the Food.com sample. To run against the fixtures without touching the Food.com database, start the backend with a separate database path:

```sh
wsl -e bash -lc "cd /mnt/c/Users/smirz/458-semester-project && RECIPE_DB_PATH=/tmp/bread-fixture-demo.db ~/bread-venv/bin/python -m uvicorn main:app --app-dir bread-api --host 0.0.0.0 --port 8000"
```

| Pantry | Settings (all Thu from 18:00) | Expected result |
|---|---|---|
| `chicken breast, rice, eggs, garlic, onion, soy sauce` | dairy exclusion, skillet and rice cooker, until 18:45 | **Chicken and Scallion Rice Bowl**, 4/5 ingredients, 30 min |
| `eggs, rice, green onions, soy sauce` | skillet, until 18:20 | **Egg and Scallion Fried Rice**, 4/5 ingredients, 20 min |
| `chickpeas, tomatos, garlick, onion` | gluten exclusion, skillet, until 18:45 | **Chickpea and Tomato Skillet**, 4/5 ingredients |

In the last case, `tomatos` is matched by fuzzy matching and `garlick` by a curated alias.

## Licensing note

Check the Food.com dataset publisher's license and version on Kaggle before redistributing dataset-derived content. The dataset and the generated database are not committed to the repository.
