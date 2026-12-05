"""Import a recipe workbook (.xlsx) or CSV into the SQLite database.

    python -m backend.importer data/cuisines.csv --images-dir "data/image_for _cuisines"
    python -m backend.importer data/sample_recipes.csv --reset

Column headers are matched case/punctuation-insensitively, so "RecipeName",
"recipe_name" and "Recipe Name" are all accepted. Only name, ingredients and
instructions are required; every other column is optional.
"""
import argparse
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd
from rapidfuzz import fuzz, process

from . import config, db

# internal field -> accepted header spellings (after lowercasing, letters/digits only)
COLUMN_ALIASES = {
    "name": ("recipename", "name"),
    "ingredients": ("ingredients",),
    "instructions": ("instructions",),
    "description": ("description",),
    "cuisine": ("cuisine",),
    "course": ("course",),
    "diet": ("diet",),
    "prep_mins": ("preptimeinmins", "prepmins"),
    "cook_mins": ("cooktimeinmins", "cookmins"),
    "total_mins": ("totaltimeinmins", "totalmins", "preptime", "totaltime"),
    "servings": ("servings",),
    "source_url": ("url", "sourceurl"),
    "image_path": ("imageurl", "image", "imagename", "imagepath", "imagefile", "img", "photo", "picture"),
}
REQUIRED = {"name", "ingredients", "instructions"}
INT_FIELDS = ("prep_mins", "cook_mins", "total_mins", "servings")


def _key(header: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(header).lower())


def parse_int(value):
    """Number or text such as '35', '35.0' or 'Total in 1 H 5 M' -> whole minutes/units."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        pass
    text = str(value or "")
    hours = re.search(r"(\d+)\s*h", text, re.I)
    mins = re.search(r"(\d+)\s*m", text, re.I)
    if hours or mins:
        return int(hours.group(1) if hours else 0) * 60 + int(mins.group(1) if mins else 0)
    return None


def clean_ingredients(text: str) -> str:
    """One ingredient per line. Scraped text is full of tabs/newlines; ', roasted'
    fragments belong to the previous line."""
    lines: list[str] = []
    for raw in str(text).split("\n"):
        line = " ".join(raw.split())
        if not line:
            continue
        if line.startswith(",") and lines:
            lines[-1] += line
        else:
            lines.append(line)
    return "\n".join(lines)


def clean_instructions(text: str) -> str:
    """Normalize whitespace and restore the missing space in 'colander.Pass'."""
    text = " ".join(str(text).split())
    return re.sub(r"([.!?])(?=[A-Z])", r"\1 ", text)


def load_frame(path: str) -> pd.DataFrame:
    """Read the file and rename its columns to the internal field names."""
    frame = pd.read_excel(path) if path.lower().endswith((".xlsx", ".xls")) else pd.read_csv(path)
    by_key = {_key(c): c for c in frame.columns}
    rename = {}
    for field, aliases in COLUMN_ALIASES.items():
        source = next((by_key[a] for a in aliases if a in by_key), None)
        if source is not None:
            rename[source] = field
    missing = sorted(REQUIRED - set(rename.values()))
    if missing:
        raise ValueError(f"missing required columns: {', '.join(missing)}")
    return frame[list(rename)].rename(columns=rename)


def _norm(text: str) -> str:
    """Lowercase letters and digits only, so 'Palak_Paneer-1.jpg' == 'palak paneer 1'."""
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


def index_images(images_dir) -> dict[str, str]:
    """Map normalized filename stem -> path relative to images_dir.
    A numeric prefix such as '3931.' in '3931.Khirapat_Panchakhadya.jpg' is ignored."""
    found: dict[str, str] = {}
    root = Path(images_dir)
    for p in sorted(root.rglob("*")):
        if p.is_file():
            found.setdefault(_norm(re.sub(r"^\d+[.\-_ ]+", "", p.stem)), p.relative_to(root).as_posix())
    return found


def resolve_image(value, found: dict[str, str], recipe_name: str = ""):
    """Find a local photo: same name as the image URL's file, else named like the recipe
    (exact, then close fuzzy match). Otherwise keep the web URL."""
    value = str(value).strip() if value else ""
    candidates = []
    if value:
        candidates.append(Path(urlparse(value).path).stem)
    if recipe_name:
        candidates += [recipe_name, re.sub(r"(?i)\brecipe\b", "", recipe_name),
                       re.split(r"(?i)\brecipe\b", recipe_name)[0]]
    keys = [_norm(c) for c in candidates if _norm(c)]
    for k in keys:
        if k in found:
            return found[k]
    for k in keys[1:]:  # fuzzy, recipe-name based only; strict threshold avoids wrong photos
        hit = process.extractOne(k, found.keys(), scorer=fuzz.ratio, score_cutoff=88)
        if hit:
            return found[hit[0]]
    return value if value.lower().startswith("http") else None


def import_file(path: str, db_path=config.DB_PATH, reset: bool = False, images_dir=None) -> dict:
    frame = load_frame(path)
    db.init_db(db_path)
    found = index_images(images_dir) if images_dir else None
    inserted = duplicates = invalid = local_images = 0
    with db.connect(db_path) as conn:
        if reset:
            conn.executescript("DELETE FROM search_log; DELETE FROM keywords; DELETE FROM recipes;")
        for rec in frame.astype(object).where(frame.notna(), None).to_dict("records"):
            if not (rec["name"] and rec["ingredients"] and rec["instructions"]):
                invalid += 1
                continue
            rec["ingredients"] = clean_ingredients(rec["ingredients"])
            rec["instructions"] = clean_instructions(rec["instructions"])
            for f in INT_FIELDS:
                rec[f] = parse_int(rec.get(f))
            if found is not None:
                rec["image_path"] = resolve_image(rec.get("image_path"), found, rec["name"])
                local_images += bool(rec["image_path"]) and not rec["image_path"].startswith("http")
            try:
                new_id = db.add_recipe(conn, rec, commit=False)
            except ValueError:
                invalid += 1
                continue
            if new_id is None:
                duplicates += 1
            else:
                inserted += 1
        conn.commit()  # one transaction for the whole file: fast and all-or-nothing
    summary = {"inserted": inserted, "duplicates": duplicates, "invalid": invalid}
    if found is not None:
        summary["image_files_in_folder"] = len(found)
        summary["images_matched_locally"] = local_images
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", help="path to .xlsx or .csv")
    parser.add_argument("--db", default=str(config.DB_PATH), help="database file")
    parser.add_argument("--reset", action="store_true", help="empty the database first")
    parser.add_argument("--images-dir", default=None,
                        help="folder of recipe images (searched recursively)")
    args = parser.parse_args()
    try:
        print(import_file(args.file, args.db, args.reset, args.images_dir))
    except (OSError, ValueError) as exc:
        print(f"import failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
