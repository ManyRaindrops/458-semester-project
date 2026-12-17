"""Generate and independently validate recipe preparation schedules.

Gemini is optional. Every response is validated against a user's available
windows; invalid or unavailable model output falls back to a deterministic plan.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
    # Load bread-api/.env no matter which directory uvicorn is started from.
    load_dotenv(Path(__file__).with_name(".env"))
except ImportError:
    pass

# Gemini sometimes answers 503 "high demand"; retry briefly before falling back.
GEMINI_RETRIES = 3
GEMINI_RETRY_DELAY_S = 1.5


def _minutes(value: str) -> int:
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value or ""):
        raise ValueError(f"Invalid 24-hour time: {value!r}")
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


def _valid_windows(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    valid = []
    for window in windows:
        try:
            start, end = _minutes(window["start"]), _minutes(window["end"])
            if end > start:
                valid.append({**window, "_start": start, "_end": end})
        except (KeyError, TypeError, ValueError):
            continue
    return valid


def validate_schedule(
    blocks: list[dict[str, Any]], windows: list[dict[str, Any]], recipe: dict[str, Any] | None = None,
) -> bool:
    """Reject malformed timing, overlap, window violations, or omitted recipe steps."""
    valid_windows = _valid_windows(windows)
    if not blocks or not valid_windows:
        return False
    by_day: dict[str, list[tuple[int, int]]] = {}
    for block in blocks:
        try:
            start, end = _minutes(block["start_time"]), _minutes(block["end_time"])
            duration = int(block["duration_min"])
            day = str(block["day"])
            if not day or not str(block.get("step_text", "")).strip() or end <= start or duration != end - start:
                return False
            if not any(
                window.get("day") == day
                and window["_start"] <= start
                and end <= window["_end"]
                for window in valid_windows
            ):
                return False
            by_day.setdefault(day, []).append((start, end))
        except (KeyError, TypeError, ValueError):
            return False
    no_overlaps = all(
        all(current[0] >= previous[1] for previous, current in zip(sorted(day_blocks), sorted(day_blocks)[1:]))
        for day_blocks in by_day.values()
    )
    if not no_overlaps:
        return False
    if recipe is not None:
        recipe_steps = recipe.get("steps") or []
        if not recipe_steps:
            return False
        stop_words = {"the", "and", "for", "with", "until", "then", "into", "from", "this", "that"}
        block_tokens = [
            set(re.findall(r"[a-z0-9]+", str(block.get("step_text", "")).casefold())) - stop_words
            for block in blocks
        ]
        block_cursor = 0
        for source_step in recipe_steps:
            source_tokens = set(re.findall(r"[a-z0-9]+", str(source_step).casefold())) - stop_words
            if not source_tokens:
                continue
            found_at = None
            for index in range(block_cursor, len(block_tokens)):
                coverage = len(source_tokens & block_tokens[index]) / len(source_tokens)
                if coverage >= 0.4:
                    found_at = index
                    break
            if found_at is None:
                return False
            block_cursor = found_at
    return True


def build_fallback_schedule(recipe: dict[str, Any], servings: int, free_windows: list[dict[str, Any]]) -> dict[str, Any]:
    """Fit ordered recipe steps sequentially into the first sufficiently long window."""
    if servings < 1:
        raise ValueError("servings must be at least 1")
    duration = max(1, int(recipe.get("total_minutes") or 1))
    chosen = next(
        (window for window in _valid_windows(free_windows) if window["_end"] - window["_start"] >= duration),
        None,
    )
    if chosen is None:
        return {
            "source": "fallback",
            "schedule_blocks": [],
            "validation": {"valid": False, "reason": "No available window can fit the full recipe duration."},
        }
    source_steps = recipe.get("steps") or [f"Prepare {recipe.get('title', 'the recipe')}."]
    # Group adjacent instructions if the source has more steps than cooking minutes.
    count = min(len(source_steps), duration)
    group_size = math.ceil(len(source_steps) / count)
    steps = [
        " ".join(str(step) for step in source_steps[start:start + group_size])
        for start in range(0, len(source_steps), group_size)
    ]
    count = len(steps)
    # Allocate each minute across blocks without losing time to rounding.
    base, remainder = divmod(duration, count)
    cursor = chosen["_start"]
    blocks = []
    for index, step in enumerate(steps):
        block_duration = base + (1 if index < remainder else 0)
        end = cursor + block_duration
        blocks.append({
            "id": f"step_{index + 1}", "day": chosen["day"],
            "start_time": f"{cursor // 60:02d}:{cursor % 60:02d}",
            "end_time": f"{end // 60:02d}:{end % 60:02d}",
            "duration_min": block_duration, "step_text": step, "checked": False,
        })
        cursor = end
    return {"source": "fallback", "schedule_blocks": blocks,
            "validation": {"valid": validate_schedule(blocks, free_windows, recipe), "reason": None}}


def _gemini_schedule(recipe: dict[str, Any], servings: int, free_windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Import the optional SDK only when a key is configured.
    from google import genai
    from google.genai import errors as genai_errors, types

    schema = {
        "type": "OBJECT", "properties": {"schedule_blocks": {
            "type": "ARRAY", "items": {"type": "OBJECT", "properties": {
                "id": {"type": "STRING"}, "day": {"type": "STRING"},
                "start_time": {"type": "STRING"}, "end_time": {"type": "STRING"},
                "duration_min": {"type": "INTEGER"}, "step_text": {"type": "STRING"},
                "checked": {"type": "BOOLEAN"},
            }, "required": ["id", "day", "start_time", "end_time", "duration_min", "step_text"]}
        }}, "required": ["schedule_blocks"]
    }
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = (
        "Create an ordered, concise cooking schedule. Use only the supplied recipe steps, "
        "fit every block completely inside one supplied day/time window, avoid overlap, "
        "and keep total scheduled duration within the recipe estimate. Include a food "
        "safety reminder for poultry. Return JSON only.\n" + json.dumps({
            "recipe": recipe, "servings": servings, "free_windows": free_windows,
        })
    )
    for attempt in range(GEMINI_RETRIES):
        try:
            response = client.models.generate_content(
                model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"), contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json", response_schema=schema, temperature=0.2),
            )
            break
        except genai_errors.ServerError:
            # Transient overload on Google's side; anything else falls through to the fallback.
            if attempt == GEMINI_RETRIES - 1:
                raise
            time.sleep(GEMINI_RETRY_DELAY_S * (attempt + 1))
    parsed = json.loads(response.text)
    return parsed["schedule_blocks"]


def create_schedule(recipe: dict[str, Any], servings: int, free_windows: list[dict[str, Any]]) -> dict[str, Any]:
    """Use validated Gemini output when available; otherwise use the local fallback."""
    if servings < 1:
        raise ValueError("servings must be at least 1")
    if os.getenv("GEMINI_API_KEY"):
        try:
            blocks = _gemini_schedule(recipe, servings, free_windows)
            if validate_schedule(blocks, free_windows, recipe):
                return {"source": "gemini", "schedule_blocks": blocks,
                        "validation": {"valid": True, "reason": None}}
        except Exception as exc:  # SDK/network/schema errors all have safe fallback.
            print(f"Gemini scheduler unavailable; using deterministic fallback ({type(exc).__name__}).")
    return build_fallback_schedule(recipe, servings, free_windows)
