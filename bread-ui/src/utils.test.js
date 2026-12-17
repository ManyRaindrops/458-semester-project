import test from "node:test";
import assert from "node:assert/strict";
import {
  formatIngredientQuantity,
  formatPantryMatch,
  formatTime,
  isFoodSafetyStep,
  prettyLabel,
} from "./utils.js";

test("prettyLabel preserves labels and handles nullable or unexpected input", () => {
  assert.equal(prettyLabel("tree_nuts"), "Tree nuts");
  assert.equal(prettyLabel(null), "Not specified");
  assert.equal(prettyLabel(undefined), "Not specified");
  assert.equal(prettyLabel(""), "Not specified");
  assert.equal(prettyLabel("   "), "Not specified");
  assert.equal(prettyLabel(17), "Not specified");
  assert.equal(prettyLabel({ label: "milk" }), "Not specified");
});

test("real Food.com unmatched pantry response renders without normalizing null", () => {
  const apiField = { raw: "kohlrabi", normalized_id: null, confidence: 0 };
  assert.equal(formatPantryMatch(apiField), "kohlrabi → No match");
  assert.equal(formatPantryMatch({ raw: "scallions", normalized_id: "green_onion", confidence: 0.91 }), "scallions → Green onion · 91%");
  assert.equal(formatPantryMatch({ raw: "chicken", normalized_id: "ing_chicken_cef7e592", confidence: 0.99 }), "chicken → Chicken · 99%");
  assert.equal(formatPantryMatch({ raw: null, normalized_id: null, confidence: null }), "Pantry item not specified → No match");
});

test("Food.com unknown quantity remains distinct from a real zero", () => {
  const unknownFoodComIngredient = {
    name: "kohlrabi",
    base_qty: null,
    quantity_raw: null,
    quantity_status: "unknown",
  };
  const zeroFoodComIngredient = {
    name: "salt",
    base_qty: 0,
    quantity_raw: "0",
    quantity_status: "exact",
  };
  assert.equal(formatIngredientQuantity(unknownFoodComIngredient, 2, null), "kohlrabi (amount not listed)");
  assert.equal(formatIngredientQuantity(zeroFoodComIngredient, 2, null), "0 salt");
  assert.equal(formatIngredientQuantity(null, 2, null), "Quantity not specified");
});

test("time and safety helpers tolerate nullable API values", () => {
  assert.equal(formatTime(null), "");
  assert.equal(formatTime({}), "");
  assert.equal(formatTime("18:05"), "6:05 PM");
  assert.equal(isFoodSafetyStep(null), false);
  assert.equal(isFoodSafetyStep(23), false);
});
