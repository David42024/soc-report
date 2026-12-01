"""External TF-IDF benchmark on EuRepoC 1.3.2 with its native incident taxonomy.

The benchmark reuses the Phase 2 protocol (grouped 70/15/15 quotas, nested 5x3
validation with Optuna, selection on Validation) and adds a single final measurement
on its own held-out Test split. It does not map EuRepoC classes to the SOC taxonomy and
does not touch the sealed SOC reserve or any cloud provider.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import csv
from hashlib import file_digest
from pathlib import Path
import re

import numpy as np
from sklearn.dummy import DummyClassifier

from src.data.models import content_hash
from src.evaluation.contracts import Observation
from src.evaluation.inference_stats import GroupBootstrap, _correctness_test
from src.evaluation.metrics import encode, summarize
from src.evaluation.settings import EvaluationSettings
from src.training.local import LocalSearch
from src.training.partition import Case, Partition, TestSeal, _allocate, split_identity
from src.training.settings import TrainingSettings
from src.utils.errors import DatasetError

SOURCE_ID = "eurepoc"
MISSING = {"not available", "unknown", "n/a", ""}
TITLE_LIMIT, DESCRIPTION_LIMIT = 120, 4000
WHITESPACE = re.compile(r"\s+")


def _normalized(text: str) -> str:
    return WHITESPACE.sub(" ", text).strip()


class _Groups:
    """Union-find over incident IDs that share an identical normalized description."""

    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, item: str) -> str:
        self.parent.setdefault(item, item)
        while self.parent[item] != item:
            self.parent[item] = self.parent[self.parent[item]]
            item = self.parent[item]
        return item

    def union(self, left: str, right: str) -> None:
        a, b = sorted((self.find(left), self.find(right)))
        self.parent[b] = a


def read_cases(path: Path, expected_sha256: str | None, *, min_groups_per_class: int,
               require_feasible: bool = True) -> tuple[tuple[Case, ...], dict]:
    """Read single-label incidents. Multi-label rows are counted and excluded, never relabeled."""
    with path.open("rb") as handle:
        digest = file_digest(handle, "sha256").hexdigest()
    if expected_sha256 and digest != expected_sha256:
        raise DatasetError("La huella de EuRepoC difiere de la fijada en config/datasets.yaml.")
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader)
        column = {name: index for index, name in reversed(list(enumerate(header)))}  # First of repeated names.
        input_rows = 0
        rows = []
        for row in reader:
            input_rows += 1
            if len(row) == len(header):
                rows.append(row)
    counts = Counter(total=len(rows), columnas_inconsistentes=input_rows - len(rows))
    groups, kept = _Groups(), []
    by_text: dict[str, str] = {}
    all_types = Counter()
    truncation_by_type = defaultdict(Counter)
    for row in rows:
        identifier = row[column["incident_id"]].strip()
        types = sorted({value.strip() for value in row[column["incident_type"]].split(";")} - {""})
        types = [value for value in types if value.casefold() not in MISSING]
        all_types.update(types)
        title = _normalized(row[column["name"]])
        description = _normalized(row[column["description"]])
        if not types:
            counts["sin_tipo"] += 1
            continue
        if len(types) > 1:
            counts["multietiqueta"] += 1
            continue
        if not identifier or len(title) < 5 or len(description) < 15:
            counts["texto_insuficiente"] += 1
            continue
        title_cut, description_cut = len(title) > TITLE_LIMIT, len(description) > DESCRIPTION_LIMIT
        counts["titulo_recortado"] += title_cut
        counts["descripcion_recortada"] += description_cut
        truncation_by_type[types[0]].update(titles=title_cut, descriptions=description_cut)
        text_key = content_hash(description.casefold())
        if text_key in by_text:
            groups.union(by_text[text_key], identifier)
            counts["descripcion_duplicada"] += 1
        else:
            by_text[text_key] = identifier
        groups.find(identifier)
        kept.append((identifier, title[:TITLE_LIMIT], description[:DESCRIPTION_LIMIT], types[0]))
    cases = tuple(Case(key=content_hash([SOURCE_ID, identifier]), group=content_hash([SOURCE_ID, groups.find(identifier)]),
                       title=title, description=description, label=label)
                  for identifier, title, description, label in kept)
    support = {label: len({case.group for case in cases if case.label == label}) for label in {c.label for c in cases}}
    dropped = sorted(label for label, size in support.items() if size < min_groups_per_class)
    before_support = len(cases)
    cases = tuple(case for case in cases if case.label not in dropped)
    counts["clase_soporte_insuficiente"] = before_support - len(cases)
    if require_feasible and len({case.label for case in cases}) < 2:
        raise DatasetError("EuRepoC no conserva dos clases con soporte suficiente tras los filtros.")
    summary = {
        "source_sha256": digest, "input_rows": input_rows, "rows": len(rows), "columns": len(header),
        "label_occurrences_all_rows": dict(sorted(all_types.items())),
        "truncation_by_type": {key: dict(counts) for key, counts in sorted(truncation_by_type.items())},
        "exclusions": {key: value for key, value in sorted(counts.items()) if key != "total" and value},
        "classes_dropped_for_support": dropped, "min_groups_per_class": min_groups_per_class,
        "cases": len(cases), "groups": len({case.group for case in cases}),
        "classes": dict(sorted(Counter(case.label for case in cases).items())),
        "rule": "Solo incidentes con un único incident_type distinto de 'Not available'. Título ≤120 y descripción ≤4000 caracteres.",
    }
    return cases, summary


def partition(cases: tuple[Case, ...], policy: TrainingSettings, seed: int, source_sha256: str) -> tuple[Partition, tuple[Case, ...]]:
    """Allocate whole groups with exact 70/15/15 quotas; return Test apart from the Partition."""
    ordered = tuple(sorted(cases, key=lambda case: case.key))
    if len({case.key for case in ordered}) != len(ordered):
        raise DatasetError("Hay identificadores repetidos en EuRepoC.")
    development, validation, test = _allocate(ordered, policy, seed, None)
    group_sets = [{case.group for case in part} for part in (development, validation, test)]
    if sum(map(len, group_sets)) != len(set.union(*group_sets)):
        raise DatasetError("Las particiones comparten grupos.")
    seal = TestSeal(content_hash([case.model_dump() for case in test]), dict(Counter(case.label for case in test)),
                    tuple(sorted(group_sets[2])), "benchmark_externo")  # type: ignore[arg-type]
    return Partition(development, validation, seal, "real", source_sha256, f"{SOURCE_ID}-1.3.2"), test


def _observations(cases: tuple[Case, ...], predicted: list[str]) -> tuple[Observation, ...]:
    return tuple(Observation(case.key, case.group, case.label, label) for case, label in zip(cases, predicted, strict=True))


def _metrics(rows: tuple[Observation, ...], labels: tuple[str, ...], policy: EvaluationSettings, seed: int) -> dict:
    encoded = encode(rows, labels, "tipo")
    point = summarize(encoded.matrix(), labels, encoded.columns, "tipo")
    bootstrap = GroupBootstrap(rows, policy, seed)
    intervals = {"reason": bootstrap.reason, "replicates": policy.bootstrap_replicates, "unit": "grupo",
                 "stratified": bootstrap.stratified}
    if bootstrap.reason is None:
        draws = {"f1_macro": [], "accuracy": [], "balanced_accuracy": []}
        for indices in bootstrap.draws():
            sample = summarize(encoded.matrix(indices), labels, encoded.columns, "tipo")["overall"]
            for name in draws:
                draws[name].append(sample[name])
        intervals.update({name: bootstrap.interval(values) for name, values in draws.items()})
    return {**point, "matrix": encoded.matrix().tolist(), "columns": list(encoded.columns), "intervals": intervals}


def final_test(partition_: Partition, test: tuple[Case, ...], winners: dict[str, dict], policy: TrainingSettings,
               evaluation: EvaluationSettings, seed: int) -> dict:
    """Measure each selected configuration exactly once on Test, plus two trivial baselines."""
    labels = partition_.labels
    development = partition_.development
    if {case.label for case in test} != set(labels):
        raise DatasetError("Prueba no cubre todas las clases de Desarrollo.")
    observations: dict[str, tuple[Observation, ...]] = {}
    for family, configuration in winners.items():
        search = LocalSearch(family, policy.local, policy, seed, labels)  # type: ignore[arg-type]
        estimator = search._fit(development, configuration)
        observations[family] = _observations(test, estimator.predict([case.text for case in test]).tolist())
    for name, strategy in (("baseline_mayoritaria", "most_frequent"), ("baseline_estratificada", "stratified")):
        dummy = DummyClassifier(strategy=strategy, random_state=seed)
        dummy.fit(np.zeros((len(development), 1)), [case.label for case in development])
        observations[name] = _observations(test, dummy.predict(np.zeros((len(test), 1))).tolist())
    results = {name: _metrics(rows, labels, evaluation, seed) for name, rows in observations.items()}
    families = list(winners)
    comparisons = {}
    for i, left in enumerate(families):
        for right in families[i + 1:]:
            comparisons[f"{left}_vs_{right}"] = _correctness_test(observations[left], observations[right], evaluation)
    return {"test": split_identity(test), "test_evaluations": len(winners), "labels": list(labels),
            "models": results, "paired": comparisons,
            "fit_partition": "Desarrollo", "note": "Cada configuración seleccionada en Validación se mide una sola vez en Prueba."}
