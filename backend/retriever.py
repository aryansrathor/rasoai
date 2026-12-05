"""Recipe retrieval: fuzzy keyword matching, coverage filter, ranking.

How a search works
  1. Normalize each query ingredient into keywords (textutils.keywords).
  2. Fuzzy-match every query keyword against the *vocabulary* of keywords in the
     database (RapidFuzz ratio >= FUZZY_THRESHOLD). The vocabulary has a few
     thousand words, far fewer than the recipes, so this is cheap.
  3. Look the matching vocabulary words up in the indexed `keywords` table to
     find candidate recipes (no full scan of the recipes).
  4. A query ingredient counts as matched when *all* its keywords matched.
     coverage = 100 * matched ingredients / query ingredients.
     Recipes below MIN_COVERAGE are dropped.
  5. score = 100 * 2k / (|query keywords| + |recipe keywords|)  (Dice-style),
     k = number of query keywords matched.
  6. Rank by (coverage, score); ties go to the lower recipe id so results are
     deterministic.
"""
from dataclasses import dataclass, field

from rapidfuzz import fuzz, process

from . import config, db
from .textutils import keywords


@dataclass
class Match:
    recipe_id: int
    coverage: float
    score: float
    matched: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


class Retriever:
    def __init__(self, db_path, threshold: int = config.FUZZY_THRESHOLD,
                 min_coverage: float = config.MIN_COVERAGE):
        self.db_path = db_path
        self.threshold = threshold
        self.min_coverage = min_coverage
        self._vocab: list[str] = []
        self.refresh()

    def refresh(self) -> None:
        """Reload the vocabulary. Call after recipes are added to the database."""
        with db.connect(self.db_path) as conn:
            self._vocab = db.vocabulary(conn)

    def _similar(self, word: str) -> set[str]:
        hits = process.extract(word, self._vocab, scorer=fuzz.ratio,
                               score_cutoff=self.threshold, limit=None)
        return {w for w, _score, _idx in hits}

    def rank(self, ingredients: list[str]) -> list[Match]:
        """Every eligible recipe, best first (see the module docstring for the rules)."""
        # (original text, keywords) per query ingredient; skip ones with no keywords
        groups = [(text, kws) for text in ingredients if (kws := keywords(text))]
        if not groups:
            return []
        query_kws = {k for _, kws in groups for k in kws}
        expansion = {k: self._similar(k) for k in query_kws}
        vocab_hits = set().union(*expansion.values())
        if not vocab_hits:
            return []

        placeholders = ",".join("?" * len(vocab_hits))
        with db.connect(self.db_path) as conn:
            rows = conn.execute(
                f"SELECT k.recipe_id, k.keyword, r.n_keywords FROM keywords k "
                f"JOIN recipes r ON r.id = k.recipe_id WHERE k.keyword IN ({placeholders})",
                list(vocab_hits),
            ).fetchall()

        hits: dict[int, set[str]] = {}
        sizes: dict[int, int] = {}
        for rid, kw, n in rows:
            hits.setdefault(rid, set()).add(kw)
            sizes[rid] = n

        ranked = []
        for rid, found in hits.items():
            matched_kws = {k for k in query_kws if expansion[k] & found}
            matched = [t for t, kws in groups if all(k in matched_kws for k in kws)]
            coverage = 100 * len(matched) / len(groups)
            if coverage < self.min_coverage:
                continue
            score = 100 * 2 * len(matched_kws) / (len(query_kws) + sizes[rid])
            missing = [t for t, _ in groups if t not in matched]
            ranked.append(((coverage, score, -rid),
                           Match(rid, round(coverage, 1), round(score, 1), matched, missing)))
        ranked.sort(key=lambda item: item[0], reverse=True)
        return [m for _, m in ranked]

    def search(self, ingredients: list[str]) -> Match | None:
        """The single best match, or None."""
        ranked = self.rank(ingredients)
        return ranked[0] if ranked else None
