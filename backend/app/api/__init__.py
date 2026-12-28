"""HTTP API layer (FastAPI). Exposes `app` so `uvicorn app.api:app` continues to work."""
from .api import app

__all__ = ["app"]
