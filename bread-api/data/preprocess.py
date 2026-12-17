"""Bounded Food.com recipe importer for CSV and Parquet sources.

The importer streams source rows, keeps only a deterministic stratified sample,
and builds a temporary SQLite file before atomically replacing the requested DB.
It never reads or imports the separate reviews file.
"""

from __future__ import annotations

import argparse
import ast
import csv
from contextlib import closing
import hashlib
import json
import math
import os
import random
import re
import shutil
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Iterator

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from database import replace_catalog


PRACTICAL_CATEGORIES = (
    "breakfast", "sandwiches", "soups-stews", "salads", "pasta-rice-and-grains",
    "main-dish", "lunch", "vegetables", "side-dishes",
)
EXCLUDED_TAGS = {
    "desserts", "pies-and-tarts", "cookies-and-brownies", "candy",
    "dessert", "pie", "pies", "frozen-desserts", "frozen-dessert",
    "cakes", "cake", "cookies", "brownies", "beverages", "beverage",
}
CATEGORY_ALIASES = {
    "breakfast": "breakfast", "brunch": "breakfast",
    "sandwiches": "sandwiches", "sandwich": "sandwiches",
    "soup": "soups-stews", "soups": "soups-stews", "stew": "soups-stews", "stews": "soups-stews",
    "salad": "salads", "salads": "salads",
    "pasta": "pasta-rice-and-grains", "pasta-rice-and-grains": "pasta-rice-and-grains",
    "rice": "pasta-rice-and-grains", "grains": "pasta-rice-and-grains",
    "main-dish": "main-dish", "main-dishes": "main-dish", "one-dish-meal": "main-dish",
    "chicken": "main-dish", "chicken-breast": "main-dish", "beef": "main-dish",
    "pork": "main-dish", "poultry": "main-dish", "meat": "main-dish",
    "lamb-sheep": "main-dish", "turkey": "main-dish", "duck": "main-dish",
    "fish": "main-dish", "seafood": "main-dish", "shellfish": "main-dish",
    "lunch": "lunch", "lunch-snacks": "lunch",
    "vegetable": "vegetables", "vegetables": "vegetables", "vegetable-fruit": "vegetables",
    "side-dish": "side-dishes", "side-dishes": "side-dishes",
}
EQUIPMENT_TAGS = {
    "oven": "oven", "stove-top": "stovetop", "stovetop": "stovetop",
    "microwave": "microwave", "slow-cooker": "slow cooker", "crock-pot": "slow cooker",
    "grill": "grill", "blender": "blender", "no-cook": None,
}
EQUIPMENT_WORDS = {
    "oven": r"\b(?:oven|bake|broil|roast)\b",
    "stovetop": r"\b(?:stove|stovetop|skillet|frying pan|saucepan|sauté|saute)\b",
    "microwave": r"\bmicrowave\b",
    "slow cooker": r"\b(?:slow cooker|crock.?pot)\b",
    "grill": r"\bgrill(?:ed)?\b",
    "blender": r"\bblender\b",
}
UNIT_PATTERN = re.compile(
    r"\b(cups?|c|tablespoons?|tbsp|teaspoons?|tsp|ounces?|oz|pounds?|lbs?|"
    r"grams?|g|kilograms?|kg|milliliters?|ml|liters?|l|quarts?|qt|pints?|pt|"
    r"gallons?|gal|cans?|packages?|packets?|cloves?|slices?|pieces?|stalks?|"
    r"inches?|inch|large|medium|small)\b", re.IGNORECASE,
)
NUMBER_PATTERN = re.compile(r"\d+(?:\.\d+)?(?:\s+\d+\s*/\s*\d+|\s*/\s*\d+)?|[¼½¾⅓⅔⅛⅜⅝⅞]")
UNICODE_FRACTIONS = {"¼": "1/4", "½": "1/2", "¾": "3/4", "⅓": "1/3", "⅔": "2/3", "⅛": "1/8", "⅜": "3/8", "⅝": "5/8", "⅞": "7/8"}


def parse_list(value: Any) -> list[Any]:
    """Safely parse Python/JSON list text and R-style c(...) vectors."""
    return parse_list_with_status(value)[0]


def parse_list_with_status(value: Any) -> tuple[list[Any], bool, bool]:
    """Return parsed values, parse validity, and whether a source value was present."""
    if isinstance(value, list):
        return value, True, True
    if value is None:
        return [], True, False
    text = str(value).strip()
    if not text or text.casefold() in {"none", "nan", "null"}:
        return [], True, False
    if text.startswith("c(") and text.endswith(")"):
        inner = text[2:-1].strip()
        if not inner:
            return [], True, True
        try:
            parsed = ast.literal_eval("[" + inner + "]")
            return (parsed, True, True) if isinstance(parsed, list) else ([], False, True)
        except (ValueError, SyntaxError):
            # CSV-compatible quoted R vectors such as c("salt", "pepper").
            try:
                return next(csv.reader([inner], skipinitialspace=True)), True, True
            except csv.Error:
                return [], False, True
    try:
        parsed = ast.literal_eval(text)
    except (ValueError, SyntaxError):
        try:
            parsed = json.loads(text)
        except (ValueError, json.JSONDecodeError):
            return [], False, True
    return (parsed, True, True) if isinstance(parsed, list) else ([], False, True)


def parse_duration(value: Any) -> int | None:
    """Parse integer minute values or ISO 8601 durations without inventing time."""
    if value is None or str(value).strip() in {"", "None", "nan", "null"}:
        return None
    text = str(value).strip()
    if text.startswith("P"):
        match = re.fullmatch(r"P(?:(-?\d+(?:\.\d+)?)D)?(?:T(?:(-?\d+(?:\.\d+)?)H)?(?:(-?\d+(?:\.\d+)?)M)?(?:(-?\d+(?:\.\d+)?)S)?)?", text)
        if not match:
            return None
        days, hours, minutes, seconds = (float(part or 0) for part in match.groups())
        total = days * 1440 + hours * 60 + minutes + seconds / 60
        return round(total) if total >= 0 else None
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if not number.is_finite() or number < 0:
        return None
    return int(number) if number == number.to_integral_value() else round(number)


def _parse_number(token: str) -> float | None:
    text = token.strip()
    for char, value in UNICODE_FRACTIONS.items():
        if char in text:
            text = text.replace(char, value)
    try:
        parts = text.split()
        if len(parts) == 2 and "/" in parts[1]:
            numerator, denominator = parts[1].split("/", 1)
            return float(Decimal(parts[0]) + Decimal(numerator) / Decimal(denominator))
        text = text.replace(" ", "")
        if "/" in text:
            left, right = text.split("/", 1)
            return float(Decimal(left) / Decimal(right))
        return float(Decimal(text))
    except (InvalidOperation, ZeroDivisionError):
        return None


def parse_quantity(raw: Any) -> dict[str, Any]:
    """Parse quantity text conservatively; preserve source wording and units."""
    text = str(raw).strip() if raw is not None else ""
    if not text:
        return {"quantity_raw": None, "quantity_value": None, "quantity_min": None,
                "quantity_max": None, "base_qty": None, "unit": None,
                "quantity_status": "unknown", "quantity_source": "unknown"}
    lowered = text.casefold()
    unit_match = UNIT_PATTERN.search(lowered)
    unit = unit_match.group(1).casefold() if unit_match else None
    normalized = text
    for char, value in UNICODE_FRACTIONS.items():
        normalized = normalized.replace(char, f" {value}")
    normalized = normalized.replace("⁄", "/")
    approximate = bool(re.search(r"\b(?:about|approximately|approx\.?|roughly|around|almost)\b|~", lowered))
    numbers = NUMBER_PATTERN.findall(normalized)
    values = [_parse_number(item) for item in numbers]
    values = [value for value in values if value is not None]
    if not values:
        status = "textual" if re.search(r"\b(?:to taste|as needed|for garnish|optional)\b", lowered) else "unparseable"
        return {"quantity_raw": text, "quantity_value": None, "quantity_min": None,
                "quantity_max": None, "base_qty": None, "unit": unit,
                "quantity_status": status, "quantity_source": "dataset"}
    if len(values) >= 2 and re.search(r"\bto\b|\s[-–—]\s|\d\s*[-–—]\s*\d", normalized):
        low, high = values[0], values[1]
        return {"quantity_raw": text, "quantity_value": None, "quantity_min": min(low, high),
                "quantity_max": max(low, high), "base_qty": None, "unit": unit,
                "quantity_status": "range", "quantity_source": "dataset"}
    value = values[0]
    return {"quantity_raw": text, "quantity_value": value, "quantity_min": None,
            "quantity_max": None, "base_qty": value, "unit": unit,
            "quantity_status": "approximate" if approximate else "exact",
            "quantity_source": "dataset"}


def normalize_ingredient(value: Any) -> str:
    text = " ".join(str(value or "").casefold().split())
    return re.sub(r"[^\w\s'-]", "", text, flags=re.UNICODE)


def _ingredient_id(name: str) -> str:
    normalized = normalize_ingredient(name)
    ascii_name = unicodedata.normalize("NFKD", normalized).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "_", ascii_name).strip("_") or "ingredient"
    suffix = hashlib.sha1(normalized.encode("utf-8")).hexdigest()[:8]
    return f"ing_{slug[:48]}_{suffix}"


def _row_get(row: dict[str, Any], *names: str) -> Any:
    for name in names:
        key = name.casefold()
        if key in row:
            return row[key]
    return None


def _category(tags: list[Any], raw_category: Any) -> str | None:
    tag_set = {re.sub(r"[^a-z0-9]+", "-", str(tag).casefold()).strip("-") for tag in tags}
    category_key = re.sub(r"[^a-z0-9]+", "-", str(raw_category or "").casefold()).strip("-")
    if category_key in EXCLUDED_TAGS or tag_set & EXCLUDED_TAGS:
        return None
    if category_key in CATEGORY_ALIASES:
        return CATEGORY_ALIASES[category_key]
    for tag in tag_set:
        if tag in CATEGORY_ALIASES:
            return CATEGORY_ALIASES[tag]
    return None


def _equipment(tags: list[Any], steps: list[Any], explicit: Any) -> tuple[list[str], str]:
    tagged: set[str] = set()
    for source in (parse_list(explicit) if explicit is not None else [], tags):
        for value in source:
            value = str(value).casefold().strip().replace("_", "-")
            if value in EQUIPMENT_TAGS:
                mapped = EQUIPMENT_TAGS[value]
                if mapped:
                    tagged.add(mapped)
                elif value == "no-cook":
                    return [], "tagged_no_cook"
    if tagged:
        return sorted(tagged), "tagged"
    text = " ".join(str(step) for step in steps).casefold()
    inferred = [tool for tool, pattern in EQUIPMENT_WORDS.items() if re.search(pattern, text)]
    return (sorted(set(inferred)), "instruction_inferred") if inferred else ([], "unknown")


def _numeric_optional(value: Any) -> float | None:
    try:
        number = float(str(value).strip())
        return number if math.isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def transform_row(
    row: dict[str, Any], counters: Counter[str], min_minutes: int = 5,
    max_minutes: int = 120, min_ingredients: int = 3, max_ingredients: int = 15,
    metrics: Counter[str] | None = None,
) -> dict[str, Any] | None:
    row = {str(key).casefold(): value for key, value in row.items() if key is not None}
    metrics = counters if metrics is None else metrics
    title = " ".join(str(_row_get(row, "Name", "name", "title") or "").split())
    source_id = str(_row_get(row, "RecipeId", "id", "recipe_id") or "").strip()
    if not title or not source_id:
        counters["missing_title_or_id"] += 1
        return None

    total = parse_duration(_row_get(row, "TotalTime", "total_minutes", "minutes"))
    prep = parse_duration(_row_get(row, "PrepTime", "prep_minutes"))
    cook = parse_duration(_row_get(row, "CookTime", "cook_minutes"))
    if total is None and prep is not None and cook is not None:
        total = prep + cook
    if total is None or total < min_minutes or total > max_minutes:
        counters["invalid_or_out_of_range_duration"] += 1
        return None

    names = parse_list(_row_get(row, "RecipeIngredientParts", "ingredients", "ingredient_parts"))
    names = [" ".join(str(value).split()) for value in names if str(value).strip()]
    if not min_ingredients <= len(names) <= max_ingredients:
        counters["invalid_ingredient_count"] += 1
        return None

    steps = parse_list(_row_get(row, "RecipeInstructions", "steps", "instructions"))
    steps = [" ".join(str(step).split()) for step in steps if str(step).strip()]
    if not steps:
        counters["missing_instructions"] += 1
        return None

    quantity_source_value = _row_get(row, "RecipeIngredientQuantities", "quantities", "ingredient_quantities")
    quantities, quantity_parse_ok, quantity_field_present = parse_list_with_status(quantity_source_value)
    alignment_ok = quantity_field_present and quantity_parse_ok and len(quantities) == len(names)
    if not quantity_field_present:
        alignment_status = "missing"
    elif not quantity_parse_ok:
        alignment_status = "malformed"
    elif alignment_ok:
        alignment_status = "aligned"
    else:
        alignment_status = "mismatch"
    if quantity_field_present and not quantity_parse_ok:
        metrics["malformed_quantity_list"] += 1
    elif quantity_field_present and not alignment_ok:
        metrics["quantity_alignment_mismatch"] += 1
    source_quantities = (
        [None if value is None else str(value) for value in quantities]
        if quantity_parse_ok else [str(quantity_source_value)]
    )
    ingredients = []
    for position, name in enumerate(names):
        quantity_text = quantities[position] if alignment_ok else None
        quantity = parse_quantity(quantity_text)
        canonical = normalize_ingredient(name)
        ingredients.append({
            "id": _ingredient_id(canonical), "name": canonical, "raw_name": name,
            "canonical_name": canonical, "aliases": [name],
            "position": position, **quantity,
        })
        metrics[f"quantity_status:{quantity['quantity_status']}"] += 1
    if not quantity_field_present:
        metrics["recipes_without_quantities"] += 1
    if alignment_ok:
        metrics["recipes_with_aligned_quantities"] += 1
    servings = _numeric_optional(_row_get(row, "RecipeServings", "servings"))
    if servings is None:
        metrics["recipes_without_servings"] += 1
    tags = [str(tag).casefold().strip() for tag in parse_list(_row_get(row, "Keywords", "tags", "Tags"))]
    category = _category(tags, _row_get(row, "RecipeCategory", "category"))
    if category is None:
        counters["non_target_category"] += 1
        return None
    equipment, equipment_status = _equipment(tags, steps, _row_get(row, "Equipment", "RequiredEquipment"))
    rating = _numeric_optional(_row_get(row, "AggregatedRating", "rating"))
    try:
        reviews = int(float(_row_get(row, "ReviewCount", "review_count")))
        if reviews < 0:
            reviews = None
    except (TypeError, ValueError):
        reviews = None
    source_name = "Food.com Recipes and Reviews"
    dietary = [tag.replace("-", "_") for tag in tags if tag in {
        "vegan", "vegetarian", "gluten-free", "dairy-free", "pescatarian", "kosher", "halal",
    }]
    return {
        "id": f"foodcom_{source_id}", "source_id": source_id, "source": source_name,
        "source_type": "foodcom_recipe_dataset", "source_version": None,
        "title": title, "category": category, "total_minutes": total,
        "prep_minutes": prep, "cook_minutes": cook, "base_servings": servings,
        "recipe_yield": _row_get(row, "RecipeYield", "yield"),
        "required_equipment": equipment, "equipment_status": equipment_status,
        "dietary_tags": sorted(set(dietary)), "allergens": [],
        "allergens_verified": False, "rating": rating, "review_count": reviews,
        "image_url": _row_get(row, "Images", "image_url"),
        "tags": sorted(set(tags)), "steps": steps, "ingredients": ingredients,
        "quantity_alignment_status": alignment_status,
        "source_quantity_values": source_quantities,
    }


def _raw_rows(path: Path, batch_size: int) -> tuple[Iterator[dict[str, Any]], int | None]:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as header_handle:
            columns = next(csv.reader(header_handle), [])
        _validate_source_columns(columns)
        def csv_rows() -> Iterator[dict[str, Any]]:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                yield from csv.DictReader(handle)
        return csv_rows(), None
    if suffix in {".parquet", ".parq"}:
        try:
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise RuntimeError(
                "Reading Parquet requires pyarrow. Install bread-api/requirements-preprocess.txt."
            ) from exc
        parquet = pq.ParquetFile(path)
        count = parquet.metadata.num_rows
        _validate_source_columns(parquet.schema_arrow.names)
        required = {
            "recipeid", "id", "recipe_id", "name", "title", "preptime", "prep_minutes",
            "cooktime", "cook_minutes", "totaltime", "total_minutes", "minutes",
            "recipeingredientparts", "ingredients", "ingredient_parts",
            "recipeingredientquantities", "quantities", "ingredient_quantities",
            "recipeinstructions", "steps", "instructions", "recipeservings", "servings",
            "recipeyield", "yield", "recipecategory", "category", "keywords", "tags",
            "aggregatedrating", "rating", "reviewcount", "review_count", "images", "image_url",
            "equipment", "requiredequipment",
        }
        columns = [name for name in parquet.schema_arrow.names if name.casefold() in required]
        def parquet_rows() -> Iterator[dict[str, Any]]:
            try:
                for batch in parquet.iter_batches(batch_size=batch_size, columns=columns):
                    yield from batch.to_pylist()
            finally:
                parquet.close()
        return parquet_rows(), count
    raise ValueError("Input must be a CSV or Parquet file")


def _validate_source_columns(columns: Iterable[str]) -> None:
    names = {str(column).casefold() for column in columns}
    has_parts = bool(names & {"recipeingredientparts"})
    has_quantities = bool(names & {"recipeingredientquantities"})
    has_instructions = bool(names & {"recipeinstructions"})
    if not (has_parts and has_quantities and has_instructions):
        raise ValueError(
            "Input is not the expected Food.com Recipes and Reviews recipe schema. "
            "Required fields include RecipeIngredientParts, RecipeIngredientQuantities, "
            "and RecipeInstructions. The older Food.com interactions RAW_recipes schema "
            "lacks structured quantity data and is intentionally rejected."
        )


def preprocess(
    input_path: Path,
    output_path: Path,
    limit: int = 10_000,
    seed: int = 42,
    batch_size: int = 256,
    min_minutes: int = 5,
    max_minutes: int = 120,
    min_ingredients: int = 3,
    max_ingredients: int = 15,
) -> dict[str, Any]:
    """Stream source rows and retain a deterministic bounded sample by category."""
    if limit < 1 or batch_size < 1 or min_minutes < 1 or max_minutes < min_minutes:
        raise ValueError("Invalid sampling or duration configuration")
    input_path = input_path.expanduser().resolve()
    output_path = output_path.expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(input_path)
    free_bytes = shutil.disk_usage(output_path.parent if output_path.parent.exists() else input_path.parent).free
    if free_bytes < 100 * 1024 * 1024:
        raise OSError("At least 100 MB of free space is required for a safe SQLite build")

    rng = random.Random(seed)
    cap = math.ceil(limit / len(PRACTICAL_CATEGORIES))
    buckets: dict[str, list[dict[str, Any]]] = {category: [] for category in PRACTICAL_CATEGORIES}
    eligible_by_category = Counter()
    rejects = Counter()
    quality_metrics = Counter()
    source_ids: set[str] = set()
    duplicate_hashes: set[str] = set()
    scanned = 0
    rows, source_row_count = _raw_rows(input_path, batch_size)
    started = time.perf_counter()
    for row in rows:
        scanned += 1
        if scanned % 50_000 == 0:
            print(f"Scanned {scanned:,} source rows; retained candidate buckets={sum(map(len, buckets.values())):,}", flush=True)
        row_id = str(_row_get(row, "RecipeId", "id", "recipe_id") or "").strip()
        if row_id and row_id in source_ids:
            rejects["duplicate_source_id"] += 1
            continue
        if row_id:
            source_ids.add(row_id)
        recipe = transform_row(row, rejects, min_minutes, max_minutes, min_ingredients, max_ingredients, quality_metrics)
        if recipe is None:
            continue
        # Input quantities were handled only when aligned. Keep the original
        # array in the payload when malformed so the mismatch remains auditable.
        fingerprint_text = "|".join([
            normalize_ingredient(recipe["title"]),
            *(ingredient["name"] for ingredient in recipe["ingredients"]),
        ])
        fingerprint = hashlib.sha256(fingerprint_text.encode("utf-8")).hexdigest()
        if fingerprint in duplicate_hashes:
            rejects["duplicate_recipe_content"] += 1
            continue
        duplicate_hashes.add(fingerprint)
        category = recipe["category"]
        eligible_by_category[category] += 1
        bucket = buckets[category]
        seen = eligible_by_category[category]
        if len(bucket) < cap:
            bucket.append(recipe)
        else:
            replace_index = rng.randrange(seen)
            if replace_index < cap:
                bucket[replace_index] = recipe

    selected = [recipe for category in PRACTICAL_CATEGORIES for recipe in buckets[category]]
    rng.shuffle(selected)
    selected = selected[:limit]
    if not selected:
        raise ValueError("No valid practical recipes survived preprocessing")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(prefix="bread-catalog-", suffix=".db", dir=output_path.parent, delete=False)
    temp_db = Path(handle.name)
    handle.close()
    metadata = {
        "source": "Food.com Recipes and Reviews",
        "source_file": input_path.name,
        "source_bytes": str(input_path.stat().st_size),
        "source_rows": str(source_row_count if source_row_count is not None else scanned),
        "processed_rows": str(scanned),
        "sampling_seed": str(seed),
        "sample_limit": str(limit),
        "built_date": date.today().isoformat(),
        "license_status": "Publisher license not confirmed; see documentation",
    }
    try:
        replace_catalog(selected, temp_db, metadata)
        import sqlite3
        with closing(sqlite3.connect(temp_db)) as connection:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
            foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
            if integrity != "ok" or foreign_key_errors:
                raise RuntimeError(f"Database validation failed: {integrity}, {foreign_key_errors[:3]}")
        os.replace(temp_db, output_path)
    except Exception:
        temp_db.unlink(missing_ok=True)
        raise

    duration_distribution = Counter(
        f"{(recipe['total_minutes'] // 15) * 15}-{(recipe['total_minutes'] // 15) * 15 + 14}"
        for recipe in selected
    )
    ingredient_distribution = Counter(str(len(recipe["ingredients"])) for recipe in selected)
    quantity_total = sum(len(recipe["ingredients"]) for recipe in selected)
    quantity_present = sum(
        ingredient["quantity_raw"] is not None
        for recipe in selected for ingredient in recipe["ingredients"]
    )
    stats = {
        "source": metadata,
        "input_rows_scanned": scanned,
        "recipes_selected": len(selected),
        "ingredient_vocabulary_size": len({i["id"] for r in selected for i in r["ingredients"]}),
        "rejections": dict(rejects),
        "source_metadata_observations": dict(quality_metrics),
        "eligible_by_category": dict(eligible_by_category),
        "selected_by_category": dict(Counter(recipe["category"] for recipe in selected)),
        "duration_distribution_15m_bins": dict(duration_distribution),
        "ingredient_count_distribution": dict(ingredient_distribution),
        "quantity_total_ingredients": quantity_total,
        "quantity_present_ingredients": quantity_present,
        "quantity_completeness": round(quantity_present / quantity_total, 4) if quantity_total else 0,
        "servings_known_recipes": sum(recipe["base_servings"] is not None for recipe in selected),
        "equipment_status": dict(Counter(recipe["equipment_status"] for recipe in selected)),
        "runtime_seconds": round(time.perf_counter() - started, 3),
        "database_bytes": output_path.stat().st_size,
        "integrity_check": integrity,
        "foreign_key_violations": len(foreign_key_errors),
    }
    stats_path = output_path.with_name("preprocessing_stats.json")
    stats_path.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("data/processed/recipes.db"))
    parser.add_argument("--limit", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--batch-size", type=int, default=256)
    parser.add_argument("--min-minutes", type=int, default=5)
    parser.add_argument("--max-minutes", type=int, default=120)
    parser.add_argument("--min-ingredients", type=int, default=3)
    parser.add_argument("--max-ingredients", type=int, default=15)
    args = parser.parse_args()
    result = preprocess(
        args.input, args.output, args.limit, args.seed, args.batch_size,
        args.min_minutes, args.max_minutes, args.min_ingredients, args.max_ingredients,
    )
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
