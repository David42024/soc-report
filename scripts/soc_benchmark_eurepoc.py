"""Benchmark externo TF-IDF sobre EuRepoC 1.3.2 con su taxonomía nativa.

Reutiliza el protocolo de Fase 2 (cuotas 70/15/15 por grupos, validación anidada 5×3
con Optuna, selección en Validación) y mide una sola vez cada configuración elegida en
su Prueba propia. No es una medición del triaje SOC: las clases son las de EuRepoC.
También se ejecuta desde Streamlit, en Experimentación → Benchmark externo EuRepoC.
"""
from __future__ import annotations

import argparse
import sys

import optuna

from src.benchmark.runner import FAMILIES, directory, run_benchmark
from src.benchmark.samplers import run_sampler_comparison
from src.utils.config import load_config
from src.utils.errors import AnalyticsError
from src.utils.reproducibility import seed_everything


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, help="Semilla (por defecto la de config/analytics.yaml).")
    parser.add_argument("--trials", type=int, help="Trials de Optuna por fold externo y modelo.")
    parser.add_argument("--compare-samplers", action="store_true", help="Comparar TPE con búsqueda aleatoria sin evaluar Prueba.")
    parser.add_argument("--startup-trials", type=int, help="Ensayos aleatorios iniciales de TPE en la comparación.")
    parser.add_argument("--min-groups", type=int, default=20, help="Grupos mínimos por clase para conservarla.")
    parser.add_argument("--no-figure", action="store_true", help="No exportar la figura PNG.")
    args = parser.parse_args()
    if args.startup_trials is not None and not args.compare_samplers:
        parser.error("--startup-trials requiere --compare-samplers.")
    try:
        settings = load_config()
        seed = settings.seed if args.seed is None else args.seed
        seed_everything(seed)
        if args.compare_samplers:
            trials = settings.optimization.default_trials if args.trials is None else args.trials
            startup = settings.optimization.startup_trials if args.startup_trials is None else args.startup_trials
            optuna.logging.set_verbosity(optuna.logging.ERROR)
            result, output = run_sampler_comparison(settings, seed=seed, trials=trials, startup_trials=startup,
                                                    min_groups=args.min_groups)
            for family, records in result["families"].items():
                print(f"{family}: F1 externo Random {records['random']['summary']['mean']:.4f}; "
                      f"TPE {records['tpe']['summary']['mean']:.4f}; "
                      f"diferencia {records['comparison']['mean_delta_tpe_minus_random']:+.4f}")
            print(output)
            return 0
        trials = settings.training.default_trials_per_fold if args.trials is None else args.trials
        result = run_benchmark(settings, seed=seed, trials=trials, min_groups=args.min_groups, figure=not args.no_figure)
    except AnalyticsError as error:
        print(str(error), file=sys.stderr)
        return 1
    dataset, final = result["dataset"], result["final"]
    print(f"Benchmark EuRepoC {result['run_id']}")
    print(f"Casos {dataset['cases']} en {dataset['groups']} grupos, clases {len(final['labels'])}.")
    for family in FAMILIES:
        summary = result["families"][family]["summary"]
        metrics = final["models"][family]
        print(f"{family}: F1 macro 5 folds {summary['mean']:.4f} ± {summary['sample_sd']:.4f}; "
              f"Prueba {metrics['overall']['f1_macro']:.4f} IC95 {metrics['intervals'].get('f1_macro', {}).get('ci95')}")
    for name in ("baseline_mayoritaria", "baseline_estratificada"):
        print(f"{name}: Prueba F1 macro {final['models'][name]['overall']['f1_macro']:.4f}")
    print(directory(settings) / result["run_id"] / "result.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
