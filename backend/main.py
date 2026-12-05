"""FastAPI service. Run from the project root:  uvicorn backend.main:app --reload"""
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, db
from .retriever import Retriever


class ChatRequest(BaseModel):
    ingredients: list[str] = Field(min_length=1, max_length=config.MAX_QUERY_INGREDIENTS)
    limit: int = Field(default=5, ge=1, le=10)  # how many ranked recipes to return
    diet: str | None = None                     # optional filters, exact match
    course: str | None = None


class RecipeIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    ingredients: str = Field(min_length=1)
    instructions: str = Field(min_length=1)
    description: str | None = None
    cuisine: str | None = None
    course: str | None = None
    diet: str | None = None
    prep_mins: int | None = Field(default=None, ge=0)
    cook_mins: int | None = Field(default=None, ge=0)
    total_mins: int | None = Field(default=None, ge=0)
    servings: int | None = Field(default=None, ge=1)
    source_url: str | None = None
    image_path: str | None = None  # a web URL, or a filename inside the images folder


def with_image_url(recipe: dict | None) -> dict | None:
    """Add image_url: absolute URLs pass through, stored filenames are served from /images."""
    if recipe and recipe.get("image_path"):
        p = recipe["image_path"]
        recipe["image_url"] = p if p.lower().startswith("http") else f"/images/{quote(p)}"
    return recipe


def _same(a: str | None, b: str | None) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def create_app(db_path=config.DB_PATH, images_dir=config.IMAGES_DIR) -> FastAPI:
    """App factory: paths are parameters so tests can use temporary ones."""
    app = FastAPI(title="RasoAI", description="Ingredient-based Indian recipe retrieval")
    if Path(images_dir).is_dir():
        app.mount("/images", StaticFiles(directory=images_dir), name="images")
    db.init_db(db_path)
    retriever = Retriever(db_path)

    @app.get("/")
    def status():
        with db.connect(db_path) as conn:
            return {"service": "RasoAI", **db.stats(conn)}

    @app.get("/ingredients")
    def ingredients(q: str = "", limit: int = Query(20, ge=1, le=5000)):
        """Ingredient keywords from the database, filtered by prefix, most common first."""
        with db.connect(db_path) as conn:
            return db.suggest_ingredients(conn, q, limit)

    @app.get("/filters")
    def filters():
        with db.connect(db_path) as conn:
            return db.filter_values(conn)

    @app.post("/chat")
    def chat(req: ChatRequest):
        """Best-matching recipes for the given ingredients, best first."""
        names = [i.strip() for i in req.ingredients if i.strip()]
        ranked = retriever.rank(names)
        results = []
        with db.connect(db_path) as conn:
            for match in ranked:
                recipe = db.get_recipe(conn, match.recipe_id)
                if req.diet and not _same(recipe["diet"], req.diet):
                    continue
                if req.course and not _same(recipe["course"], req.course):
                    continue
                results.append({"coverage": match.coverage, "score": match.score,
                                "matched": match.matched, "missing": match.missing,
                                "recipe": with_image_url(recipe)})
                if len(results) == req.limit:
                    break
            best = results[0] if results else None
            db.log_search(conn, names, best and best["recipe"]["id"],
                          best and best["coverage"], best and best["score"])
        if not best:
            return {"found": False,
                    "message": "No recipe covers at least half of those ingredients."}
        return {"found": True, **best, "others": results[1:]}

    @app.get("/recipes/names")
    def recipe_names():
        with db.connect(db_path) as conn:
            return db.list_names(conn)

    @app.get("/recipes/{recipe_id}")
    def recipe(recipe_id: int):
        with db.connect(db_path) as conn:
            found = db.get_recipe(conn, recipe_id)
        if not found:
            raise HTTPException(404, "Recipe not found.")
        return with_image_url(found)

    @app.post("/recipes", status_code=201)
    def add_recipe(recipe: RecipeIn):
        """Store a new recipe so future searches can return it."""
        with db.connect(db_path) as conn:
            try:
                new_id = db.add_recipe(conn, recipe.model_dump())
            except ValueError as exc:
                raise HTTPException(422, str(exc))
        if new_id is None:
            raise HTTPException(409, "A recipe with this name already exists.")
        retriever.refresh()
        return {"id": new_id}

    @app.get("/favorites")
    def favorites():
        with db.connect(db_path) as conn:
            return [with_image_url(r) for r in db.list_favorites(conn)]

    @app.post("/favorites/{recipe_id}", status_code=201)
    def save_favorite(recipe_id: int):
        with db.connect(db_path) as conn:
            if not db.add_favorite(conn, recipe_id):
                raise HTTPException(404, "Recipe not found.")
        return {"saved": recipe_id}

    @app.delete("/favorites/{recipe_id}")
    def delete_favorite(recipe_id: int):
        with db.connect(db_path) as conn:
            db.remove_favorite(conn, recipe_id)
        return {"removed": recipe_id}

    @app.get("/history")
    def history(limit: int = Query(10, ge=1, le=100)):
        with db.connect(db_path) as conn:
            return db.recent_searches(conn, limit)

    return app


app = create_app()
