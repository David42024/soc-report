"""Download the public datasets that are too large for Git and verify their SHA-256.

    python -m scripts.download_datasets            # VCDB original (58 MB)
    python -m scripts.download_datasets --check    # only verify what is already on disk

EuRepoC already ships in data/eurepoc/. The expected hashes come from config/datasets.yaml,
so a file that does not match the catalog is deleted and never used.
"""
from __future__ import annotations

import argparse
import sys
from hashlib import file_digest
from pathlib import Path

import httpx
import yaml

ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "vcdb_original": "https://codeload.github.com/vz-risk/VCDB/zip/f6f98c00f66ab35f5b49977a5852ce94a5bb31d1",
}


def sha256_of(path: Path) -> str:
    with path.open("rb") as handle:
        return file_digest(handle, "sha256").hexdigest()


def catalog() -> dict[str, dict]:
    config = yaml.safe_load((ROOT / "config" / "datasets.yaml").read_text(encoding="utf-8"))
    return {item["id"]: item for item in config["datasets"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="solo verifica los archivos existentes")
    args = parser.parse_args()
    entries = catalog()
    failed = False
    for dataset_id, item in entries.items():
        if "sha256" not in item or not item.get("path"):
            continue
        path = ROOT / item["path"]
        expected = item["sha256"]
        if path.exists() and sha256_of(path) == expected:
            print(f"ok        {dataset_id}  {item['path']}")
            continue
        url = SOURCES.get(dataset_id)
        if args.check or not url:
            print(f"falta     {dataset_id}  {item['path']}" + ("" if url else "  (se genera con los scripts del proyecto)"))
            failed = failed or (args.check and bool(url))
            continue
        print(f"descarga  {dataset_id}  {url}")
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(path.suffix + ".partial")
        with httpx.stream("GET", url, follow_redirects=True, timeout=120) as response:
            response.raise_for_status()
            with partial.open("wb") as output:
                for chunk in response.iter_bytes(1 << 20):
                    output.write(chunk)
        if sha256_of(partial) != expected:
            partial.unlink()
            print(f"ERROR     {dataset_id}: la huella SHA-256 no coincide con el catálogo; se descartó la descarga.")
            failed = True
            continue
        partial.replace(path)
        print(f"ok        {dataset_id}  {item['path']}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
