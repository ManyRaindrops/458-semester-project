"""Convert a locally downloaded RecipeNLG CSV into review-only candidates.

This script deliberately does not write directly to recipes.json. RecipeNLG
does not provide the verified time, equipment, allergen, and diet metadata
Bread needs, so candidates require human review before entering the live catalog.
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import re
from pathlib import Path
from typing import Any


def _list_field(value: str) -> list[str]:
    if not value:
        return []
    try:
        parsed: Any = json.loads(value)
    except (json.JSONDecodeError, TypeError):
        try:
            parsed = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return [value.strip()] if value.strip() else []
    if isinstance(parsed, list):
        return [str(item).strip() for item in parsed if str(item).strip()]
    return [str(parsed).strip()] if str(parsed).strip() else []


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")
    return slug[:70] or "untitled"


def import_candidates(source_csv: Path, output_json: Path, limit: int, source_filter: str | None) -> int:
    candidates: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    with source_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"title", "ingredients", "directions", "link", "source", "NER"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"CSV is missing expected RecipeNLG columns: {', '.join(sorted(missing))}")

        for row in reader:
            if source_filter and (row.get("source") or "").casefold() != source_filter.casefold():
                continue
            title = (row.get("title") or "").strip()
            ingredients = _list_field(row.get("ingredients", ""))
            directions = _list_field(row.get("directions", ""))
            entities = _list_field(row.get("NER", ""))
            link = (row.get("link") or "").strip()
            if not title or not ingredients or not directions:
                continue
            dedupe_key = (_slug(title), link.casefold())
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            candidates.append({
                "candidate_id": f"recipenlg_{_slug(title)}_{len(candidates) + 1}",
                "review_status": "needs_review",
                "title": title,
                "source_dataset": "RecipeNLG via Kaggle: wilmerarltstrmberg/recipe-dataset-over-2m",
                "source_record": (row.get("source") or "").strip() or None,
                "source_url": link or None,
                "raw_ingredients": ingredients,
                "extracted_ingredient_names": entities,
                "directions": directions,
                "base_servings": None,
                "total_minutes": None,
                "required_equipment": None,
                "dietary_tags": None,
                "allergens": None,
                "allergens_verified": False,
                "review_notes": "Normalize ingredient IDs and quantities; verify instructions, time, equipment, dietary tags, and allergens before adding to recipes.json.",
            })
            if len(candidates) >= limit:
                break

    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps({
        "catalog": "RecipeNLG review candidates",
        "license_note": "Use only under the dataset terms accepted by the downloader; do not redistribute this candidate file without permission.",
        "candidates": candidates,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(candidates)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path, help="Path to the locally downloaded RecipeNLG CSV")
    parser.add_argument("--output", type=Path, default=Path("recipe_candidates.json"))
    parser.add_argument("--limit", type=int, default=100, help="Maximum candidates to extract (default: 100)")
    parser.add_argument("--source", default=None, help="Optional exact source filter, e.g. Gathered")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    count = import_candidates(args.csv_path, args.output, args.limit, args.source)
    print(f"Wrote {count} review-only candidates to {args.output}")


if __name__ == "__main__":
    main()
