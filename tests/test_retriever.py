"""The four retriever tests from the seminar report, plus text-normalization checks."""
import tempfile
import unittest
from pathlib import Path

from backend import db
from backend.retriever import Retriever
from backend.textutils import keywords


def make_db(recipes: dict[str, str]) -> Path:
    """Temp database with {name: ingredients} recipes."""
    path = Path(tempfile.mkdtemp()) / "test.db"
    db.init_db(path)
    with db.connect(path) as conn:
        for name, ingredients in recipes.items():
            db.add_recipe(conn, {"name": name, "ingredients": ingredients, "instructions": "Cook."})
    return path


def best_name(path: Path, query: list[str]) -> str | None:
    match = Retriever(path).search(query)
    if match is None:
        return None
    with db.connect(path) as conn:
        return db.get_recipe(conn, match.recipe_id)["name"]


class RetrieverTests(unittest.TestCase):
    def test_exact_ingredient_beats_partial_word(self):
        path = make_db({"Pea Curry": "pea, salt", "Peanut Chutney": "peanut, salt"})
        self.assertEqual(best_name(path, ["pea"]), "Pea Curry")

    def test_ranks_by_query_coverage_not_recipe_size(self):
        path = make_db({
            "Tight": "onion, tomato, garlic",
            "Partial": "onion, tomato, ginger, cumin, mustard, coriander",
            "Bloated": "onion, tomato, garlic, ginger, cumin, mustard, coriander, fennel",
        })
        # Tight covers 3/3 with the fewest extra words, so it must win.
        self.assertEqual(best_name(path, ["onion", "tomato", "garlic"]), "Tight")

    def test_no_match_below_minimum_coverage(self):
        path = make_db({"Onion Fry": "onion, oil"})
        # 1 of 4 query ingredients = 25% < 50%
        self.assertIsNone(best_name(path, ["onion", "tomato", "garlic", "ginger"]))

    def test_small_spelling_variation_is_accepted(self):
        path = make_db({"Dal": "toor dal, turmeric, salt"})
        self.assertEqual(best_name(path, ["tumeric"]), "Dal")  # ratio ~93

    def test_similar_but_different_word_is_rejected(self):
        path = make_db({"Potato Fry": "potato, oil"})
        self.assertIsNone(best_name(path, ["tomato"]))  # ratio ~67 < 90

    def test_missing_ingredients_are_reported(self):
        path = make_db({"Onion Fry": "onion, oil"})
        match = Retriever(path).search(["onion", "oil", "ginger"])
        self.assertEqual(match.missing, ["ginger"])
        self.assertAlmostEqual(match.coverage, 66.7, places=1)


class NormalizationTests(unittest.TestCase):
    def test_quantities_brackets_and_prep_words_removed(self):
        self.assertEqual(keywords("2 Onions (sliced), chopped"), ["onions"])

    def test_short_tokens_and_duplicates_dropped(self):
        self.assertEqual(keywords("Ghee or ghee, 1 tsp"), ["ghee"])


if __name__ == "__main__":
    unittest.main()
