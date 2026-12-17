"""Load Bread's local recipe catalog and rank recipes against user constraints.

The bundled catalog is a small, hand-authored prototype seed. It is not the
Kaggle/RecipeNLG dataset and is not evidence of production recommendation
quality. Dataset candidates must be reviewed and enriched before activation.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from functools import lru_cache
from typing import Any
from database import (
    catalog_recipe_count,
    find_recipe,
    load_ingredient_vocabulary,
    load_recipes,
    recipe_ids_for_ingredients,
)


EXCLUSION_ALIASES = {
    "dairy": {"dairy", "milk", "milk products"},
    "gluten": {"gluten", "wheat"},
    "eggs": {"egg", "eggs"},
    "egg": {"egg", "eggs"},
    "soy": {"soy", "soybeans"},
    "peanuts": {"peanut", "peanuts"},
    "tree nuts": {"tree nuts", "almonds", "cashews", "walnuts"},
    "fish": {"fish"},
    "shellfish": {"shellfish", "shrimp", "crab", "lobster"},
}
EQUIPMENT_ALIASES = {
    "rice cooker": {"rice cooker", "rice-cooker"},
    "skillet": {"skillet", "pan", "frying pan"},
    "oven": {"oven"},
    "stovetop": {"stove top", "stove-top", "stovetop"},
    "slow cooker": {"slow cooker", "crock pot", "crock-pot"},
}
CURATED_INGREDIENT_ALIASES = {
    "chicken breast": {"chx breast"},
    "scallion": {"green onion", "green onions", "scallions"},
    "scallions": {"scallion", "green onion"},
    "green onion": {"scallion", "scallions"},
    "garlic": {"garlick"},
}


@lru_cache(maxsize=1)
def load_catalog() -> list[dict[str, Any]]:
    """Read and minimally validate the local SQLite recipe catalog."""
    recipes = load_recipes()
    seen: set[str] = set()
    for recipe in recipes:
        recipe_id = recipe.get("id")
        if not recipe_id or recipe_id in seen:
            raise ValueError("Every recipe must have a unique, non-empty id")
        seen.add(recipe_id)
        if not isinstance(recipe.get("ingredients"), list) or not recipe["ingredients"]:
            raise ValueError(f"Recipe {recipe_id} must have ingredients")
        if not isinstance(recipe.get("total_minutes"), int):
            raise ValueError(f"Recipe {recipe_id} must have an integer total_minutes")
    return recipes


@lru_cache(maxsize=1)
def _catalog_by_id() -> dict[str, dict[str, Any]]:
    return {recipe["id"]: recipe for recipe in load_catalog()}


def initialize_recommender() -> int:
    """Ensure local DB exists and warm the ingredient matcher once at startup."""
    count = catalog_recipe_count()
    _matcher_index()
    return count


def _normalize(text: str) -> str:
    text = text.casefold().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _canonical_exclusions(values: list[str]) -> set[str]:
    result: set[str] = set()
    for value in values:
        normalized = _normalize(value)
        result.update(EXCLUSION_ALIASES.get(normalized, {normalized}))
    return result


def _canonical_equipment(values: list[str]) -> set[str]:
    result: set[str] = set()
    for value in values:
        normalized = _normalize(value)
        result.add(normalized)
        for canonical, aliases in EQUIPMENT_ALIASES.items():
            if normalized in {_normalize(alias) for alias in aliases}:
                result.add(canonical)
        if normalized in {"skillet", "pan", "frying pan"}:
            result.add("stovetop")
    return result


def _available_minutes(windows: list[dict[str, Any]]) -> int | None:
    durations: list[int] = []
    for window in windows:
        try:
            start_hour, start_minute = (int(part) for part in window["start"].split(":"))
            end_hour, end_minute = (int(part) for part in window["end"].split(":"))
            duration = end_hour * 60 + end_minute - start_hour * 60 - start_minute
        except (KeyError, TypeError, ValueError):
            continue
        if duration > 0:
            durations.append(duration)
    return max(durations) if durations else None


def _char_ngrams(value: str) -> Counter[str]:
    value = f"  {_normalize(value)}  "
    return Counter(
        value[index:index + size]
        for size in (2, 3, 4)
        for index in range(max(0, len(value) - size + 1))
    )


def _make_tfidf(vector: Counter[str], doc_frequency: Counter[str], document_count: int) -> dict[str, float]:
    weighted = {
        gram: (1 + math.log(count)) * (math.log((1 + document_count) / (1 + doc_frequency[gram])) + 1)
        for gram, count in vector.items()
    }
    norm = math.sqrt(sum(value * value for value in weighted.values()))
    return {gram: value / norm for gram, value in weighted.items()} if norm else {}


@lru_cache(maxsize=1)
def _matcher_index() -> tuple[Any, ...]:
    """Build the sparse ingredient TF-IDF vocabulary once per backend process."""
    aliases: dict[str, tuple[str, str]] = {}
    for ingredient in load_ingredient_vocabulary():
        name = ingredient["name"]
        extra_aliases = CURATED_INGREDIENT_ALIASES.get(_normalize(name), set())
        for alias in [name, *ingredient.get("aliases", []), *extra_aliases]:
            normalized = _normalize(alias)
            if normalized:
                aliases.setdefault(normalized, (ingredient["id"], ingredient["name"]))
    documents = {alias: _char_ngrams(alias) for alias in aliases}
    doc_frequency = Counter(gram for vector in documents.values() for gram in vector.keys())
    count = max(1, len(documents))
    vectors = {alias: _make_tfidf(vector, doc_frequency, count) for alias, vector in documents.items()}
    vectorizer = matrix = None
    try:
        from sklearn.feature_extraction.text import TfidfVectorizer
        vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 4), lowercase=True, norm="l2")
        matrix = vectorizer.fit_transform(aliases)
    except ImportError:
        # Standard-library sparse-vector fallback keeps fixture mode usable offline.
        pass
    return aliases, vectors, doc_frequency, count, vectorizer, matrix


def _match_pantry(pantry_text: str) -> tuple[set[str], list[dict[str, Any]]]:
    raw_items = [item.strip() for item in re.split(r"[,;\n]+", pantry_text) if item.strip()]
    aliases, vectors, doc_frequency, document_count, vectorizer, matrix = _matcher_index()
    matched: set[str] = set()
    results: list[dict[str, Any]] = []
    for raw in raw_items:
        normalized_raw = _normalize(raw)
        found: tuple[str, str] | None = None
        confidence = 0.0
        words = normalized_raw.split()
        phrases = {
            " ".join(words[start:end])
            for start in range(len(words))
            for end in range(start + 1, len(words) + 1)
        }
        for phrase in sorted(phrases, key=lambda value: (value.count(" "), len(value)), reverse=True):
            if phrase in aliases:
                found = aliases[phrase]
                confidence = 0.99
                break
        if found is None and normalized_raw:
            if vectorizer is not None and matrix is not None:
                query_matrix = vectorizer.transform([normalized_raw])
                scores = (matrix @ query_matrix.T).toarray().ravel()
                scores_by_id: dict[str, tuple[float, str]] = {}
                for alias, score in zip(aliases, scores):
                    ingredient_id = aliases[alias][0]
                    if ingredient_id not in scores_by_id or score > scores_by_id[ingredient_id][0]:
                        scores_by_id[ingredient_id] = (float(score), alias)
                best_id = max(scores_by_id, key=lambda key: scores_by_id[key][0], default=None)
                best_score, best_alias = scores_by_id.get(best_id, (0.0, None))
                second_score = max(
                    (value[0] for key, value in scores_by_id.items() if key != best_id), default=0.0
                )
            else:
                query = _make_tfidf(_char_ngrams(normalized_raw), doc_frequency, document_count)
                scores_by_id: dict[str, tuple[float, str]] = {}
                for alias, candidate in vectors.items():
                    score = sum(weight * candidate.get(gram, 0.0) for gram, weight in query.items())
                    ingredient_id = aliases[alias][0]
                    if ingredient_id not in scores_by_id or score > scores_by_id[ingredient_id][0]:
                        scores_by_id[ingredient_id] = (score, alias)
                best_id = max(scores_by_id, key=lambda key: scores_by_id[key][0], default=None)
                best_score, best_alias = scores_by_id.get(best_id, (0.0, None))
                second_score = max(
                    (value[0] for key, value in scores_by_id.items() if key != best_id), default=0.0
                )
            # Conservative threshold reduces dangerous normalization of unrelated
            # foods. Similarity is a confidence heuristic, not a probability.
            ambiguous = best_alias is not None and best_score - second_score < 0.015
            less_specific = (
                best_alias is not None
                and len(normalized_raw.split()) < len(best_alias.split())
            )
            if best_alias is not None and best_score >= 0.43 and not ambiguous and not less_specific:
                found = aliases[best_alias]
                confidence = round(best_score, 3)
        if found:
            ingredient_id, _name = found
            matched.add(ingredient_id)
            results.append({"raw": raw, "normalized_id": ingredient_id, "confidence": confidence})
        else:
            results.append({"raw": raw, "normalized_id": None, "confidence": 0.0})
    return matched, results


def _exclusion_conflict(recipe: dict[str, Any], exclusions: set[str]) -> bool:
    if not exclusions:
        return False
    recipe_allergens = {_normalize(tag) for tag in recipe.get("allergens", [])}
    dietary_tags = {_normalize(tag) for tag in recipe.get("dietary_tags", [])}
    if not recipe.get("allergens_verified", False):
        # Unknown allergen metadata must never be treated as an allergen-free recipe.
        return True
    for exclusion in exclusions:
        exclusion = _normalize(exclusion)
        if exclusion in recipe_allergens:
            return True
        if exclusion == "dairy" and "dairy free" in dietary_tags:
            continue
        if exclusion == "gluten" and "gluten free" in dietary_tags:
            continue
    return False


def rank_recipes(
    pantry_text: str,
    exclusions: list[str],
    equipment: list[str],
    free_windows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return matching pantry terms and up to three constraint-compatible recipes."""
    matched_ingredient_ids, matched_pantry = _match_pantry(pantry_text)
    excluded = _canonical_exclusions(exclusions)
    available_equipment = _canonical_equipment(equipment)
    available_minutes = _available_minutes(free_windows)
    candidate_ids = recipe_ids_for_ingredients(matched_ingredient_ids, max_minutes=available_minutes)
    catalog_by_id = _catalog_by_id()
    recipes = [catalog_by_id[recipe_id] for recipe_id in candidate_ids if recipe_id in catalog_by_id]

    candidates: list[dict[str, Any]] = []
    for recipe in recipes:
        if _exclusion_conflict(recipe, excluded):
            continue
        if recipe.get("equipment_status") == "unknown":
            continue
        required_tools = _canonical_equipment(recipe.get("required_equipment", []))
        if not required_tools.issubset(available_equipment):
            continue
        duration = recipe["total_minutes"]
        if available_minutes is not None and duration > available_minutes:
            continue

        recipe_ingredients = recipe["ingredients"]
        matched = [item for item in recipe_ingredients if item["id"] in matched_ingredient_ids]
        missing = [item for item in recipe_ingredients if item["id"] not in matched_ingredient_ids]
        pantry_coverage = len(matched) / len(recipe_ingredients)
        time_efficiency = (
            max(0.0, 1.0 - duration / available_minutes)
            if available_minutes else 0.0
        )
        candidates.append({
            "recipe": recipe,
            "matched": matched,
            "missing": missing,
            "pantry_coverage": pantry_coverage,
            "time_efficiency": time_efficiency,
            "quality_score": _quality_score(recipe.get("rating")),
        })

    # Greedily prefer a new recipe category among otherwise comparable matches.
    # Variety is a tie-breaking diversity signal, not a claim about user history.
    candidates.sort(key=lambda item: (item["pantry_coverage"], -item["recipe"]["total_minutes"]), reverse=True)
    selected: list[dict[str, Any]] = []
    selected_categories: set[str] = set()
    remaining = candidates[:]
    while remaining and len(selected) < 3:
        def score(item: dict[str, Any]) -> tuple[float, float, int]:
            category = item["recipe"].get("category", "other")
            variety = 1.0 if category not in selected_categories else 0.0
            value = _weighted_score(item["pantry_coverage"], item["time_efficiency"], item["quality_score"], variety)
            return (value, item["pantry_coverage"], -item["recipe"]["total_minutes"])

        best = max(remaining, key=score)
        remaining.remove(best)
        best["variety"] = 1.0 if best["recipe"].get("category", "other") not in selected_categories else 0.0
        selected_categories.add(best["recipe"].get("category", "other"))
        selected.append(best)

    top_recipes: list[dict[str, Any]] = []
    for item in selected:
        recipe = item["recipe"]
        total_score = _weighted_score(
            item["pantry_coverage"], item["time_efficiency"], item["quality_score"], item["variety"]
        )
        top_recipes.append({
            "id": recipe["id"],
            "title": recipe["title"],
            "total_minutes": recipe["total_minutes"],
            "base_servings": recipe.get("base_servings"),
            "total_score": round(total_score, 3),
            "explanation": f"Matches {len(item['matched'])} of {len(recipe['ingredients'])} listed ingredients.",
            "breakdown": {
                "pantry_coverage": round(item["pantry_coverage"], 3),
                "time_efficiency": round(item["time_efficiency"], 3),
                "variety": item["variety"],
                **({"quality": round(item["quality_score"], 3)} if item["quality_score"] is not None else {}),
            },
            "matched_ingredients": [ingredient["name"] for ingredient in item["matched"]],
            "missing_ingredients": [
                {
                    "id": ingredient["id"],
                    "name": ingredient["name"],
                    "base_qty": ingredient["base_qty"],
                    "unit": ingredient["unit"],
                    "quantity_raw": ingredient.get("quantity_raw"),
                    "quantity_value": ingredient.get("quantity_value"),
                    "quantity_min": ingredient.get("quantity_min"),
                    "quantity_max": ingredient.get("quantity_max"),
                    "quantity_status": ingredient.get("quantity_status"),
                    "quantity_source": ingredient.get("quantity_source"),
                }
                for ingredient in item["missing"]
            ],
        })

    return {
        "matched_pantry": matched_pantry,
        "top_recipes": top_recipes,
        "no_match_reason": None if top_recipes else "No recipes with a pantry match meet the selected exclusions, equipment, and time window.",
    }


def get_recipe(recipe_id: str) -> dict[str, Any] | None:
    """Look up a catalog recipe for schedule generation."""
    return find_recipe(recipe_id)


def _quality_score(rating: Any) -> float | None:
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, (value - 1.0) / 4.0))


def _weighted_score(pantry: float, time_efficiency: float, quality: float | None, variety: float) -> float:
    """Normalize weights over signals actually available for a recipe."""
    terms = [(0.60, pantry), (0.20, time_efficiency), (0.05, variety)]
    if quality is not None:
        terms.append((0.15, quality))
    return sum(weight * score for weight, score in terms) / sum(weight for weight, _ in terms)
