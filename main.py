"""Root entrypoint preserving `uvicorn main:app --host 127.0.0.1 --port 8000`."""

from backend.main import app

__all__ = ["app"]
