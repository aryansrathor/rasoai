"""Database, importer and API tests (the API is exercised in-process, no server needed)."""
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend import db, importer
from backend.main import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "data" / "sample_recipes.csv"


def fresh_db() -> Path:
    path = Path(tempfile.mkdtemp()) / "t.db"
    importer.import_file(str(SAMPLE), path)
    return path


class DatabaseTests(unittest.TestCase):
    def test_import_loads_recipes_and_is_idempotent(self):
        path = fresh_db()
        again = importer.import_file(str(SAMPLE), path)
        self.assertEqual(again["inserted"], 0)
        self.assertEqual(again["duplicates"], 12)
        with db.connect(path) as conn:
            self.assertEqual(db.count_recipes(conn), 12)

    def test_duplicate_name_is_rejected(self):
        path = fresh_db()
        with db.connect(path) as conn:
            rec = {"name": "Poha", "ingredients": "rice", "instructions": "x"}
            self.assertIsNone(db.add_recipe(conn, rec))

    def test_recipe_without_usable_keywords_is_rejected(self):
        path = fresh_db()
        with db.connect(path) as conn:
            with self.assertRaises(ValueError):
                db.add_recipe(conn, {"name": "Empty", "ingredients": "2 tsp", "instructions": "x"})

    def test_missing_columns_are_reported(self):
        bad = Path(tempfile.mkdtemp()) / "bad.csv"
        bad.write_text("RecipeName,Ingredients\nA,rice\n")
        with self.assertRaisesRegex(ValueError, "instructions"):
            importer.import_file(str(bad), Path(tempfile.mkdtemp()) / "x.db")

    def test_suggestions_filter_by_prefix(self):
        with db.connect(fresh_db()) as conn:
            words = [s["keyword"] for s in db.suggest_ingredients(conn, "pan")]
        self.assertIn("paneer", words)
        self.assertTrue(all(w.startswith("pan") for w in words))


class KaggleFormatTests(unittest.TestCase):
    """Shape of cuisines.csv: messy whitespace, text prep_time, image URL, few columns."""

    def test_messy_scraped_row_is_cleaned(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "r.csv").write_text(
            'name,image_url,description,cuisine,course,diet,prep_time,ingredients,instructions\n'
            '"Curd Semiya","https://x.com/img/curd.jpg","Tasty","Indian","Lunch","Vegetarian",'
            '"Total in 1 H 5 M","\n\t\t1/2 cup Semiya\n\t\t, roasted\n\n1 cup Curd\n",'
            '"Boil it.Drain it."\n')
        db_path = tmp / "t.db"
        self.assertEqual(importer.import_file(str(tmp / "r.csv"), db_path)["inserted"], 1)
        with db.connect(db_path) as conn:
            row = db.get_recipe(conn, 1)
        self.assertEqual(row["total_mins"], 65)
        self.assertEqual(row["ingredients"], "1/2 cup Semiya, roasted\n1 cup Curd")
        self.assertEqual(row["instructions"], "Boil it. Drain it.")
        self.assertEqual(row["image_path"], "https://x.com/img/curd.jpg")  # kept as URL


class ImageTests(unittest.TestCase):
    def test_images_are_linked_by_filename_and_served(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "images" / "north").mkdir(parents=True)
        (tmp / "images" / "north" / "aloo.jpg").write_bytes(b"fakejpg")
        (tmp / "r.csv").write_text(
            "RecipeName,Ingredients,Instructions,Cuisine,Course,Diet,PrepTimeInMins,"
            "CookTimeInMins,TotalTimeInMins,Servings,URL,Image\n"
            "Aloo Fry,potato,Fry it.,N,M,V,1,1,2,1,,aloo\n"
            "Plain Rice,rice,Boil it.,N,M,V,1,1,2,1,,nothere.jpg\n")
        summary = importer.import_file(str(tmp / "r.csv"), tmp / "t.db", images_dir=tmp / "images")
        self.assertEqual(summary["images_matched_locally"], 1)
        client = TestClient(create_app(tmp / "t.db", tmp / "images"))
        recipe = client.post("/chat", json={"ingredients": ["potato"]}).json()["recipe"]
        self.assertEqual(recipe["image_url"], "/images/north/aloo.jpg")
        self.assertEqual(client.get(recipe["image_url"]).content, b"fakejpg")


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(fresh_db()))

    def test_chat_returns_recipe_and_logs_search(self):
        body = self.client.post("/chat", json={"ingredients": ["paneer", "spinach"]}).json()
        self.assertTrue(body["found"])
        self.assertEqual(body["recipe"]["name"], "Palak Paneer")
        history = self.client.get("/history").json()
        self.assertEqual(history[0]["recipe"], "Palak Paneer")

    def test_chat_no_match(self):
        body = self.client.post("/chat", json={"ingredients": ["chocolate", "vanilla"]}).json()
        self.assertFalse(body["found"])

    def test_chat_validates_input(self):
        self.assertEqual(self.client.post("/chat", json={"ingredients": []}).status_code, 422)

    def test_added_recipe_becomes_searchable(self):
        new = {"name": "Lemon Rice", "ingredients": "rice, lemon, peanuts, curry leaves",
               "instructions": "Temper and mix."}
        self.assertEqual(self.client.post("/recipes", json=new).status_code, 201)
        self.assertEqual(self.client.post("/recipes", json=new).status_code, 409)
        body = self.client.post("/chat", json={"ingredients": ["lemon", "peanuts"]}).json()
        self.assertEqual(body["recipe"]["name"], "Lemon Rice")

    def test_ranked_results_with_limit_and_filters(self):
        body = self.client.post("/chat", json={"ingredients": ["onion", "tomato"], "limit": 3}).json()
        self.assertTrue(body["found"])
        self.assertLessEqual(len(body["others"]), 2)
        covs = [body["coverage"]] + [o["coverage"] for o in body["others"]]
        self.assertEqual(covs, sorted(covs, reverse=True))
        diets = self.client.get("/filters").json()["diet"]
        self.assertTrue(diets)
        only = self.client.post("/chat", json={"ingredients": ["onion"], "diet": diets[0],
                                               "limit": 10}).json()
        for item in [only] + only.get("others", []):
            if only["found"]:
                self.assertEqual(item["recipe"]["diet"], diets[0])

    def test_name_lookup(self):
        names = self.client.get("/recipes/names").json()
        self.assertEqual(len(names), 12)
        self.assertEqual(names, sorted(names, key=lambda r: r["name"].lower()))
        one = self.client.get(f"/recipes/{names[0]['id']}").json()
        self.assertEqual(one["name"], names[0]["name"])
        self.assertEqual(self.client.get("/recipes/99999").status_code, 404)

    def test_favorites_roundtrip(self):
        rid = self.client.get("/recipes/names").json()[0]["id"]
        self.assertEqual(self.client.post(f"/favorites/{rid}").status_code, 201)
        self.client.post(f"/favorites/{rid}")  # saving twice is harmless
        self.assertEqual([r["id"] for r in self.client.get("/favorites").json()], [rid])
        self.assertEqual(self.client.get("/").json()["favorites"], 1)
        self.client.delete(f"/favorites/{rid}")
        self.assertEqual(self.client.get("/favorites").json(), [])
        self.assertEqual(self.client.post("/favorites/99999").status_code, 404)


if __name__ == "__main__":
    unittest.main()
