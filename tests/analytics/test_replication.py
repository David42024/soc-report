"""Pinned source fingerprints and replication tooling."""
from hashlib import sha256
import json

import pytest
import yaml

from scripts.export_replication import _pseudonymize
from scripts.verify_replication import VOLATILE, differences
from src.data.catalog import DatasetCatalog, DatasetSpec
from src.data.sources import _source
from src.utils.config import PROJECT_ROOT
from src.utils.errors import ConfigurationError, DatasetError

BASE = {"name": "Fuente", "provenance": "Fixture", "labels": ["tipo"], "preview_columns": ["id"], "limitation": "Fixture"}


def write_registry(settings, entries):
    settings.path(settings.registry_file).write_text(yaml.safe_dump({"version": 1, "datasets": entries}), encoding="utf-8")


def test_registry_pin_schema(settings, api):
    write_registry(settings, [{**BASE, "id": "a", "kind": "csv", "path": "a.csv", "sha256": "XYZ"}])
    with pytest.raises(ConfigurationError):
        DatasetCatalog(settings, api)
    with pytest.raises(ValueError):
        DatasetSpec(**BASE, id="api", kind="api_reports", sha256="0" * 64)


def test_verify_pins_reports_each_state(settings, api):
    content = b"id,tipo\n1,phishing\n"
    for name in ("ok.csv", "bad.csv", "free.csv"):
        settings.path(name).write_bytes(content)
    digest = sha256(content).hexdigest()
    write_registry(settings, [
        {**BASE, "id": "ok", "kind": "csv", "path": "ok.csv", "sha256": digest},
        {**BASE, "id": "bad", "kind": "csv", "path": "bad.csv", "sha256": "0" * 64},
        {**BASE, "id": "free", "kind": "csv", "path": "free.csv"},
        {**BASE, "id": "gone", "kind": "csv", "path": "gone.csv", "sha256": digest},
        {**BASE, "id": "api", "kind": "api_reports"},
    ])
    status = {item["id"]: item["status"] for item in DatasetCatalog(settings, api).verify_pins()}
    assert status == {"ok": "coincide", "bad": "difiere", "free": "sin fijar", "gone": "ausente"}


def test_pinned_mismatch_blocks_the_source():
    spec = DatasetSpec(**BASE, id="a", kind="csv", path="a.csv", sha256="0" * 64)
    with pytest.raises(DatasetError):
        _source(spec, sha256="1" * 64)
    assert _source(spec, sha256="0" * 64).status == "disponible"
    assert _source(spec, status="ausente").status == "ausente"  # Unavailable sources carry no digest.


def test_repository_registry_pins_static_sources():
    registry = yaml.safe_load((PROJECT_ROOT / "config/datasets.yaml").read_text(encoding="utf-8"))
    pinned = {entry["id"] for entry in registry["datasets"] if entry.get("sha256")}
    assert {"vcdb_original", "vcdb_pilot", "eurepoc", "article_simulation"} <= pinned


def test_differences_ignore_only_volatile_fields():
    a = {"run_id": "x", "f1": 0.9, "folds": [{"seconds": 1.0, "c": 1.0}], "created_at": "t1"}
    b = {"run_id": "y", "f1": 0.9, "folds": [{"seconds": 2.0, "c": 1.0}], "created_at": "t2"}
    assert [p for p in differences(a, b) if not VOLATILE.search(p)] == []
    b["folds"][0]["c"] = 2.0
    b["extra"] = 1
    assert sorted(p for p in differences(a, b) if not VOLATILE.search(p)) == ["/extra", "/folds[0]/c"]


def test_export_pseudonymizes_account_owner():
    record = json.loads(_pseudonymize(json.dumps({"owner": "0ed20a88-802f", "seed": 42}).encode()))
    assert record["owner"].startswith("cuenta-") and "0ed20a88" not in record["owner"]
    assert record["owner_pseudonymized"] is True and record["seed"] == 42
    cli = json.loads(_pseudonymize(json.dumps({"owner": "prueba_tecnica_cli"}).encode()))
    assert cli == {"owner": "prueba_tecnica_cli"}


def test_run_reproducibility_flags_parallel_timeout_and_cloud():
    from types import SimpleNamespace
    from src.training.jobs import reproducibility

    folds = {"tfidf_logreg": {"folds": [{"fold": 1, "trials": [1, 2, 3]}, {"fold": 2, "trials": [1, 2, 3]}]}}
    serial = SimpleNamespace(cloud=None, optimization=SimpleNamespace(parallel_trials=1), trials=3)
    assert reproducibility(serial, folds) == {"deterministic": True, "reasons": [], "conditions": reproducibility(serial, folds)["conditions"]}
    basic = SimpleNamespace(cloud=None, optimization=None, trials=3)
    assert reproducibility(basic, folds)["deterministic"]
    parallel = SimpleNamespace(cloud=None, optimization=SimpleNamespace(parallel_trials=2), trials=3)
    assert "simultáneos" in reproducibility(parallel, folds)["reasons"][0]
    truncated = {"tfidf_svm": {"folds": [{"fold": 1, "trials": [1, 2, 3]}, {"fold": 2, "trials": [1]}]}}
    status = reproducibility(serial, truncated)
    assert not status["deterministic"] and "tfidf_svm fold 2 (1/3)" in status["reasons"][0]
    cloud = SimpleNamespace(cloud=object(), optimization=None, trials=3)
    assert "LLM" in reproducibility(cloud, folds)["reasons"][0]


def test_technical_run_records_reproducibility(settings):
    from src.training.jobs import technical_run
    from src.training.runs import JobSpec

    spec = JobSpec(source="sintetico", target="tipo", seed=42, trials=1, models=("tfidf_logreg",), local=settings.training.local)
    _, result = technical_run(settings, spec)
    assert result["reproducibility"]["deterministic"] is True
