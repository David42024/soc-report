"""Compare Optuna samplers on common EuRepoC folds before opening Test."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from statistics import mean
from time import monotonic
from typing import Literal

import optuna
from threadpoolctl import threadpool_limits

from src.benchmark.eurepoc import SOURCE_ID, partition, read_cases
from src.benchmark.runner import FAMILIES, code_hash
from src.data.catalog import DatasetCatalog
from src.data.models import content_hash
from src.inference.services import SocApi
from src.training.local import LocalSearch
from src.training.nested import run_nested
from src.training.partition import nested_folds
from src.training.runs import fingerprint
from src.utils.config import AnalyticsSettings
from src.utils.errors import AnalyticsError


class SamplerSearch(LocalSearch):
    """Keep the basic search space and replace only the sampler."""

    def __init__(self, *args, method: Literal["random", "tpe"], startup_trials: int, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.method = method
        self.startup_trials = startup_trials

    def sampler(self, fold: int) -> optuna.samplers.BaseSampler:
        seed = (self.seed + fold) % (2**32)
        if self.method == "random":
            return optuna.samplers.RandomSampler(seed=seed)
        return optuna.samplers.TPESampler(seed=seed, n_startup_trials=self.startup_trials)


def compare_folds(random: dict, tpe: dict, trials: int, startup_trials: int) -> dict:
    """Verify equal budgets, identical initial suggestions and common fold identities."""
    paired = []
    for baseline, tuned in zip(random["folds"], tpe["folds"], strict=True):
        for key in ("fold", "outer", "inner"):
            if baseline[key] != tuned[key]:
                raise AnalyticsError("La comparación de Optuna requiere los mismos pliegues para ambos muestreadores.")
        for row in (baseline, tuned):
            if len(row["trials"]) != trials or any(trial["state"] != "COMPLETE" for trial in row["trials"]):
                raise AnalyticsError("La comparación requiere el mismo número de ensayos completos en cada estudio.")
        initial_random, initial_tpe = baseline["trials"][:startup_trials], tuned["trials"][:startup_trials]
        if [trial["configuration"] for trial in initial_random] != [trial["configuration"] for trial in initial_tpe]:
            raise AnalyticsError("Optuna produjo propuestas de arranque distintas para las mismas semillas.")
        paired.append({"fold": baseline["fold"], "random_f1_macro": baseline["outer_score"],
                       "tpe_f1_macro": tuned["outer_score"], "delta_tpe_minus_random": tuned["outer_score"] - baseline["outer_score"],
                       "matched_startup_trials": startup_trials, "tpe_adaptive_trials": trials - startup_trials})
    return {"folds": paired, "mean_delta_tpe_minus_random": mean(row["delta_tpe_minus_random"] for row in paired),
            "random_validation_f1_macro": random["validation_selection"]["winner"]["score"],
            "tpe_validation_f1_macro": tpe["validation_selection"]["winner"]["score"]}


def run_sampler_comparison(settings: AnalyticsSettings, *, seed: int, trials: int, startup_trials: int,
                           min_groups: int = 20) -> tuple[dict, str]:
    """Run both samplers with common splits and leave Test out of evaluation and selection."""
    policy = settings.training
    if not 0 <= seed < 2**32 or not 1 <= startup_trials < trials <= policy.max_trials_per_fold or not 5 <= min_groups <= 1000:
        raise AnalyticsError("Usa una semilla válida, 5–1000 grupos mínimos y más ensayos que los de arranque de TPE.")
    started = monotonic()
    spec = DatasetCatalog(settings, SocApi(settings.api)).source(SOURCE_ID)
    cases, dataset = read_cases(settings.path(spec.path), spec.sha256, min_groups_per_class=min_groups)
    split, _ = partition(cases, policy, seed, dataset["source_sha256"])
    folds = nested_folds(split.development, policy, seed)
    request = {"benchmark": SOURCE_ID, "seed": seed, "trials_per_fold": trials, "tpe_startup_trials": startup_trials,
               "min_groups_per_class": min_groups, "models": list(FAMILIES), "local": policy.local.model_dump(mode="json"),
               "c_search_factor": policy.c_search_factor, "cpu_threads": policy.cpu_threads}
    created = datetime.now(timezone.utc)
    run_id = created.strftime("%Y%m%dT%H%M%S%fZ") + "_" + content_hash(request)[:12]
    target = settings.path(f"{settings.runs_dir}/benchmark/{SOURCE_ID}-samplers/{run_id}")
    target.mkdir(parents=True, exist_ok=False)
    families = {}
    with threadpool_limits(limits=policy.cpu_threads):
        for family in FAMILIES:
            methods = {}
            for method in ("random", "tpe"):
                folder = target / family / method
                folder.mkdir(parents=True)
                search = SamplerSearch(family, policy.local, policy, seed, split.labels, method=method, startup_trials=startup_trials)
                methods[method] = run_nested(split, folds, policy, search, trials, folder, {}, lambda _: None,
                                             lambda *_args, **_kwargs: None, lambda: None)
            families[family] = {**methods, "comparison": compare_folds(methods["random"], methods["tpe"], trials, startup_trials)}
    environment = fingerprint(settings)
    environment["benchmark_code_sha256"] = code_hash()
    result = {"schema_version": 1, "run_id": run_id, "request": request, "dataset": dataset, "partition": split.evidence(),
              "families": families, "test_evaluations": 0, "flow_calls": 0, "environment": environment,
              "elapsed_seconds": monotonic() - started,
              "scope": "Comparación descriptiva en los mismos pliegues de Desarrollo de EuRepoC; Validación independiente para elegir configuraciones."}
    result["content_sha256"] = content_hash(result)
    output = target / "result.json"
    temporary = output.with_suffix(".tmp")
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(output)
    return result, str(output)
