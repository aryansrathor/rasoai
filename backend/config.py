"""Central configuration. Every tunable of the matching algorithm lives here."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# SQLite file. Override with the RASOAI_DB environment variable (tests do this).
DB_PATH = Path(os.environ.get("RASOAI_DB", ROOT / "data" / "rasoai.db"))

# Folder holding recipe images; served by the API at /images/<path>.
def _find_images_dir() -> Path:
    """RASOAI_IMAGES if set, else the first of the usual folder names that exists."""
    if os.environ.get("RASOAI_IMAGES"):
        return Path(os.environ["RASOAI_IMAGES"])
    for name in ("image_for_cuisines", "image_for _cuisines", "images"):
        if (ROOT / "data" / name).is_dir():
            return ROOT / "data" / name
    return ROOT / "data" / "images"


IMAGES_DIR = _find_images_dir()

# A query keyword matches a recipe keyword when RapidFuzz's ratio is at least this.
FUZZY_THRESHOLD = 90

# A recipe is eligible only if at least this percentage of the query ingredients match.
MIN_COVERAGE = 50

# Limits on what the API accepts.
MAX_QUERY_INGREDIENTS = 30
