"""SQLite persistence layer.

Tables
  recipes     one row per recipe (the data the user sees)
  keywords    (recipe_id, keyword) pairs derived from each recipe's ingredients,
              indexed by keyword so a search never scans every recipe
  search_log  every search made through the API (query, result, coverage, score)
"""
import sqlite3
from pathlib import Path

from .textutils import keywords

SCHEMA = """
CREATE TABLE IF NOT EXISTS recipes (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    cuisine      TEXT,
    course       TEXT,
    diet         TEXT,
    prep_mins    INTEGER,
    cook_mins    INTEGER,
    total_mins   INTEGER,
    servings     INTEGER,
    ingredients  TEXT NOT NULL,
    instructions TEXT NOT NULL,
    source_url   TEXT,
    image_path   TEXT,
    description  TEXT,
    n_keywords   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS keywords (
    recipe_id INTEGER NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    keyword   TEXT NOT NULL,
    PRIMARY KEY (recipe_id, keyword)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_keywords_keyword ON keywords(keyword);
CREATE TABLE IF NOT EXISTS favorites (
    recipe_id INTEGER PRIMARY KEY REFERENCES recipes(id) ON DELETE CASCADE,
    saved_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS search_log (
    id          INTEGER PRIMARY KEY,
    searched_at TEXT NOT NULL DEFAULT (datetime('now')),
    query       TEXT NOT NULL,
    recipe_id   INTEGER REFERENCES recipes(id) ON DELETE SET NULL,
    coverage    REAL,
    score       REAL
);
"""

RECIPE_COLUMNS = (
    "name", "cuisine", "course", "diet", "prep_mins", "cook_mins",
    "total_mins", "servings", "ingredients", "instructions", "source_url", "image_path", "description",
)


def connect(path: Path | str) -> sqlite3.Connection:
    """Open a connection. One per request/operation: SQLite connections are cheap."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path: Path | str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as conn:
        conn.executescript(SCHEMA)


def add_recipe(conn: sqlite3.Connection, rec: dict, commit: bool = True) -> int | None:
    """Insert a recipe and its keywords.

    Returns the new id, or None if a recipe with that name already exists.
    Raises ValueError if the ingredients yield no usable keyword, because such a
    recipe could never be matched by a search.
    """
    kws = keywords(rec["ingredients"])
    if not kws:
        raise ValueError("ingredients contain no usable keywords")
    values = [rec.get(c) for c in RECIPE_COLUMNS]
    cur = conn.execute(
        f"INSERT OR IGNORE INTO recipes ({', '.join(RECIPE_COLUMNS)}, n_keywords) "
        f"VALUES ({', '.join('?' * (len(RECIPE_COLUMNS) + 1))})",
        [*values, len(kws)],
    )
    if cur.rowcount == 0:
        return None
    conn.executemany(
        "INSERT INTO keywords (recipe_id, keyword) VALUES (?, ?)",
        [(cur.lastrowid, k) for k in kws],
    )
    if commit:
        conn.commit()
    return cur.lastrowid


def get_recipe(conn: sqlite3.Connection, recipe_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM recipes WHERE id = ?", (recipe_id,)).fetchone()
    return dict(row) if row else None


def vocabulary(conn: sqlite3.Connection) -> list[str]:
    """Every distinct keyword in the database (the fuzzy-matching search space)."""
    return [r[0] for r in conn.execute("SELECT DISTINCT keyword FROM keywords")]


def suggest_ingredients(conn: sqlite3.Connection, prefix: str = "", limit: int = 20) -> list[dict]:
    """Keywords starting with `prefix`, most common first."""
    prefix = prefix.strip().lower().replace("%", "").replace("_", "")
    rows = conn.execute(
        "SELECT keyword, COUNT(*) AS recipes FROM keywords WHERE keyword LIKE ? "
        "GROUP BY keyword ORDER BY recipes DESC, keyword LIMIT ?",
        (prefix + "%", limit),
    )
    return [dict(r) for r in rows]


def log_search(conn, ingredients: list[str], recipe_id, coverage, score) -> None:
    conn.execute(
        "INSERT INTO search_log (query, recipe_id, coverage, score) VALUES (?, ?, ?, ?)",
        (", ".join(ingredients), recipe_id, coverage, score),
    )
    conn.commit()


def recent_searches(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    rows = conn.execute(
        "SELECT s.searched_at, s.query, r.name AS recipe, s.coverage, s.score "
        "FROM search_log s LEFT JOIN recipes r ON r.id = s.recipe_id "
        "ORDER BY s.id DESC LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in rows]


def count_recipes(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]


def list_names(conn: sqlite3.Connection) -> list[dict]:
    """(id, name) of every recipe, alphabetical: feeds the type-to-search name box."""
    rows = conn.execute("SELECT id, name FROM recipes ORDER BY name COLLATE NOCASE")
    return [dict(r) for r in rows]


def filter_values(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Distinct cuisine / course / diet values, for the filter drop-downs."""
    out = {}
    for column in ("cuisine", "course", "diet"):  # fixed names, never user input
        rows = conn.execute(
            f"SELECT DISTINCT {column} FROM recipes WHERE {column} IS NOT NULL "
            f"AND {column} != '' ORDER BY {column}")
        out[column] = [r[0] for r in rows]
    return out


def add_favorite(conn: sqlite3.Connection, recipe_id: int) -> bool:
    """Save a recipe. False if the recipe does not exist. Saving twice is harmless."""
    if get_recipe(conn, recipe_id) is None:
        return False
    conn.execute("INSERT OR IGNORE INTO favorites (recipe_id) VALUES (?)", (recipe_id,))
    conn.commit()
    return True


def remove_favorite(conn: sqlite3.Connection, recipe_id: int) -> None:
    conn.execute("DELETE FROM favorites WHERE recipe_id = ?", (recipe_id,))
    conn.commit()


def list_favorites(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT r.* FROM favorites f JOIN recipes r ON r.id = f.recipe_id "
        "ORDER BY f.saved_at DESC, r.id DESC")
    return [dict(r) for r in rows]


def stats(conn: sqlite3.Connection) -> dict:
    count = lambda table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    return {"recipes": count("recipes"), "favorites": count("favorites"),
            "searches": count("search_log")}
