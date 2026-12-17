"""Local SQLite recipe catalog and indexed ingredient candidate retrieval."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable


def default_database_path() -> Path:
    configured = os.getenv("RECIPE_DB_PATH", "data/processed/recipes.db")
    path = Path(configured)
    return path if path.is_absolute() else Path(__file__).parent / path


def _schema(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript("""
        CREATE TABLE IF NOT EXISTS catalog_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS recipes (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            total_minutes INTEGER NOT NULL CHECK(total_minutes > 0),
            category TEXT,
            payload_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ingredients (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ingredient_aliases (
            ingredient_id TEXT NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
            alias TEXT NOT NULL,
            PRIMARY KEY(ingredient_id, alias)
        );
        CREATE TABLE IF NOT EXISTS recipe_ingredients (
            recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
            ingredient_id TEXT NOT NULL REFERENCES ingredients(id),
            position INTEGER NOT NULL,
            raw_name TEXT NOT NULL,
            quantity_raw TEXT,
            quantity_value REAL,
            quantity_min REAL,
            quantity_max REAL,
            unit TEXT,
            quantity_status TEXT,
            quantity_source TEXT,
            optional INTEGER,
            PRIMARY KEY(recipe_id, position)
        );
        CREATE INDEX IF NOT EXISTS idx_recipe_ingredients_ingredient
            ON recipe_ingredients(ingredient_id, recipe_id);
        CREATE INDEX IF NOT EXISTS idx_recipe_duration ON recipes(total_minutes);
    """)
    # Upgrade fixture databases created by earlier iterations without dropping data.
    relation_columns = {row[1] for row in connection.execute("PRAGMA table_info(recipe_ingredients)")}
    for name, declaration in (
        ("raw_name", "TEXT"), ("quantity_raw", "TEXT"), ("quantity_value", "REAL"),
        ("quantity_min", "REAL"), ("quantity_max", "REAL"), ("unit", "TEXT"),
        ("quantity_status", "TEXT"), ("quantity_source", "TEXT"), ("optional", "INTEGER"),
    ):
        if name not in relation_columns:
            connection.execute(f"ALTER TABLE recipe_ingredients ADD COLUMN {name} {declaration}")


def _set_metadata(connection: sqlite3.Connection, metadata: dict[str, str]) -> None:
    connection.executemany(
        "INSERT INTO catalog_metadata(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        metadata.items(),
    )


def replace_catalog(
    recipes: Iterable[dict[str, Any]],
    database_path: Path | None = None,
    metadata: dict[str, str] | None = None,
) -> Path:
    """Atomically replace the SQLite catalog from a bounded recipe iterable."""
    target = database_path or default_database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        with connection:
            _schema(connection)
            connection.execute("DELETE FROM recipe_ingredients")
            connection.execute("DELETE FROM ingredient_aliases")
            connection.execute("DELETE FROM recipes")
            connection.execute("DELETE FROM ingredients")
            for recipe in recipes:
                recipe_id = recipe.get("id")
                title = recipe.get("title")
                duration = recipe.get("total_minutes")
                if not recipe_id or not title or not isinstance(duration, int) or duration <= 0:
                    raise ValueError("Every recipe needs an ID, title, and positive integer duration")
                connection.execute(
                    "INSERT INTO recipes(id,title,total_minutes,category,payload_json) VALUES(?,?,?,?,?)",
                    (recipe_id, title, duration, recipe.get("category"), json.dumps(recipe, ensure_ascii=False)),
                )
                for position, ingredient in enumerate(recipe.get("ingredients", [])):
                    ingredient_id = ingredient.get("id")
                    name = ingredient.get("name")
                    if not ingredient_id or not name:
                        raise ValueError(f"Recipe {recipe_id} contains an ingredient without an ID/name")
                    connection.execute(
                        "INSERT INTO ingredients(id,name) VALUES(?,?) "
                        "ON CONFLICT(id) DO NOTHING", (ingredient_id, name),
                    )
                    aliases = {name, *ingredient.get("aliases", [])}
                    connection.executemany(
                        "INSERT OR IGNORE INTO ingredient_aliases(ingredient_id,alias) VALUES(?,?)",
                        [(ingredient_id, alias) for alias in aliases if isinstance(alias, str) and alias.strip()],
                    )
                    connection.execute(
                        """INSERT INTO recipe_ingredients(
                            recipe_id,ingredient_id,position,raw_name,quantity_raw,quantity_value,
                            quantity_min,quantity_max,unit,quantity_status,quantity_source,optional
                        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            recipe_id, ingredient_id, position, ingredient.get("raw_name", name),
                            ingredient.get("quantity_raw"),
                            ingredient.get("quantity_value", ingredient.get("base_qty")),
                            ingredient.get("quantity_min"), ingredient.get("quantity_max"),
                            ingredient.get("unit"),
                            ingredient.get("quantity_status") or (
                                "exact" if ingredient.get("quantity_value", ingredient.get("base_qty")) is not None else "unknown"
                            ),
                            ingredient.get("quantity_source") or "fixture",
                            int(ingredient["optional"]) if ingredient.get("optional") is not None else None,
                        ),
                    )
            _set_metadata(connection, {"catalog_mode": "dataset", **(metadata or {})})
    return target


def initialize_database(source_path: Path | None = None, database_path: Path | None = None) -> Path:
    """Initialize fixture SQLite once; keep an imported dataset until explicitly reset."""
    source = source_path or Path(__file__).with_name("recipes.json")
    target = database_path or default_database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(target)) as connection:
        with connection:
            _schema(connection)
            mode = connection.execute(
                "SELECT value FROM catalog_metadata WHERE key='catalog_mode'"
            ).fetchone()
            # Dataset imports are deliberate and are not silently replaced by fixtures.
            if mode and mode[0] == "dataset":
                return target
            mtime = source.stat().st_mtime_ns
            current = connection.execute(
                "SELECT value FROM catalog_metadata WHERE key='source_mtime_ns'"
            ).fetchone()
            alias_count = connection.execute("SELECT COUNT(*) FROM ingredient_aliases").fetchone()[0]
            if current and current[0] == str(mtime) and alias_count > 0:
                return target
    recipes = json.loads(source.read_text(encoding="utf-8")).get("recipes")
    if not isinstance(recipes, list):
        raise ValueError("Recipe source must contain a recipes array")
    # replace_catalog marks this as dataset mode; reset its mode to fixture below.
    replace_catalog(recipes, target, {"source_mtime_ns": str(source.stat().st_mtime_ns)})
    with closing(sqlite3.connect(target)) as connection:
        with connection:
            _set_metadata(connection, {"catalog_mode": "fixture"})
    return target


def _ready(database_path: Path | None = None) -> Path:
    return initialize_database(database_path=database_path)


def load_recipes(database_path: Path | None = None) -> list[dict[str, Any]]:
    path = _ready(database_path)
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT payload_json FROM recipes ORDER BY id").fetchall()
    return [json.loads(row[0]) for row in rows]


def find_recipe(recipe_id: str, database_path: Path | None = None) -> dict[str, Any] | None:
    path = _ready(database_path)
    with closing(sqlite3.connect(path)) as connection:
        row = connection.execute("SELECT payload_json FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    return json.loads(row[0]) if row else None


def load_ingredient_vocabulary(database_path: Path | None = None) -> list[dict[str, Any]]:
    path = _ready(database_path)
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("""
            SELECT i.id, i.name, a.alias
            FROM ingredients i LEFT JOIN ingredient_aliases a ON a.ingredient_id=i.id
            ORDER BY i.id
        """).fetchall()
    vocabulary: dict[str, dict[str, Any]] = {}
    for ingredient_id, name, alias in rows:
        item = vocabulary.setdefault(ingredient_id, {"id": ingredient_id, "name": name, "aliases": []})
        if alias and alias not in item["aliases"] and alias != name:
            item["aliases"].append(alias)
    return list(vocabulary.values())


def recipes_for_ingredients(
    ingredient_ids: set[str], max_minutes: int | None = None,
    database_path: Path | None = None,
) -> list[dict[str, Any]]:
    """Retrieve only recipes sharing a matched canonical ingredient via the index."""
    if not ingredient_ids:
        return []
    path = _ready(database_path)
    placeholders = ",".join("?" for _ in ingredient_ids)
    duration_clause = " AND r.total_minutes <= ?" if max_minutes is not None else ""
    query = f"""SELECT DISTINCT r.payload_json FROM recipes r
        JOIN recipe_ingredients ri ON ri.recipe_id=r.id
        WHERE ri.ingredient_id IN ({placeholders}){duration_clause} ORDER BY r.id"""
    params: tuple[Any, ...] = tuple(sorted(ingredient_ids))
    if max_minutes is not None:
        params += (max_minutes,)
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute(query, params).fetchall()
    return [json.loads(row[0]) for row in rows]


def recipe_ids_for_ingredients(
    ingredient_ids: set[str], max_minutes: int | None = None,
    database_path: Path | None = None,
) -> set[str]:
    """Retrieve matching recipe IDs through the ingredient and duration indexes."""
    if not ingredient_ids:
        return set()
    path = _ready(database_path)
    placeholders = ",".join("?" for _ in ingredient_ids)
    duration_clause = " AND r.total_minutes <= ?" if max_minutes is not None else ""
    query = f"""SELECT DISTINCT r.id FROM recipes r
        JOIN recipe_ingredients ri ON ri.recipe_id=r.id
        WHERE ri.ingredient_id IN ({placeholders}){duration_clause}"""
    params: tuple[Any, ...] = tuple(sorted(ingredient_ids))
    if max_minutes is not None:
        params += (max_minutes,)
    with closing(sqlite3.connect(path)) as connection:
        return {row[0] for row in connection.execute(query, params)}


def catalog_recipe_count(database_path: Path | None = None) -> int:
    path = _ready(database_path)
    with closing(sqlite3.connect(path)) as connection:
        return int(connection.execute("SELECT COUNT(*) FROM recipes").fetchone()[0])
