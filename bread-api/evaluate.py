"""Comparative evaluation of Bread's AI components against simple baselines.

Run from the repository root (uses the active recipe catalog, normally the
processed Food.com SQLite sample):

    python bread-api/evaluate.py            # everything, including live Gemini
    python bread-api/evaluate.py --no-gemini

Writes evaluation/results.json and PNG charts to evaluation/charts/.

What is compared (see EVALUATION.md for interpretation and limits):
  1. Pantry matching  - Bread matcher (aliases + char TF-IDF) vs exact-string lookup.
  2. Recipe ranking   - Bread weighted ranker vs filter-only (catalog order) and
                        filter + random selection, on 20 synthetic pantries.
  3. Prep scheduling  - raw Gemini output vs deterministic fallback vs the shipped
                        pipeline (Gemini + validator + fallback) on 15 fictional schedules.
All inputs are synthetic/fictional; no personal data is sent to Gemini.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ranker  # noqa: E402
import scheduler  # noqa: E402
from database import catalog_recipe_count, load_ingredient_vocabulary  # noqa: E402

OUT_DIR = HERE.parent / "evaluation"
CHART_DIR = OUT_DIR / "charts"

# --------------------------------------------------------------------------
# 1. Pantry matching cases: (what a student types, acceptable canonical names)
#    An empty tuple means the correct answer is "no match".
# --------------------------------------------------------------------------
MATCH_CASES: list[tuple[str, str, tuple[str, ...]]] = [
    # category, input, acceptable names
    ("exact", "garlic", ("garlic",)),
    ("exact", "onion", ("onion",)),
    ("exact", "salt", ("salt",)),
    ("exact", "butter", ("butter",)),
    ("exact", "milk", ("milk",)),
    ("exact", "olive oil", ("olive oil",)),
    ("exact", "soy sauce", ("soy sauce",)),
    ("exact", "brown sugar", ("brown sugar",)),
    ("plural/case", "Onions", ("onion", "onions")),
    ("plural/case", "EGGS", ("egg", "eggs")),
    ("plural/case", "Tomatoes", ("tomato", "tomatoes")),
    ("plural/case", "carrots", ("carrot", "carrots")),
    ("plural/case", "Potatoes", ("potato", "potatoes")),
    ("misspelling", "tomatos", ("tomato", "tomatoes")),
    ("misspelling", "brocoli", ("broccoli",)),
    ("misspelling", "garlick", ("garlic",)),
    ("misspelling", "cinamon", ("cinnamon",)),
    ("misspelling", "spinnach", ("spinach", "fresh spinach")),
    ("misspelling", "zuchini", ("zucchini",)),
    ("misspelling", "parmesean cheese", ("parmesan cheese",)),
    ("misspelling", "mozarella cheese", ("mozzarella cheese",)),
    ("misspelling", "chiken breast", ("chicken breast", "chicken breasts", "boneless skinless chicken breast", "boneless skinless chicken breasts")),
    ("shorthand", "chx breast", ("chicken breast", "chicken breasts", "boneless skinless chicken breast", "boneless skinless chicken breasts")),
    ("shorthand", "green onions", ("green onion", "green onions", "scallion", "scallions")),
    ("extra words", "leftover rice", ("rice", "cooked rice", "white rice", "long grain rice")),
    ("extra words", "2 chicken breasts", ("chicken breast", "chicken breasts", "boneless skinless chicken breast", "boneless skinless chicken breasts")),
    ("extra words", "a can of black beans", ("black beans", "black bean")),
    ("extra words", "frozen peas", ("frozen peas", "peas")),
    ("extra words", "shredded cheddar cheese", ("cheddar cheese", "shredded cheddar cheese")),
    ("extra words", "fresh lemon juice", ("lemon juice", "fresh lemon juice")),
    ("not food / unknown", "mysteryfruitxyz", ()),
    ("not food / unknown", "asdfgh", ()),
    ("not food / unknown", "unicorn meat", ()),
    ("not food / unknown", "phone charger", ()),
]

# --------------------------------------------------------------------------
# 2. Ranking cases: 20 synthetic student pantries with equipment and free time.
# --------------------------------------------------------------------------
def _w(day: str, start: str, end: str, i: int = 1) -> dict[str, Any]:
    return {"id": i, "day": day, "start": start, "end": end}

RANK_CASES: list[dict[str, Any]] = [
    {"pantry": "chicken, rice, garlic, onion, salt", "equipment": ["skillet"], "windows": [_w("Thu", "18:00", "18:45")]},
    {"pantry": "eggs, butter, milk, salt, bread", "equipment": ["skillet"], "windows": [_w("Mon", "07:30", "07:50")]},
    {"pantry": "pasta, garlic, olive oil, parmesan cheese, salt", "equipment": ["stovetop"], "windows": [_w("Tue", "19:00", "19:40")]},
    {"pantry": "ground beef, onion, tomatoes, chili powder, kidney beans", "equipment": ["stovetop", "skillet"], "windows": [_w("Sun", "17:00", "18:30")]},
    {"pantry": "potatoes, butter, milk, salt, pepper", "equipment": ["stovetop", "oven"], "windows": [_w("Sat", "17:00", "18:00")]},
    {"pantry": "oats, milk, banana, honey, cinnamon", "equipment": ["stovetop", "microwave"], "windows": [_w("Wed", "07:00", "07:20")]},
    {"pantry": "tortillas, cheddar cheese, black beans, salsa", "equipment": ["skillet", "microwave"], "windows": [_w("Fri", "12:00", "12:30")]},
    {"pantry": "salmon, lemon, garlic, olive oil, salt", "equipment": ["oven"], "windows": [_w("Thu", "18:00", "19:00")]},
    {"pantry": "rice, eggs, soy sauce, green onions, frozen peas", "equipment": ["skillet", "rice cooker"], "windows": [_w("Mon", "18:00", "18:40")]},
    {"pantry": "chicken breast, broccoli, soy sauce, garlic, ginger", "equipment": ["skillet"], "windows": [_w("Wed", "18:30", "19:15")]},
    {"pantry": "lentils, onion, carrots, garlic, cumin", "equipment": ["stovetop"], "windows": [_w("Sun", "16:00", "17:30")]},
    {"pantry": "spinach, eggs, feta cheese, onion", "equipment": ["skillet", "oven"], "windows": [_w("Sat", "10:00", "10:45")]},
    {"pantry": "bread, peanut butter, banana, honey", "equipment": ["microwave"], "windows": [_w("Tue", "08:00", "08:15")]},
    {"pantry": "canned tuna, mayonnaise, celery, bread", "equipment": [], "windows": [_w("Thu", "12:00", "12:20")]},
    {"pantry": "zucchini, tomatoes, onion, garlic, olive oil", "equipment": ["skillet", "oven"], "windows": [_w("Fri", "18:00", "19:00")]},
    {"pantry": "chickpeas, tomatoes, onion, garlic, curry powder", "equipment": ["stovetop"], "windows": [_w("Mon", "18:00", "18:50")]},
    {"pantry": "sweet potatoes, black beans, onion, cumin, tortillas", "equipment": ["oven", "skillet"], "windows": [_w("Wed", "17:30", "18:45")]},
    {"pantry": "pork chops, apples, onion, butter, salt", "equipment": ["skillet", "oven"], "windows": [_w("Sun", "17:00", "18:00")]},
    {"pantry": "mushrooms, rice, onion, butter, chicken broth", "equipment": ["stovetop"], "windows": [_w("Tue", "18:00", "19:00")]},
    {"pantry": "shrimp, garlic, butter, lemon, pasta", "equipment": ["stovetop", "skillet"], "windows": [_w("Sat", "19:00", "19:40")]},
]

# Window shapes reused to build 15 fictional scheduling cases.
SCHEDULE_WINDOW_SETS: list[list[dict[str, Any]]] = [
    [_w("Thu", "18:00", "19:00")],
    [_w("Mon", "17:00", "17:45"), _w("Tue", "17:00", "17:45", 2)],
    [_w("Sat", "11:00", "12:30")],
]


def _norm(text: str) -> str:
    return ranker._normalize(text)


def evaluate_matching() -> dict[str, Any]:
    vocab = load_ingredient_vocabulary()
    id_to_name = {item["id"]: item["name"] for item in vocab}
    exact_lookup: dict[str, str] = {}
    for item in vocab:
        for alias in [item["name"], *item.get("aliases", [])]:
            exact_lookup.setdefault(_norm(alias), item["id"])

    rows = []
    for category, text, acceptable in MATCH_CASES:
        accept = {_norm(a) for a in acceptable}
        # Bread matcher
        started = time.perf_counter()
        _, results = ranker._match_pantry(text)
        bread_ms = (time.perf_counter() - started) * 1000
        bread_id = results[0]["normalized_id"] if results else None
        bread_name = id_to_name.get(bread_id) if bread_id else None
        # Exact-string baseline
        base_id = exact_lookup.get(_norm(text))
        base_name = id_to_name.get(base_id) if base_id else None

        def outcome(name: str | None) -> str:
            if not accept:
                return "correct" if name is None else "false match"
            if name is None:
                return "missed"
            return "correct" if _norm(name) in accept else "wrong match"

        rows.append({
            "category": category, "input": text, "acceptable": list(acceptable),
            "bread": bread_name, "bread_outcome": outcome(bread_name),
            "bread_confidence": results[0]["confidence"] if results else 0.0,
            "baseline": base_name, "baseline_outcome": outcome(base_name),
            "bread_ms": round(bread_ms, 2),
        })

    def summary(key: str) -> dict[str, Any]:
        n = len(rows)
        counts = {o: sum(1 for r in rows if r[key] == o) for o in ("correct", "missed", "wrong match", "false match")}
        by_cat: dict[str, float] = {}
        for cat in dict.fromkeys(r["category"] for r in rows):
            sub = [r for r in rows if r["category"] == cat]
            by_cat[cat] = round(sum(r[key] == "correct" for r in sub) / len(sub), 3)
        return {"accuracy": round(counts["correct"] / n, 3), "counts": counts, "accuracy_by_category": by_cat}

    return {
        "n_cases": len(rows),
        "bread": summary("bread_outcome"),
        "exact_baseline": summary("baseline_outcome"),
        "mean_bread_ms": round(statistics.mean(r["bread_ms"] for r in rows), 2),
        "cases": rows,
    }


def _filtered_candidates(case: dict[str, Any]) -> tuple[list[dict[str, Any]], set[str]]:
    """The same hard filters the ranker applies, without any scoring."""
    matched_ids, _ = ranker._match_pantry(case["pantry"])
    equipment = ranker._canonical_equipment(case["equipment"])
    minutes = ranker._available_minutes(case["windows"])
    ids = ranker.recipe_ids_for_ingredients(matched_ids, max_minutes=minutes)
    catalog = ranker._catalog_by_id()
    out = []
    for rid in sorted(ids):
        recipe = catalog.get(rid)
        if not recipe or recipe.get("equipment_status") == "unknown":
            continue
        if not ranker._canonical_equipment(recipe.get("required_equipment", [])).issubset(equipment):
            continue
        if minutes is not None and recipe["total_minutes"] > minutes:
            continue
        out.append(recipe)
    return out, matched_ids


def _top3_metrics(recipes: list[dict[str, Any]], matched_ids: set[str], case: dict[str, Any]) -> dict[str, Any]:
    minutes = ranker._available_minutes(case["windows"])
    equipment = ranker._canonical_equipment(case["equipment"])
    covs, missing, violations = [], [], 0
    for recipe in recipes:
        ings = recipe["ingredients"]
        have = sum(1 for i in ings if i["id"] in matched_ids)
        covs.append(have / len(ings))
        missing.append(len(ings) - have)
        if minutes is not None and recipe["total_minutes"] > minutes:
            violations += 1
        if not ranker._canonical_equipment(recipe.get("required_equipment", [])).issubset(equipment):
            violations += 1
    # "Useful" proxy: at least half the ingredients on hand and at most 3 to buy.
    useful = [c >= 0.5 and m <= 3 for c, m in zip(covs, missing)]
    return {
        "n": len(recipes),
        "mean_coverage": statistics.mean(covs) if covs else 0.0,
        "mean_missing": statistics.mean(missing) if missing else 0.0,
        "useful_rate": (sum(useful) / len(useful)) if useful else 0.0,
        "any_useful": any(useful),
        "violations": violations,
    }


def evaluate_ranking(seed: int = 42) -> dict[str, Any]:
    rng = random.Random(seed)
    catalog = ranker._catalog_by_id()
    rows = []
    for index, case in enumerate(RANK_CASES, 1):
        started = time.perf_counter()
        result = ranker.rank_recipes(case["pantry"], [], case["equipment"], case["windows"])
        bread_ms = (time.perf_counter() - started) * 1000
        candidates, matched_ids = _filtered_candidates(case)
        bread = [catalog[r["id"]] for r in result["top_recipes"]]
        filter_only = candidates[:3]
        random_pick = rng.sample(candidates, k=min(3, len(candidates)))
        rows.append({
            "case": index, "pantry": case["pantry"], "equipment": case["equipment"],
            "window_minutes": ranker._available_minutes(case["windows"]),
            "candidates_after_filters": len(candidates),
            "bread_titles": [r["title"] for r in result["top_recipes"]],
            "bread": _top3_metrics(bread, matched_ids, case),
            "filter_only": _top3_metrics(filter_only, matched_ids, case),
            "random": _top3_metrics(random_pick, matched_ids, case),
            "bread_ms": round(bread_ms, 1),
        })

    def agg(system: str) -> dict[str, Any]:
        answered = [r for r in rows if r[system]["n"] > 0]
        return {
            "cases_with_results": len(answered),
            "mean_pantry_coverage": round(statistics.mean(r[system]["mean_coverage"] for r in answered), 3) if answered else 0.0,
            "mean_items_to_buy": round(statistics.mean(r[system]["mean_missing"] for r in answered), 2) if answered else 0.0,
            "useful_recommendation_rate": round(statistics.mean(r[system]["useful_rate"] for r in answered), 3) if answered else 0.0,
            "cases_with_a_useful_pick": sum(r[system]["any_useful"] for r in rows),
            "constraint_violations": sum(r[system]["violations"] for r in rows),
        }

    latencies = [r["bread_ms"] for r in rows]
    return {
        "n_cases": len(rows),
        "bread": agg("bread"), "filter_only": agg("filter_only"), "random": agg("random"),
        "latency_ms": {"mean": round(statistics.mean(latencies), 1), "median": round(statistics.median(latencies), 1), "max": round(max(latencies), 1)},
        "cases": rows,
    }


def evaluate_scheduling(ranking: dict[str, Any], use_gemini: bool) -> dict[str, Any]:
    # Build 15 fictional cases: top recipe of each answered ranking case x window shapes.
    recipe_ids = []
    for row in ranking["cases"]:
        result = ranker.rank_recipes(RANK_CASES[row["case"] - 1]["pantry"], [], RANK_CASES[row["case"] - 1]["equipment"], RANK_CASES[row["case"] - 1]["windows"])
        if result["top_recipes"]:
            recipe_ids.append(result["top_recipes"][0]["id"])
    cases = []
    for i in range(15):
        if not recipe_ids:
            break
        cases.append({"recipe_id": recipe_ids[i % len(recipe_ids)], "windows": SCHEDULE_WINDOW_SETS[i % len(SCHEDULE_WINDOW_SETS)], "servings": 1 + i % 3})

    rows = []
    for i, case in enumerate(cases, 1):
        recipe = ranker.get_recipe(case["recipe_id"])
        row: dict[str, Any] = {"case": i, "recipe": recipe["title"], "steps": len(recipe.get("steps") or []), "windows": case["windows"]}
        started = time.perf_counter()
        fallback = scheduler.build_fallback_schedule(recipe, case["servings"], case["windows"])
        row["fallback_ms"] = round((time.perf_counter() - started) * 1000, 2)
        row["fallback_blocks"] = len(fallback["schedule_blocks"])
        row["fallback_valid"] = bool(fallback["schedule_blocks"]) and scheduler.validate_schedule(fallback["schedule_blocks"], case["windows"], recipe)
        if use_gemini:
            started = time.perf_counter()
            try:
                blocks = scheduler._gemini_schedule(recipe, case["servings"], case["windows"])
                row["gemini_status"] = "valid" if scheduler.validate_schedule(blocks, case["windows"], recipe) else "rejected by validator"
                row["gemini_blocks"] = len(blocks)
            except Exception as exc:  # API errors count as failures
                row["gemini_status"] = f"error ({type(exc).__name__})"
                row["gemini_blocks"] = 0
            row["gemini_ms"] = round((time.perf_counter() - started) * 1000)
            # Shipped pipeline outcome without a second API call: Gemini if valid, else fallback.
            row["pipeline_source"] = "gemini" if row["gemini_status"] == "valid" else "fallback"
            row["pipeline_valid"] = row["gemini_status"] == "valid" or row["fallback_valid"]
            time.sleep(1.0)  # stay well under free-tier rate limits
        rows.append(row)

    n = len(rows)
    out: dict[str, Any] = {
        "n_cases": n,
        "fallback_valid_rate": round(sum(r["fallback_valid"] for r in rows) / n, 3) if n else 0.0,
        "cases": rows,
    }
    if use_gemini and n:
        out["gemini_raw_valid_rate"] = round(sum(r["gemini_status"] == "valid" for r in rows) / n, 3)
        out["gemini_rejected"] = sum(r["gemini_status"] == "rejected by validator" for r in rows)
        out["gemini_errors"] = sum(r["gemini_status"].startswith("error") for r in rows)
        out["pipeline_valid_rate"] = round(sum(r["pipeline_valid"] for r in rows) / n, 3)
        out["pipeline_gemini_share"] = round(sum(r["pipeline_source"] == "gemini" for r in rows) / n, 3)
        gem = [r["gemini_ms"] for r in rows]
        out["gemini_latency_ms"] = {"mean": round(statistics.mean(gem)), "median": round(statistics.median(gem)), "max": max(gem)}
    return out


# --------------------------------------------------------------------------
# Charts
# --------------------------------------------------------------------------
def make_charts(results: dict[str, Any]) -> list[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    CHART_DIR.mkdir(parents=True, exist_ok=True)
    bread_c, base_c, alt_c = "#8B5000", "#B4B2A9", "#0F6E56"
    plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False})
    written = []

    def save(fig, name):
        path = CHART_DIR / name
        fig.tight_layout()
        fig.savefig(path, dpi=160)
        plt.close(fig)
        written.append(str(path.relative_to(HERE.parent)))

    # 1. Matching accuracy by input type
    m = results["matching"]
    cats = list(m["bread"]["accuracy_by_category"].keys())
    x = range(len(cats))
    fig, ax = plt.subplots(figsize=(10, 4.8))
    ax.bar([i - 0.2 for i in x], [m["exact_baseline"]["accuracy_by_category"][c] * 100 for c in cats], 0.4, label=f"Exact-string baseline ({m['exact_baseline']['accuracy']:.0%} overall)", color=base_c)
    ax.bar([i + 0.2 for i in x], [m["bread"]["accuracy_by_category"][c] * 100 for c in cats], 0.4, label=f"Bread matcher ({m['bread']['accuracy']:.0%} overall)", color=bread_c)
    ax.set_xticks(list(x), [c.replace(" / ", "/\n").replace(" words", "\nwords") for c in cats])
    ax.set_ylabel("Correct (%)")
    ax.set_ylim(0, 105)
    ax.set_title(f"Pantry matching accuracy by input type ({m['n_cases']} entries)")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=2)
    save(fig, "1_matching_accuracy.png")

    # 2. Ranking quality vs baselines
    r = results["ranking"]
    systems = [("Random\n(after filters)", "random", base_c), ("Filter-only\nbaseline", "filter_only", alt_c), ("Bread\nranker", "bread", bread_c)]
    metrics = [("Pantry coverage of top 3\n(% of ingredients on hand)", "mean_pantry_coverage", 100), ("Useful picks* (%)\n", "useful_recommendation_rate", 100)]
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.6))
    for ax, (label, key, scale) in zip(axes[:2], metrics):
        vals = [r[s][key] * scale for _, s, _ in systems]
        bars = ax.bar([n for n, _, _ in systems], vals, color=[c for _, _, c in systems])
        ax.bar_label(bars, fmt="%.0f")
        ax.set_title(label)
        ax.set_ylim(0, 100)
    vals = [r[s]["mean_items_to_buy"] for _, s, _ in systems]
    bars = axes[2].bar([n for n, _, _ in systems], vals, color=[c for _, _, c in systems])
    axes[2].bar_label(bars, fmt="%.1f")
    axes[2].set_title("Items to buy per recipe\n(lower is better)")
    fig.suptitle(f"Recipe ranking on {r['n_cases']} synthetic pantries  (*≥50% of ingredients on hand and ≤3 to buy)", fontsize=11)
    save(fig, "2_ranking_vs_baselines.png")

    # 3. Scheduling validity
    s = results["scheduling"]
    if "gemini_raw_valid_rate" in s:
        labels = ["Raw Gemini output", "Deterministic fallback", "Shipped pipeline\n(Gemini + validator + fallback)"]
        vals = [s["gemini_raw_valid_rate"] * 100, s["fallback_valid_rate"] * 100, s["pipeline_valid_rate"] * 100]
        fig, ax = plt.subplots(figsize=(8, 4.2))
        bars = ax.bar(labels, vals, color=[alt_c, base_c, bread_c])
        ax.bar_label(bars, fmt="%.0f%%")
        ax.set_ylim(0, 110)
        ax.set_ylabel("Schedules that pass validation (%)")
        ax.set_title(f"Prep scheduling on {s['n_cases']} fictional schedules "
                     f"\n(raw Gemini: {s['gemini_rejected']} rejected by validator, {s['gemini_errors']} API error)")
        save(fig, "3_scheduling_validity.png")

    # 4. Latency
    fig, ax = plt.subplots(figsize=(8, 3.6))
    names = ["Pantry match (per entry)", "Rank request", "Fallback schedule"]
    vals = [results["matching"]["mean_bread_ms"], r["latency_ms"]["mean"],
            statistics.mean(c["fallback_ms"] for c in s["cases"]) if s["cases"] else 0]
    colors = [bread_c, bread_c, base_c]
    if "gemini_latency_ms" in s:
        names.append("Gemini schedule")
        vals.append(s["gemini_latency_ms"]["mean"])
        colors.append(alt_c)
    bars = ax.barh(names, vals, color=colors)
    ax.bar_label(bars, labels=[f"{v:.2f} ms" if v < 10 else f"{v:,.0f} ms" for v in vals], padding=3)
    ax.set_xscale("log")
    ax.set_xlabel("Mean latency (ms, log scale)")
    ax.set_title("Response time per component")
    save(fig, "4_latency.png")
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-gemini", action="store_true", help="skip live Gemini calls")
    parser.add_argument("--charts-only", action="store_true", help="redraw charts from evaluation/results.json")
    args = parser.parse_args()
    if args.charts_only:
        print("\n".join(make_charts(json.loads((OUT_DIR / "results.json").read_text(encoding="utf-8")))))
        return
    import os
    use_gemini = not args.no_gemini and bool(os.getenv("GEMINI_API_KEY"))

    print(f"Catalog: {catalog_recipe_count()} recipes")
    ranker.initialize_recommender()
    results: dict[str, Any] = {"catalog_recipes": catalog_recipe_count(), "gemini_model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite") if use_gemini else None}
    print("1/3 matching ...")
    results["matching"] = evaluate_matching()
    print("2/3 ranking ...")
    results["ranking"] = evaluate_ranking()
    print(f"3/3 scheduling ({'with' if use_gemini else 'without'} Gemini) ...")
    results["scheduling"] = evaluate_scheduling(results["ranking"], use_gemini)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
    charts = make_charts(results)
    m, r, s = results["matching"], results["ranking"], results["scheduling"]
    print(f"\nMatching accuracy: Bread {m['bread']['accuracy']:.0%} vs exact baseline {m['exact_baseline']['accuracy']:.0%}")
    for key in ("bread", "filter_only", "random"):
        print(f"Ranking {key:12s} coverage {r[key]['mean_pantry_coverage']:.0%}  useful {r[key]['useful_recommendation_rate']:.0%}  "
              f"to-buy {r[key]['mean_items_to_buy']}  answered {r[key]['cases_with_results']}/{r['n_cases']}  violations {r[key]['constraint_violations']}")
    print(f"Scheduling fallback valid {s['fallback_valid_rate']:.0%}", end="")
    if "gemini_raw_valid_rate" in s:
        print(f" | raw Gemini valid {s['gemini_raw_valid_rate']:.0%} | pipeline valid {s['pipeline_valid_rate']:.0%}")
    else:
        print()
    print("Wrote evaluation/results.json and", ", ".join(charts))


if __name__ == "__main__":
    main()
