"""Settings. Reads app/.env if it exists; a variable already set in the environment wins."""
import os
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
_env = os.path.join(HERE, ".env")
if os.path.exists(_env):
    for _line in open(_env, encoding="utf-8-sig"):
        _k, _eq, _v = _line.strip().partition("=")
        if _eq and not _k.startswith("#") and _v.strip():
            os.environ.setdefault(_k.strip(), _v.strip())

DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(HERE, "..", "data")
DOCS = os.path.join(DATA_DIR, "documents")
DB = os.path.join(DATA_DIR, "database", "lanesure_claims.db")
TODAY = date.fromisoformat(os.environ.get("SCENARIO_DATE", "2026-12-18"))  # hackathon/DATA.md fixes "today"
EMBED_MODEL = os.environ.get("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
CACHE = os.path.join(HERE, "cache")
