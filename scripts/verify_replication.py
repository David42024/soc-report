"""Verifica que dos corridas técnicas con la misma semilla produzcan resultados idénticos.

Compara partición y resultado, ignorando solo identificadores, fechas y tiempos
(campos cuya ruta contiene seconds/elapsed/_at/run_id) y content_sha256, que
incorpora esos campos volátiles.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import platform
import re
import sys

from src.training.jobs import technical_run
from src.training.runs import JobSpec
from src.utils.config import load_config

VOLATILE = re.compile(r"(seconds|elapsed|_at$|run_id|content_sha256)", re.I)


def differences(a, b, path=""):
    if type(a) is not type(b):
        yield path
    elif isinstance(a, dict):
        for key in sorted(set(a) | set(b)):
            if key not in a or key not in b:
                yield f"{path}/{key}"
            else:
                yield from differences(a[key], b[key], f"{path}/{key}")
    elif isinstance(a, list):
        if len(a) != len(b):
            yield path
        else:
            for index, (x, y) in enumerate(zip(a, b)):
                yield from differences(x, y, f"{path}[{index}]")
    elif a != b:
        yield path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--trials", type=int, default=None)
    parser.add_argument("--compare", nargs=2, metavar=("A", "B"),
                        help="Comparar dos result.json existentes (por ejemplo, del benchmark EuRepoC) sin ejecutar nada.")
    args = parser.parse_args()
    if args.compare:
        left, right = (json.loads(open(path, encoding="utf-8").read()) for path in args.compare)
        bad = [path for path in differences(left, right) if not VOLATILE.search(path)]
        print(f"Diferencias sustantivas: {len(bad)}")
        for item in bad[:20]:
            print("  ", item)
        return 1 if bad else 0
    settings = load_config()
    seed = settings.seed if args.seed is None else args.seed
    trials = args.trials or settings.training.default_trials_per_fold
    spec = JobSpec(source="sintetico", target="tipo", seed=seed, trials=trials,
                   models=("tfidf_logreg", "tfidf_svm"), local=settings.training.local)
    results, run_ids = [], []
    for _ in range(2):
        run_id, result = technical_run(settings, spec)
        run_ids.append(run_id)
        if not result:
            print(f"La corrida {run_id} terminó con error; consulta su state.json.", file=sys.stderr)
            return 1
        base = settings.path(f"{settings.runs_dir}/{settings.training.directory}/{run_id}")
        results.append({name: json.loads((base / name).read_text(encoding="utf-8"))
                        for name in ("partition.json", "result.json")})
    bad = [f"{name}{p}" for name in results[0]
           for p in differences(results[0][name], results[1][name]) if not VOLATILE.search(p)]
    print(f"Semilla {seed}, {trials} trials. Diferencias sustantivas: {len(bad)}")
    for item in bad[:20]:
        print("  ", item)
    first = results[0]["result.json"]["families"]
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(), "python": sys.version, "system": platform.platform(),
        "seed": seed, "trials": trials, "runs": run_ids, "substantive_differences": bad,
        "ignored_fields": VOLATILE.pattern, "identical": not bad,
        "partition_sha256": results[0]["result.json"].get("partition_sha256"),
        "f1_macro_mean": {model: data["summary"]["mean"] for model, data in first.items()},
    }
    target = settings.path(f"{settings.runs_dir}/replication/verificacion.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(target)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
