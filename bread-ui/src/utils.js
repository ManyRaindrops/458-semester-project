// Small shared helpers: time formatting, labels and saved-plan storage.

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** "18:05" -> "6:05 PM" */
export function formatTime(hhmm) {
  if (typeof hhmm !== "string" || !hhmm.includes(":")) return typeof hhmm === "string" ? hhmm : "";
  const [h, m] = hhmm.split(":").map(Number);
  if (!Number.isInteger(h) || !Number.isInteger(m) || h < 0 || h > 23 || m < 0 || m > 59) return hhmm;
  const suffix = h >= 12 ? "PM" : "AM";
  const hour12 = h % 12 === 0 ? 12 : h % 12;
  return `${hour12}:${String(m).padStart(2, "0")} ${suffix}`;
}

/** "tree_nuts" -> "Tree nuts" */
export function prettyLabel(id) {
  if (typeof id !== "string" || id.trim() === "") return "Not specified";
  // Food.com catalog IDs look like "ing_chicken_cef7e592": drop the prefix and hash.
  const readable = id.replace(/^ing_/, "").replace(/_[0-9a-f]{8}$/, "");
  const text = readable.replace(/_/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Format the backend's pantry-match item, including unmatched nullable IDs. */
export function formatPantryMatch(item) {
  const raw = item && typeof item.raw === "string" && item.raw.trim()
    ? item.raw
    : "Pantry item not specified";
  const normalized = item && typeof item.normalized_id === "string" && item.normalized_id.trim()
    ? prettyLabel(item.normalized_id)
    : null;
  if (!normalized) return `${raw} → No match`;
  const confidence = typeof item.confidence === "number" && Number.isFinite(item.confidence)
    ? ` · ${Math.round(item.confidence * 100)}%`
    : "";
  return `${raw} → ${normalized}${confidence}`;
}

/** Rounds quantities like 0.5 * 3 = 1.5 without float noise. */
export function formatQty(n) {
  if (typeof n !== "number" || !Number.isFinite(n)) return "Not specified";
  return Number.isInteger(n) ? String(n) : String(Math.round(n * 100) / 100);
}

/** Preserve source quantities and scale only when a source serving count exists. */
export function formatIngredientQuantity(item, servings, baseServings) {
  if (!item || typeof item !== "object") return "Quantity not specified";
  const value = item.base_qty ?? item.qty;
  const hasBaseServings = Number.isFinite(Number(baseServings)) && Number(baseServings) > 0;
  let amount = "";
  if (
    item.quantity_status === "range"
    && item.quantity_min != null && item.quantity_max != null
    && Number.isFinite(Number(item.quantity_min)) && Number.isFinite(Number(item.quantity_max))
  ) {
    if (hasBaseServings && Number.isFinite(Number(servings))) {
      const scale = Number(servings) / Number(baseServings);
      amount = `${formatQty(Number(item.quantity_min) * scale)}–${formatQty(Number(item.quantity_max) * scale)}`;
      if (item.unit) amount += ` ${item.unit}`;
    } else {
      amount = typeof item.quantity_raw === "string" && item.quantity_raw.trim()
        ? item.quantity_raw
        : "Quantity range not specified";
    }
  } else if (value != null && Number.isFinite(Number(value))) {
    const canScale = hasBaseServings && Number.isFinite(Number(servings));
    const quantity = canScale ? Number(value) * Number(servings) / Number(baseServings) : Number(value);
    const marker = item.quantity_status === "approximate" ? "~" : "";
    amount = `${marker}${formatQty(quantity)}${item.unit ? ` ${item.unit}` : ""}`;
  } else if (typeof item.quantity_raw === "string" && item.quantity_raw.trim()) {
    amount = item.quantity_raw;
  } else {
    amount = null;
  }
  const name = typeof item.name === "string" ? item.name.trim() : "";
  if (amount === null) return name ? `${name} (amount not listed)` : "Quantity not specified";
  return name ? `${amount} ${name}` : amount;
}

/** Steps that deserve a food-safety highlight in the plan timeline. */
export function isFoodSafetyStep(text = "") {
  return typeof text === "string" && /165|internal temp|food.?safety|cross.?contam|raw (chicken|meat|poultry)/i.test(text);
}

// ---- Saved plans (localStorage) ----------------------------------------
const SAVED_KEY = "bread_saved_plans";
const LEGACY_KEY = "bread_saved_plan"; // single plan saved by the first UI

export function loadSavedPlans() {
  try {
    const raw = localStorage.getItem(SAVED_KEY);
    if (raw) {
      const plans = JSON.parse(raw);
      return Array.isArray(plans) ? plans.filter((plan) => plan && typeof plan === "object") : [];
    }
    const legacy = localStorage.getItem(LEGACY_KEY);
    if (legacy) {
      const plan = JSON.parse(legacy);
      return plan && typeof plan === "object" && !Array.isArray(plan)
        ? [{ id: "legacy", savedAt: Date.now(), scheduleSource: "fallback", ...plan }]
        : [];
    }
  } catch {
    // Storage blocked or corrupt: start with an empty list.
  }
  return [];
}

export function persistSavedPlans(plans) {
  try {
    localStorage.setItem(SAVED_KEY, JSON.stringify(Array.isArray(plans) ? plans : []));
  } catch {
    // Ignore: saving is a convenience, the app still works without it.
  }
}
