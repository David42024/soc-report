"""Vercel Python function: the same FastAPI app used locally and in Docker."""
from backend.main import app  # noqa: F401  (Vercel looks for an ASGI object named `app`)
