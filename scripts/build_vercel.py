"""Assemble the Vercel deployment (React build + FastAPI function) in .vercel-build/.

Usage:
    python -m scripts.build_vercel          # build the frontend and stage the files
    cd .vercel-build && vercel deploy --prod

Static files in public/ are served by Vercel's CDN; every other path (/, /api/*, /health)
is rewritten to the FastAPI function in api/index.py.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / ".vercel-build"
TEMPLATE = ROOT / "deploy" / "vercel"
CODE = ("backend", "src", "config", "db", "integrations")
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc", "*.sqlite3", "*.sqlite3-*")


def main() -> int:
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    subprocess.run([npm, "run", "build"], cwd=ROOT / "frontend", check=True)
    linked = TARGET / ".vercel"
    keep = TARGET.parent / ".vercel-link.tmp"
    if linked.exists():
        shutil.rmtree(keep, ignore_errors=True)
        shutil.move(linked, keep)
    shutil.rmtree(TARGET, ignore_errors=True)
    shutil.copytree(TEMPLATE, TARGET)
    if keep.exists():
        shutil.move(keep, linked)
    for name in CODE:
        shutil.copytree(ROOT / name, TARGET / name, ignore=SKIP)
    dist = ROOT / "frontend" / "dist"
    shutil.copytree(dist, TARGET / "frontend" / "dist")
    # The build uses base /static/, so the CDN copy lives under public/static/.
    shutil.copytree(dist, TARGET / "public" / "static")
    print(f"Despliegue preparado en {TARGET}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
