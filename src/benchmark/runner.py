"""Run, store and read the EuRepoC benchmark for the CLI and Streamlit."""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import file_digest
import json
from pathlib import Path
import re
from threading import Lock
from time import monotonic

import optuna
from pydantic import SecretStr
from threadpoolctl import threadpool_limits

from src.benchmark.eurepoc import SOURCE_ID, final_test, partition, read_cases
from src.data.catalog import DatasetCatalog
from src.data.models import content_hash
from src.inference.services import SocApi
from src.training.local import LocalSearch
from src.training.nested import run_nested
from src.training.partition import nested_folds
from src.training.runs import fingerprint
from src.utils.config import AnalyticsSettings
from src.utils.errors import AnalyticsError

FAMILIES = ("tfidf_logreg", "tfidf_svm")
FIGURE = "benchmark-eurepoc.png"
RUN_ID = re.compile(r"^\d{8}T\d{12}Z_[0-9a-f]{12}$")
LABELS_ES = {"Data theft": "Robo de datos", "Data theft & Doxing": "Robo de datos y doxing", "Disruption": "Disrupción",
             "Hijacking with Misuse": "Secuestro con uso indebido", "Hijacking without Misuse": "Secuestro sin uso indebido",
             "Ransomware": "Ransomware"}
_RUNNING = Lock()


def directory(settings: AnalyticsSettings) -> Path:
    return settings.path(f"{settings.runs_dir}/benchmark/{SOURCE_ID}")


CODE_ROOT = Path(__file__).resolve().parents[2]


def code_hash(root: Path = CODE_ROOT) -> str:
    """Hash the benchmark code that is actually running, wherever the run directory lives."""
    files = sorted((root / "src/benchmark").glob("*.py")) + [root / "scripts/soc_benchmark_eurepoc.py"]
    digests = {}
    for path in (item for item in files if item.is_file()):
        with path.open("rb") as handle:
            digests[path.relative_to(root).as_posix()] = file_digest(handle, "sha256").hexdigest()
    return content_hash(digests)


def run_benchmark(settings: AnalyticsSettings, *, seed: int, trials: int, min_groups: int = 20, figure: bool = True,
                  authorize=None) -> dict:
    """Execute the full protocol once; refuse a concurrent run in this process."""
    policy = settings.training
    if not 0 <= seed < 2**32 or not 1 <= trials <= policy.max_trials_per_fold or not 5 <= min_groups <= 1000:
        raise AnalyticsError("Semilla, trials o grupos mínimos fuera de los límites configurados.")
    if not _RUNNING.acquire(blocking=False):
        raise AnalyticsError("Ya hay un benchmark EuRepoC en curso. Espera a que termine.")
    try:
        started = monotonic()
        spec = DatasetCatalog(settings, SocApi(settings.api)).source(SOURCE_ID)
        cases, dataset = read_cases(settings.path(spec.path), spec.sha256, min_groups_per_class=min_groups)
        split, test = partition(cases, policy, seed, dataset["source_sha256"])
        folds = nested_folds(split.development, policy, seed)
        request = {"benchmark": SOURCE_ID, "seed": seed, "trials": trials, "models": list(FAMILIES),
                   "min_groups_per_class": min_groups, "local": policy.local.model_dump(mode="json")}
        created = datetime.now(timezone.utc)
        run_id = created.strftime("%Y%m%dT%H%M%S%fZ") + "_" + content_hash(request)[:12]
        if authorize:
            authorize(run_id)
        target = directory(settings) / run_id
        target.mkdir(parents=True, exist_ok=False)
        events = []
        optuna.logging.set_verbosity(optuna.logging.ERROR)
        families, checkpoint = {}, {}
        with threadpool_limits(limits=policy.cpu_threads):
            for family in FAMILIES:
                search = LocalSearch(family, policy.local, policy, seed, split.labels)
                families[family] = run_nested(split, folds, policy, search, trials, target, checkpoint,
                                              lambda _payload: None, lambda name, **_values: events.append(name),
                                              lambda: None, seed=seed)
            winners = {family: data["validation_selection"]["winner"]["configuration"] for family, data in families.items()}
            final = final_test(split, test, winners, policy, settings.evaluation, seed)
        environment = fingerprint(settings)
        environment["benchmark_code_sha256"] = code_hash()
        result = {
            "phase": "benchmark_externo", "schema_version": 1, "run_id": run_id, "created_at": created.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(), "request": request, "policy": policy.model_dump(mode="json"),
            "environment": environment, "dataset": dataset, "partition": split.evidence(), "families": families,
            "final": final, "elapsed_seconds": monotonic() - started, "flow_calls": 0, "events": len(events),
            "reproducibility": {"deterministic": True, "reasons": [],
                                "conditions": "Misma semilla, trials, CSV fijado, código y versiones de software."},
            "scope": "Benchmark externo con taxonomía EuRepoC; no mide el triaje SOC ni usa la reserva sellada.",
        }
        result["content_sha256"] = content_hash(result)
        (target / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        if figure:
            (target / FIGURE).write_bytes(figure_png(result, settings))
        return result
    finally:
        _RUNNING.release()


def list_runs(settings: AnalyticsSettings) -> list[dict]:
    """Summaries of verified runs, newest first."""
    rows = []
    base = directory(settings)
    for path in sorted(base.glob("*/result.json"), reverse=True) if base.is_dir() else []:
        try:
            result = read_run(settings, path.parent.name)
        except AnalyticsError:
            continue
        rows.append({"run_id": result["run_id"], "seed": result["request"]["seed"], "trials": result["request"]["trials"],
                     **{f"f1_{family}": result["final"]["models"][family]["overall"]["f1_macro"] for family in FAMILIES}})
    return rows


def read_run(settings: AnalyticsSettings, run_id: str) -> dict:
    if not RUN_ID.fullmatch(run_id):
        raise AnalyticsError("Selecciona una corrida de benchmark válida.")
    path = directory(settings) / run_id / "result.json"
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if content_hash({k: v for k, v in result.items() if k != "content_sha256"}) != result["content_sha256"]:
            raise ValueError
        return result
    except (OSError, ValueError, KeyError, TypeError):
        raise AnalyticsError("El resultado del benchmark no está disponible o su huella no coincide.") from None


def figure_png(result: dict, settings: AnalyticsSettings) -> bytes:
    from matplotlib import rc_context
    from matplotlib.figure import Figure
    from src.reports.figures import export_png, figure_style

    labels = result["final"]["labels"]
    names = [LABELS_ES.get(label, label) for label in labels]
    with rc_context(figure_style(settings.figures)):
        figure = Figure(figsize=(settings.reporting.figure_width_inches, settings.reporting.figure_height_inches * 2.1))
        axes = figure.subplots(2, 2)
        for column, family in enumerate(FAMILIES):
            folds = result["families"][family]["folds"]
            ax = axes[0][column]
            ax.plot([row["fold"] for row in folds], [row["outer_score"] for row in folds], marker="o")
            ax.axhline(result["families"][family]["summary"]["mean"], linestyle="--", linewidth=1, color="#000000")
            ax.set_ylim(0, 1)
            ax.set_xticks(range(1, len(folds) + 1))
            ax.set_xlabel("Fold externo")
            ax.set_ylabel("F1 macro")
            ax.set_title("Regresión logística" if family == "tfidf_logreg" else "SVM lineal", fontsize=settings.figures.font_size)
            size = len(labels)
            rows = [row[:size] for row in result["final"]["models"][family]["matrix"][:size]]
            totals = [max(1, sum(row)) for row in rows]
            normalized = [[value / totals[i] for value in row] for i, row in enumerate(rows)]
            ax = axes[1][column]
            ax.imshow(normalized, cmap="Blues", vmin=0, vmax=1)
            for i in range(size):
                for j in range(size):
                    ax.text(j, i, rows[i][j], ha="center", va="center", fontsize=7,
                            color="#FFFFFF" if normalized[i][j] > .6 else "#000000")
            ax.set_xticks(range(size), names, rotation=45, ha="right", fontsize=7)
            ax.set_yticks(range(size), names if column == 0 else [""] * size, fontsize=7)
            ax.set_xlabel("Predicción (Prueba)")
            if column == 0:
                ax.set_ylabel("Referencia EuRepoC")
        figure.tight_layout()
    return export_png(figure, settings.figures)


class BenchmarkWorkspace:
    """Authorize and audit benchmark operations through the existing SOC API."""

    def __init__(self, settings: AnalyticsSettings, api: SocApi) -> None:
        self.settings, self.api = settings, api

    def _actor(self, token: SecretStr, permission: str):
        actor = self.api.me(token)
        if not actor.can(permission):
            raise AnalyticsError("Tu rol no permite esta operación experimental.")
        return actor

    def list(self, token: SecretStr) -> list[dict]:
        self._actor(token, "read")
        self.api.audit_event(token, "consultar_experimentos")
        return list_runs(self.settings)

    def read(self, token: SecretStr, run_id: str) -> dict:
        self._actor(token, "read")
        result = read_run(self.settings, run_id)
        self.api.audit_event(token, "consultar_experimentos", run_id=run_id)
        return result

    def start(self, token: SecretStr, seed: int, trials: int) -> dict:
        self._actor(token, "write")
        return run_benchmark(self.settings, seed=seed, trials=trials, authorize=lambda run_id: self.api.audit_event(
            token, "autorizar_experimento", run_id=run_id, outcome="iniciado"))
