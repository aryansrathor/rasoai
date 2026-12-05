"""Text normalization: turns free-form ingredient text into comparable keywords.

The same function is applied to recipe ingredients (at import time) and to the
user's query (at search time), so both sides are always compared like for like.
"""
import re

# Quantities/units and preparation words carry no information about *which*
# ingredient it is, so they are dropped. Extend this set if the dataset needs it.
STOP_WORDS = {
    # units and quantities
    "cup", "cups", "tsp", "tbsp", "teaspoon", "teaspoons", "tablespoon", "tablespoons",
    "gram", "grams", "kg", "ml", "litre", "litres", "liter", "pinch", "inch", "piece",
    "pieces", "handful", "few", "bunch", "medium", "large", "small", "sprig", "sprigs",
    # preparation
    "chopped", "sliced", "diced", "minced", "grated", "crushed", "ground", "finely",
    "roughly", "thinly", "peeled", "washed", "soaked", "boiled", "cooked", "cut",
    "cubes", "cubed", "halved", "mashed", "roasted", "fresh", "dried", "whole",
    # filler
    "and", "or", "the", "for", "into", "with", "taste", "needed", "optional", "required",
    "about", "approx", "your", "any", "some", "more", "extra", "little", "per",
}

_PARENTHESES = re.compile(r"\([^)]*\)")
_NOT_LETTERS = re.compile(r"[^a-z\s]")
MIN_TOKEN_LENGTH = 3  # tokens of two characters or fewer are discarded


def clean(text: str) -> str:
    """Lowercase; drop bracketed text, digits and punctuation; collapse spaces."""
    text = _PARENTHESES.sub(" ", text.lower())
    return " ".join(_NOT_LETTERS.sub(" ", text).split())


def keywords(text: str) -> list[str]:
    """Normalized, de-duplicated keywords of an ingredient string, in order."""
    seen: dict[str, None] = {}
    for token in clean(text).split():
        if len(token) >= MIN_TOKEN_LENGTH and token not in STOP_WORDS:
            seen.setdefault(token)
    return list(seen)
