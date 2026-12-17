"""Core offline checks for the curated fixture catalog and scheduler."""

import sys
import unittest
import tempfile
import csv
import json
import sqlite3
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ranker
from database import find_recipe, initialize_database, load_recipes, recipes_for_ingredients
from scheduler import build_fallback_schedule, create_schedule, validate_schedule
from data.preprocess import parse_duration, parse_list, parse_quantity, preprocess, transform_row, _category, _validate_source_columns


def window(start="18:00", end="18:45", day="Thu"):
    return {"id": 1, "day": day, "start": start, "end": end}


class CoreTests(unittest.TestCase):
  def test_dataset_value_parsers_handle_safe_lists_durations_and_quantities(self):
    self.assertEqual(parse_list("['salt', 'pepper']"), ["salt", "pepper"])
    self.assertEqual(parse_list('c("salt", "pepper")'), ["salt", "pepper"])
    self.assertEqual(parse_duration("PT1H30M"), 90)
    self.assertIsNone(parse_duration("PT-1M"))
    self.assertEqual(parse_quantity("1 1/2 cups")['quantity_value'], 1.5)
    self.assertEqual(parse_quantity("1 1⁄2 cups")['quantity_value'], 1.5)
    self.assertEqual(parse_quantity("3⁄4 cup")['quantity_value'], 0.75)
    self.assertEqual(parse_quantity("2-3 tbsp")['quantity_status'], "range")
    self.assertEqual(parse_quantity("to taste")['quantity_status'], "textual")

  def test_preprocessor_rejects_legacy_foodcom_schema_without_quantities(self):
    with self.assertRaisesRegex(ValueError, "older Food.com interactions"):
      _validate_source_columns(["name", "id", "minutes", "ingredients", "steps"])

  def test_foodcom_categories_map_to_practical_categories_and_skip_desserts(self):
    self.assertEqual(_category(["Poultry", "Meat"], "Chicken Breast"), "main-dish")
    self.assertEqual(_category(["Vegan"], "Vegetable"), "vegetables")
    self.assertEqual(_category(["Dessert"], "Frozen Desserts"), None)

  def test_quantity_alignment_mismatch_does_not_shift_quantities(self):
    from collections import Counter
    metrics = Counter()
    recipe = transform_row({
      "RecipeId": "22", "Name": "Rice and egg", "TotalTime": "PT15M",
      "RecipeIngredientParts": ["rice", "egg", "salt"],
      "RecipeIngredientQuantities": ["2 cups", "1"],
      "RecipeInstructions": ["cook rice", "add egg"], "RecipeServings": "2",
      "RecipeCategory": "Main Dish", "Keywords": ["main-dish", "stove-top"],
    }, Counter(), metrics=metrics)
    self.assertEqual(recipe["quantity_alignment_status"], "mismatch")
    self.assertEqual(recipe["source_quantity_values"], ["2 cups", "1"])
    self.assertTrue(all(item["quantity_status"] == "unknown" for item in recipe["ingredients"]))
    self.assertEqual(metrics["quantity_alignment_mismatch"], 1)

  def test_streamed_foodcom_csv_build_preserves_source_quantities_and_servings(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      source = root / "recipes.csv"
      with source.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["RecipeId", "Name", "PrepTime", "CookTime", "TotalTime", "RecipeIngredientParts", "RecipeIngredientQuantities", "RecipeInstructions", "RecipeServings", "RecipeCategory", "Keywords", "AggregatedRating", "ReviewCount"])
        writer.writerow([11, "Simple rice", "PT5M", "PT10M", "PT15M", json.dumps(["rice", "egg", "salt"]), json.dumps(["2", "1 1/2 cups", "to taste"]), json.dumps(["cook rice", "stir in egg"]), 2, "Main Dish", json.dumps(["main-dish", "stove-top"]), 4.5, 23])
      target = root / "processed" / "recipes.db"
      result = preprocess(source, target, limit=1, seed=7)
      recipe = find_recipe("foodcom_11", target)
      self.assertEqual(result["recipes_selected"], 1)
      self.assertEqual(recipe["base_servings"], 2.0)
      self.assertEqual(recipe["ingredients"][1]["quantity_value"], 1.5)
      self.assertEqual(recipe["ingredients"][1]["unit"], "cups")
      self.assertEqual(recipe["ingredients"][1]["raw_name"], "egg")
      self.assertFalse(recipe["allergens_verified"])
      self.assertEqual(result["integrity_check"], "ok")

  def test_sqlite_build_and_parameterized_lookup(self):
    with tempfile.TemporaryDirectory() as directory:
      database_path = Path(directory) / "catalog.db"
      initialize_database(database_path=database_path)
      self.assertEqual(len(load_recipes(database_path)), 3)
      short_candidates = recipes_for_ingredients({"white_rice"}, max_minutes=20, database_path=database_path)
      self.assertEqual([item["id"] for item in short_candidates], ["seed_egg_scallion_fried_rice"])
      self.assertEqual(find_recipe("seed_egg_scallion_fried_rice; DROP TABLE recipes", database_path), None)
      self.assertEqual(find_recipe("seed_egg_scallion_fried_rice", database_path)["title"], "Egg and Scallion Fried Rice")
      with sqlite3.connect(database_path) as connection:
        stored_quantity = connection.execute(
          "SELECT raw_name,quantity_value,quantity_source FROM recipe_ingredients WHERE ingredient_id='chicken_breast'"
        ).fetchone()
        self.assertEqual(stored_quantity, ("chicken breast", 250.0, "fixture"))
        self.assertEqual(connection.execute("PRAGMA integrity_check").fetchone()[0], "ok")

  def test_fixture_catalog_recommendations_obey_time_and_equipment(self):
    response = ranker.rank_recipes("rice, eggs, green onions", [], ["skillet"], [window(end="18:20")])
    self.assertTrue(response["top_recipes"])
    self.assertTrue(all(item["total_minutes"] <= 20 for item in response["top_recipes"]))
    self.assertIn("white_rice", {item["normalized_id"] for item in response["matched_pantry"]})


  def test_character_tfidf_corrects_small_spelling_error(self):
    response = ranker.rank_recipes("tomatos", [], ["skillet"], [window()])
    matched = response["matched_pantry"][0]
    self.assertEqual(matched["normalized_id"], "tomato")
    self.assertTrue(0.43 <= matched["confidence"] <= 1.0)


  def test_dietary_exclusion_filters_verified_conflict(self):
    response = ranker.rank_recipes("chickpeas, tomato", ["gluten"], ["skillet"], [window()])
    self.assertTrue(all(recipe["id"] != "seed_chicken_scallion_rice" for recipe in response["top_recipes"]))


  def test_fallback_schedule_fits_window_and_validates(self):
    recipe = ranker.get_recipe("seed_egg_scallion_fried_rice")
    result = build_fallback_schedule(recipe, 2, [window(end="18:20")])
    self.assertIs(result["validation"]["valid"], True)
    self.assertTrue(validate_schedule(result["schedule_blocks"], [window(end="18:20")]))


  def test_no_feasible_window_returns_explicit_empty_schedule(self):
    recipe = ranker.get_recipe("seed_chicken_scallion_rice")
    with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
      result = create_schedule(recipe, 2, [window(end="18:20")])
    self.assertEqual(result["source"], "fallback")
    self.assertEqual(result["schedule_blocks"], [])
    self.assertIs(result["validation"]["valid"], False)

  def test_invalid_gemini_output_uses_fallback(self):
    recipe = ranker.get_recipe("seed_egg_scallion_fried_rice")
    with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), patch(
      "scheduler._gemini_schedule", return_value=[{"day": "Thu", "start_time": "17:00", "end_time": "18:00", "duration_min": 60, "step_text": "outside"}]
    ):
      result = create_schedule(recipe, 2, [window(end="18:45")])
    self.assertEqual(result["source"], "fallback")
    self.assertTrue(result["validation"]["valid"])


  def test_validator_rejects_overlap_and_out_of_window_blocks(self):
    blocks = [
        {"day": "Thu", "start_time": "18:00", "end_time": "18:10", "duration_min": 10},
        {"day": "Thu", "start_time": "18:05", "end_time": "18:15", "duration_min": 10},
    ]
    self.assertFalse(validate_schedule(blocks, [window()]))
    blocks[1].update(start_time="18:45", end_time="18:55")
    self.assertFalse(validate_schedule(blocks, [window()]))

  def test_validator_rejects_missing_recipe_steps(self):
    recipe = ranker.get_recipe("seed_egg_scallion_fried_rice")
    blocks = [{"day": "Thu", "start_time": "18:00", "end_time": "18:05", "duration_min": 5,
               "step_text": recipe["steps"][0]}]
    self.assertFalse(validate_schedule(blocks, [window()], recipe))
