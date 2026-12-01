"""External EuRepoC benchmark: inclusion rules, grouped split and one final Test measurement."""
import csv
from hashlib import sha256

import pytest

from src.benchmark.eurepoc import final_test, partition, read_cases
from src.utils.errors import DatasetError

HEADER = ["incident_id", "name", "description", "incident_type", "initiator_country", "incident_type"]
VOCABULARY = {
    "Disruption": "Distributed denial of service attack disrupted public websites and online services for hours.",
    "Data theft": "Attackers exfiltrated personal records and stole confidential data from the ministry database.",
}


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(rows)
    return sha256(path.read_bytes()).hexdigest()


def fixture_rows(groups_per_class=24):
    rows = []
    for label, text in VOCABULARY.items():
        for index in range(groups_per_class):
            rows.append([f"{label[:4]}-{index}", f"Incident {label} {index}", f"{text} Case number {index}.", label, "X", "ignored"])
    return rows


def test_inclusion_rules_and_duplicate_grouping(tmp_path):
    rows = fixture_rows(3) + [
        ["multi-1", "Mixed incident", "A long description of a mixed incident with several types.", "Disruption;Data theft", "X", ""],
        ["none-1", "Unknown incident", "A long description of an incident without any known type.", "Not available", "X", ""],
        ["na-1", "Partly unknown", "A long description where one listed type is not available.", "Not available;Disruption", "X", ""],
        ["dup-1", "Copy of incident", VOCABULARY["Disruption"] + " Case number 0.", "Disruption", "X", ""],
        ["short", "Tiny", "Too short", "Disruption", "X", ""],
    ]
    path = tmp_path / "eurepoc.csv"
    digest = write_csv(path, rows)
    cases, summary = read_cases(path, digest, min_groups_per_class=1)
    assert summary["exclusions"]["multietiqueta"] == 1
    assert summary["exclusions"]["sin_tipo"] == 1
    assert summary["exclusions"]["texto_insuficiente"] == 1
    assert summary["exclusions"]["descripcion_duplicada"] == 1
    assert summary["cases"] == 8 and summary["groups"] == 7  # dup-1 joins Disr-0; na-1 keeps its only valid type.
    assert summary["classes"] == {"Data theft": 3, "Disruption": 5}
    with pytest.raises(DatasetError):
        read_cases(path, "0" * 64, min_groups_per_class=1)
    with pytest.raises(DatasetError):
        read_cases(path, digest, min_groups_per_class=10)


def test_grouped_split_and_single_final_measurement(tmp_path, settings):
    path = tmp_path / "eurepoc.csv"
    digest = write_csv(path, fixture_rows())
    cases, summary = read_cases(path, digest, min_groups_per_class=20)
    split, test = partition(cases, settings.training, 42, summary["source_sha256"])
    groups = [{case.group for case in part} for part in (split.development, split.validation, test)]
    assert not (groups[0] & groups[1] or groups[0] & groups[2] or groups[1] & groups[2])
    assert [len(split.development), len(split.validation), len(test)] == [34, 8, 6]
    again, test_again = partition(cases, settings.training, 42, summary["source_sha256"])
    assert again.evidence() == split.evidence() and test_again == test
    config = settings.training.local.model_dump(mode="json")
    result = final_test(split, test, {"tfidf_logreg": config, "tfidf_svm": config}, settings.training, settings.evaluation, 42)
    assert result["test_evaluations"] == 2 and result["test"]["rows"] == 6
    assert set(result["models"]) == {"tfidf_logreg", "tfidf_svm", "baseline_mayoritaria", "baseline_estratificada"}
    assert result["models"]["tfidf_logreg"]["overall"]["f1_macro"] == 1.0  # Separable fixture vocabulary.
    assert result["models"]["baseline_mayoritaria"]["overall"]["f1_macro"] < 1.0
    assert "tfidf_logreg_vs_tfidf_svm" in result["paired"]


def test_runner_writes_verified_reproducible_result(settings, api, monkeypatch, tmp_path):
    import yaml
    from src.benchmark import runner
    from src.utils.errors import AnalyticsError

    path = settings.path("eurepoc.csv")
    write_csv(path, fixture_rows())
    registry = {"version": 1, "datasets": [{"id": "eurepoc", "name": "EuRepoC", "kind": "csv", "path": "eurepoc.csv",
        "provenance": "Fixture", "labels": ["incident_type"], "preview_columns": ["incident_id"], "limitation": "Fixture"}]}
    settings.path(settings.registry_file).write_text(yaml.safe_dump(registry), encoding="utf-8")
    first = runner.run_benchmark(settings, seed=7, trials=1, figure=False)
    second = runner.run_benchmark(settings, seed=7, trials=1, figure=False)
    assert first["reproducibility"]["deterministic"]
    assert first["final"]["test_evaluations"] == 2 and first["flow_calls"] == 0
    assert first["final"]["models"] == second["final"]["models"] and first["partition"] == second["partition"]
    assert [row["run_id"] for row in runner.list_runs(settings)] == [second["run_id"], first["run_id"]]
    assert runner.read_run(settings, first["run_id"])["content_sha256"] == first["content_sha256"]
    stored = runner.directory(settings) / first["run_id"] / "result.json"
    stored.write_text(stored.read_text(encoding="utf-8").replace('"flow_calls": 0', '"flow_calls": 1'), encoding="utf-8")
    with pytest.raises(AnalyticsError):
        runner.read_run(settings, first["run_id"])
    assert [row["run_id"] for row in runner.list_runs(settings)] == [second["run_id"]]
    with pytest.raises(AnalyticsError):
        runner.read_run(settings, "../escape")
    assert runner._RUNNING.acquire(blocking=False)
    try:
        with pytest.raises(AnalyticsError, match="en curso"):
            runner.run_benchmark(settings, seed=7, trials=1, figure=False)
    finally:
        runner._RUNNING.release()
    assert runner.figure_png(second, settings).startswith(b"\x89PNG")


def test_sampler_comparison_reuses_initial_suggestions_and_excludes_test(settings, monkeypatch):
    import json
    from pathlib import Path

    import yaml

    from src.benchmark import runner, samplers
    from src.data.models import content_hash
    from src.utils.errors import AnalyticsError

    digest = write_csv(settings.path("eurepoc.csv"), fixture_rows())
    registry = {"version": 1, "datasets": [{"id": "eurepoc", "name": "EuRepoC", "kind": "csv", "path": "eurepoc.csv",
        "sha256": digest, "provenance": "Fixture", "labels": ["incident_type"], "preview_columns": ["incident_id"],
        "limitation": "Fixture"}]}
    settings.path(settings.registry_file).write_text(yaml.safe_dump(registry), encoding="utf-8")

    def forbidden(*_args, **_kwargs):
        pytest.fail("The sampler comparison must not evaluate Test")

    monkeypatch.setattr(runner, "final_test", forbidden)
    with pytest.raises(AnalyticsError):
        samplers.run_sampler_comparison(settings, seed=7, trials=2, startup_trials=2)
    result, path = samplers.run_sampler_comparison(settings, seed=7, trials=2, startup_trials=1)
    assert result["test_evaluations"] == result["flow_calls"] == 0
    for family in result["families"].values():
        assert len(family["comparison"]["folds"]) == 5
        assert all(row["matched_startup_trials"] == row["tpe_adaptive_trials"] == 1 for row in family["comparison"]["folds"])
    stored = json.loads(Path(path).read_text(encoding="utf-8"))
    assert stored.pop("content_sha256") == content_hash(stored)
