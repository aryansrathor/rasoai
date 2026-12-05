# RasoAI: ingredient-based Indian recipe retrieval

FastAPI backend + SQLite database + Streamlit front end. No generative AI: every recipe shown comes from the database.

## Run it

```bash
pip install -r requirements.txt

# 1. Load data into SQLite (creates data/rasoai.db)
python -m backend.importer data/cuisines.csv --images-dir data/image_for_cuisines   # Kaggle dataset + local photos
python -m backend.importer data/sample_recipes.csv                                    # or the 12-recipe demo file

# 2. Two terminals, both from this folder
uvicorn backend.main:app --reload
streamlit run frontend/web_ui.py

# Tests
python -m unittest discover -s tests -t .
```
API docs while the backend runs: http://127.0.0.1:8000/docs

## Features
- **Typeahead ingredient search:** type "pan" and the list narrows to paneer, pancakes and so on (words come from the database).
- **Search by recipe name:** type part of a dish name and pick it from the list.
- Ranked top matches with photos, matched and missing ingredient chips, coverage and score.
- Diet and course filters; saved recipes (a `favorites` table); cook mode (tick off steps); add your own recipe; search history.
- Photos: local files in `data/image_for_cuisines` are matched by filename; otherwise the image URL from the CSV is fetched by the UI.

## How SQLite is integrated (the part to explain)

Python's built-in `sqlite3` module is used directly. No ORM, no extra install, one file (`data/rasoai.db`).

| Step | File | What happens |
|---|---|---|
| Schema | `backend/db.py` `SCHEMA` | 4 tables: `recipes`, `keywords`, `favorites`, `search_log` |
| Load | `backend/importer.py` | Excel/CSV to pandas to `db.add_recipe()` in ONE transaction |
| Index | `db.add_recipe()` | Each recipe's ingredients are normalized to keywords and stored in `keywords` |
| Search | `backend/retriever.py` | Fuzzy-match query words against the keyword vocabulary, then an indexed SQL lookup finds candidate recipes |
| Serve | `backend/main.py` | `/ingredients` (typeahead), `/chat` (ranked top-k + filters), `/recipes/names`, `/recipes/{id}`, `/favorites`, `/filters`, `/history` |
| Log | `db.log_search()` | Every search is stored, shown in the History tab |

Design choices to mention:
- **Why a `keywords` table?** Searching never scans all 3,248 recipes. An index on `keywords.keyword` makes the lookup fast.
- **Why fuzzy-match the vocabulary, not every recipe?** A few thousand distinct words are far fewer than all recipe keywords.
- **Why one connection per call?** SQLite connections are cheap, and this avoids sharing a connection across FastAPI threads.
- **Why one transaction for import?** It is faster, and a failed import leaves nothing half-written.
- **`UNIQUE(name)` + `INSERT OR IGNORE`** makes the import safe to re-run.
- All thresholds (90 fuzzy, 50% coverage) are in `backend/config.py`.

## Likely viva questions

- *Why not a bigger database (MySQL/Postgres)?* Single-user local app; SQLite is a file, needs no server, and handles this size easily.
- *Why 90 and 50%?* Implementation choices, not proven optima. Tune them on labelled queries (future work).
- *Why does "tomatoes" not match "tomato"?* The ratio is about 86, under 90. Plural handling is listed as future work.
- *Is the score a quality measure?* No. It is a lexical overlap used for ranking.
