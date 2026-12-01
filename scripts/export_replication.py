"""Empaqueta la evidencia publicable de replicación para depositarla junto al artículo.

Incluye configuración, dependencias, entorno, huellas de las fuentes y los archivos
publicables de las corridas de Fase 2 (run, partition, result, state). Excluye textos
de casos, copias de trabajo (work.json, checkpoint.json), modelos (*.joblib) y
credenciales. Cada archivo del paquete queda listado con su SHA-256 en MANIFEST.json.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from hashlib import sha256
from importlib.metadata import distributions
import json
import platform
import sys
from zipfile import ZIP_DEFLATED, ZipFile

from src.data.catalog import DatasetCatalog
from src.inference.services import SocApi
from src.utils.config import load_config

PROJECT_FILES = ("src/benchmark/eurepoc.py", "src/benchmark/runner.py", "src/benchmark/presentation.py", "scripts/soc_benchmark_eurepoc.py", "config/analytics.yaml", "config/datasets.yaml", "config/privacy.yaml",
                 "config/prompts/soc_evidencia_explicita_v1.txt", "requirements.txt", "requirements.lock.txt",
                 "docs/REPLICABILIDAD.md", "docs/FASE_2.md", "docs/FASE_3.md", "docs/PROTOCOLO_ANOTACION_CASO06.md",
                 "output/articulo-soc/supplementary/README.md", "output/articulo-soc/supplementary/simulate.py",
                 "output/articulo-soc/supplementary/verify_numbers.py",
                 "output/articulo-soc/supplementary/simulation-results.json")
RUN_FILES = ("run.json", "partition.json", "result.json", "state.json")


def _json(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _pseudonymize(data: bytes) -> bytes:
    """Replace the account identifier with a stable, non-reversible label."""
    record = json.loads(data)
    owner = record.get("owner")
    if isinstance(owner, str) and owner != "prueba_tecnica_cli":
        record["owner"] = "cuenta-" + sha256(owner.encode()).hexdigest()[:10]
        record["owner_pseudonymized"] = True
    return _json(record)


README = """Paquete de replicación SOC Report Router (Caso 06)

- proyecto/: configuración, dependencias, documentación y simulación del artículo.
- corridas/phase2/: run, partition, result y state de cada corrida de Fase 2.
  Sin textos de casos, copias de trabajo ni modelos. En run.json, el campo owner se
  seudonimiza (owner_pseudonymized=true); por eso su content_sha256 corresponde al
  archivo original y no se recalcula aquí. result.json y partition.json no se alteran.
- corridas/benchmark/: benchmark externo EuRepoC (result.json y figura), sin textos.
- datos/huellas-fuentes.json: SHA-256 observado y fijado de cada fuente local.
  Las fuentes VCDB (revisión f6f98c0) y EuRepoC 1.3.2 se descargan aparte.
- entorno/: plataforma y pip freeze del equipo que generó el paquete.
- verificacion/: último informe de scripts.verify_replication.
- MANIFEST.json: SHA-256 y tamaño de cada archivo del paquete.

Comandos: ver proyecto/docs/REPLICABILIDAD.md.
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs", nargs="*", default=None,
                        help="IDs de corridas de Fase 2 a incluir (por defecto, todas las completadas).")
    parser.add_argument("--keep-owner", action="store_true",
                        help="Conservar el identificador de cuenta en run.json (por defecto se seudonimiza).")
    args = parser.parse_args()
    settings = load_config()
    catalog = DatasetCatalog(settings, SocApi(settings.api))
    phase2 = settings.path(f"{settings.runs_dir}/{settings.training.directory}")
    candidates = sorted(p for p in phase2.iterdir() if p.is_dir() and (p / "result.json").is_file()) if phase2.is_dir() else []
    if args.runs is not None:
        wanted = set(args.runs)
        candidates = [p for p in candidates if p.name in wanted]
        missing = wanted - {p.name for p in candidates}
        if missing:
            print("Corridas sin result.json: " + ", ".join(sorted(missing)), file=sys.stderr)
            return 1
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = settings.path(f"{settings.runs_dir}/replication/paquete-replicacion-{stamp}.zip")
    target.parent.mkdir(parents=True, exist_ok=True)
    entries: dict[str, bytes] = {}
    for name in PROJECT_FILES:
        path = settings.path(name)
        if path.is_file():
            entries[f"proyecto/{name}"] = path.read_bytes()
    for run in candidates:
        for name in RUN_FILES:
            if (run / name).is_file():
                data = (run / name).read_bytes()
                if name == "run.json" and not args.keep_owner:
                    data = _pseudonymize(data)
                entries[f"corridas/phase2/{run.name}/{name}"] = data
    benchmark = settings.path(f"{settings.runs_dir}/benchmark")
    if benchmark.is_dir():
        for path in sorted(benchmark.glob("*/*/*")):
            if path.name in ("result.json", "benchmark-eurepoc.png"):
                entries[f"corridas/benchmark/{path.relative_to(benchmark).as_posix()}"] = path.read_bytes()
    report = settings.path(f"{settings.runs_dir}/replication/verificacion.json")
    if report.is_file():
        entries["verificacion/verify_replication.json"] = report.read_bytes()
    entries["entorno/plataforma.json"] = _json({
        "python": sys.version, "implementation": platform.python_implementation(),
        "system": platform.system(), "release": platform.release(), "machine": platform.machine(),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    })
    entries["entorno/pip-freeze.txt"] = "\n".join(sorted(
        f"{d.metadata['Name']}=={d.version}" for d in distributions() if d.metadata["Name"])).encode() + b"\n"
    entries["datos/huellas-fuentes.json"] = _json(catalog.verify_pins())
    manifest = {name: {"sha256": sha256(data).hexdigest(), "bytes": len(data)} for name, data in sorted(entries.items())}
    with ZipFile(target, "w", ZIP_DEFLATED) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data)
        archive.writestr("MANIFEST.json", _json(manifest))
        archive.writestr("LEEME.txt", README)
    print(f"{len(candidates)} corridas, {len(entries)} archivos.")
    print(target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
