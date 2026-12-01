"""Verify one-pass use of Phase 2 artifacts and the real seal's trust boundaries."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from hashlib import sha256
import json
from types import SimpleNamespace
from uuid import UUID

import pytest
from sklearn.pipeline import Pipeline

from scripts.vcdb import REVISION
from src.data.catalog import DatasetCatalog
from src.data.manifest import ManifestStore
from src.data.models import SEVERITIES, TYPES, content_hash
from src.evaluation.contracts import Observation
from src.evaluation.dataset import final_selection, load_test
from src.evaluation.predictors import local_model
from src.evaluation.store import EvaluationStore
from src.evaluation.workspace import EvaluationWorkspace, technical_evaluation
from src.inference.services import SocApi
from src.training.jobs import technical_run
from src.training.partition import Case, Partition, TestSeal as Seal
from src.training.runs import JobSpec, RunStore
from src.utils.errors import AnalyticsError, DatasetError, ServiceError
from src.utils.privacy import load_policy


def test_reuses_final_artifacts_without_refitting_or_repeating_inference(settings, monkeypatch):
    spec = JobSpec(source="sintetico", target="tipo", seed=settings.seed, trials=1,
                   models=("tfidf_logreg", "tfidf_svm"), local=settings.training.local)
    phase2, trained = technical_run(settings, spec)
    assert trained["test_evaluations"] == 0
    store = RunStore(settings)
    chosen, record, _, partition = final_selection(store, phase2, "tfidf_logreg")
    assert chosen.configuration == trained["families"]["tfidf_logreg"]["validation_selection"]["winner"]["configuration"]
    original_model = chosen.model_path.read_bytes()
    dataset = load_test(settings, record, spec, partition)
    overlap = replace(partition, development=(*partition.development, dataset.cases[0]))
    with pytest.raises(DatasetError, match="solapamiento"):
        load_test(settings, record, spec, overlap)
    with pytest.raises(DatasetError, match="sello"):
        load_test(settings, record, spec, replace(partition, test=replace(partition.test, sha256="bad")))
    with pytest.raises(DatasetError, match="configuración final"):
        final_selection(store, phase2, "otro_modelo")

    def unexpected(*_args, **_kwargs):
        pytest.fail("El evaluador llamó una operación que ya había terminado.")

    monkeypatch.setattr(Pipeline, "fit", unexpected)
    reports, comparison = technical_evaluation(settings, phase2)
    assert all(report["rows"] == 24 and report["reference"] == "prueba_tecnica" for report in reports)
    assert {report["score_kind"] for report in reports} == {"probability", "margin"}
    assert all(report["uncertainty"]["reason"] for report in reports)
    assert not comparison["comparisons"][0]["correctness"]["p"]
    assert store.verified(phase2, "result.json") == trained
    monkeypatch.setattr("src.evaluation.workspace.local_predictions", unexpected)
    assert technical_evaluation(settings, phase2) == (reports, comparison)
    chosen.model_path.write_bytes(original_model + b"corrupt")
    with pytest.raises(DatasetError, match="huella"):
        local_model(chosen, dataset, settings)


def metadata(configuration: str = "final") -> dict:
    return {"dataset_sha256": "cohorte-controlada", "configuration_sha256": configuration, "source": "sintetico",
            "target": "tipo", "family": "tfidf_logreg", "phase2_run_id": "20261110T220000000000Z_000000000000"}


def test_ledger_reserves_exactly_once_under_concurrency_and_keeps_failures(settings):
    store = EvaluationStore(settings)
    authorizations = []

    def claim(_):
        try:
            return store.reserve(metadata(), authorizations.append)
        except AnalyticsError as error:
            assert "ya tienen una reserva" in str(error)
            return None

    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(claim, range(2)))
    assert len(authorizations) == 1
    identifier = authorizations[0]
    assert sorted(claim is None for claim in claims) == [False, True]
    store.failure(identifier, {"status": "fallida"})
    assert claim(None) is None and store.result(identifier)["status"] == "fallida"


def test_four_model_comparison_matches_phase2_selections_and_counts_both_attempts(settings):
    workspace = EvaluationWorkspace(settings, SocApi(settings.api))
    config = metadata()

    def archive(family, phase2, provider=None, matched_attempt=True):
        registered = {**config, "family": family, "source": "real", "configuration_sha256": family,
                      "phase2_result_sha256": phase2, "seal_sha256": "fixture-seal", "manifest_version": "fixture"}
        rows = (Observation("first", "g1", "phishing", "phishing", provider=provider,
                            attempt_outcome="ok" if provider else None),
                Observation("second", "g2", "malware", "malware", provider=provider,
                            attempt_outcome="ok" if provider and matched_attempt else None))
        identifier, _ = workspace.store.reserve(registered, lambda _: None)
        workspace.store.publish(identifier, {**registered, "classes": ["phishing", "malware"], "groups": 2,
                                "metrics": {"overall": {"accuracy": 1.0, "f1_macro": 1.0}, "coverage": 1.0},
                                "operations": {}, "score_kind": None, "predictions": [asdict(row) for row in rows]}, {})
        return identifier

    expected = {family: archive(family, "local-phase2") for family in ("tfidf_logreg", "tfidf_svm")}
    expected["langflow_groq"] = archive("langflow_groq", "cloud-phase2", "groq")
    pending = workspace._comparison(config["dataset_sha256"], "tipo", lambda _: None)
    assert pending["four_model_sets"] == []
    expected["langflow_gemini"] = archive("langflow_gemini", "cloud-phase2", "gemini", False)
    result = workspace._comparison(config["dataset_sha256"], "tipo", lambda _: None)
    assert result["four_model_sets"] == [{"models": expected, "both_provider_attempts": 1}]
    assert len(result["comparisons"]) == 6


def test_cloud_budget_is_checked_before_opening_the_seal(settings, monkeypatch):
    workspace = EvaluationWorkspace(settings, SocApi(settings.api))
    selected = SimpleNamespace(configuration={"prompt": "vigente", "threshold": .75})
    spec = SimpleNamespace(cloud=True, source="real")
    partition = SimpleNamespace(test=SimpleNamespace(counts={"phishing": 20}))
    monkeypatch.setattr("src.evaluation.workspace.final_selection", lambda *_: (selected, {}, spec, partition))
    monkeypatch.setattr("src.evaluation.workspace.load_test", lambda *_: pytest.fail("Se abrió Prueba sin presupuesto."))
    with pytest.raises(AnalyticsError, match="presupuesto nuevo autorizado"):
        workspace._evaluate("fixture", "langflow_gemini", lambda _: None,
                            verify_actor=lambda: None, budget="0", approved=True)


def test_errors_and_export_are_audited_and_role_restricted(data_workspace):
    source, token, _, state = data_workspace
    workspace = EvaluationWorkspace(source.settings, source.api)
    store = workspace.store
    identifier, _ = store.reserve(metadata(), lambda _: None)
    example = {"key": "masked-id", "truth": "malware", "predicted": "phishing", "provider": None, "review_reason": None}
    store.publish(identifier, {"predictions": [example], "status": "completa"},
                  {"masked-id": {"title": "Título protegido", "description": "Contacto [CORREO_1]"}})
    state["role"] = "gestor"
    assert "predictions" not in workspace.result(identifier, token)
    with pytest.raises(AnalyticsError, match="rol"):
        workspace.errors(identifier, token)
    with pytest.raises(AnalyticsError, match="rol"):
        workspace.inspect_error(identifier, "masked-id", token)
    state["role"] = "analista"
    assert workspace.errors(identifier, token) == [example]
    assert workspace.inspect_error(identifier, "masked-id", token)["title"] == "Título protegido"
    assert "Contacto" not in (store.directory / identifier / "result.json").read_text(encoding="utf-8")
    assert state["audit"][-1]["action"] == "inspeccionar_evaluacion"
    state["audit_ok"] = False
    with pytest.raises(ServiceError):
        workspace.inspect_error(identifier, "masked-id", token)


@pytest.fixture
def reviewed_seal(settings):
    """Build a short contract fixture without modifying the registered originals."""
    sample_path = settings.path(settings.data.sealed_holdout_file)
    sample_path.parent.mkdir(parents=True)
    grouped, cases, indexed = {}, [], []
    for i in range(10):
        kind = "malware" if i < 5 else "phishing"
        source = str(UUID(int=i + 1))
        url = f"https://example.test/notice-{i}"
        case = {"source_id": source, "source_url": url, "group": f"grupo-{i}", "source_stage": "initial_public_report",
                "titulo": "Comunicado de un incidente", "descripcion": f"El equipo publicó la observación número {i} tras la revisión.",
                "tipo": kind, "severidad": "media", "redaction_reviewed": True,
                "reviews": [{"reviewer": "equipo uno", "tipo": kind}, {"reviewer": "equipo dos", "tipo": kind}]}
        cases.append(case)
        indexed.append({"source_id": source, "source_urls": [url], "suggested_partition": "holdout_candidate"})
        grouped[content_hash(["vcdb_holdout_preparation", ("id", source, 1)])] = content_hash(["holdout-group", i])

    def dump(path, body):
        path.parent.mkdir(exist_ok=True, parents=True)
        data = json.dumps(body, ensure_ascii=False).encode()
        path.write_bytes(data)
        return sha256(data).hexdigest()

    catalog = DatasetCatalog(settings, SocApi(settings.api))
    index = settings.path(catalog.source("vcdb_index").path)
    dump(index, {"candidates": indexed})
    dump(settings.path(catalog.source("vcdb_pilot").path), {"cases": []})
    dump(settings.path(settings.data.prior_pilot_exclusions_file), {"source_ids": []})
    development = tuple(Case(key=content_hash(["dev", kind]), group=content_hash(["train", kind]), label=kind,
                         title="Anotación de desarrollo", description=f"La muestra de desarrollo contiene la clase {kind}.")
                        for kind in ("malware", "phishing"))

    def bind(sample=cases, grouping=grouped, *, target="tipo", version=1):
        document = {"revision": REVISION, "stage": "holdout", "sampling": "Muestra del contrato en pruebas aisladas.", "cases": sample}
        held = {"reviewed_cases": len(sample), "type_review_verified": True, "preparation_pending": 0,
                "test_ready_by_target": {target: True}}
        train = development
        counts = {"malware": 5, "phishing": 5}
        if version == 2:
            from scripts.vcdb import ReviewedSet

            document.update(review_schema_version=2, packet_sha256="a" * 64, rubric_sha256="b" * 64)
            reviewed = ReviewedSet.model_validate(document)
            held.update(review_schema_version=version, review_status_by_target=reviewed.statuses_by_target(),
                        reviewed_counts_by_target=reviewed.counts_by_target())
            counts = reviewed.counts_by_target()[target]
            train = tuple(row.model_copy(update={"label": label}) for row, label in zip(development, sorted(counts), strict=True))
        seal = dump(sample_path, document)
        stat = sample_path.stat()
        group_map = {**grouping, **{case.key: case.group for case in train}}
        reserved = sorted(set(grouping.values()))
        manifest = ManifestStore(settings).save({"phase": 1, "taxonomy": {"tipo": list(TYPES), "severidad": list(SEVERITIES)},
            "config": {"sealed_holdout_file": settings.data.sealed_holdout_file}, "privacy_policy_sha256": load_policy().digest,
            "sources": [{"id": "vcdb_index", "sha256": sha256(index.read_bytes()).hexdigest()}],
            "groups": {"by_record": group_map, "reserved": reserved},
            "holdout": {"artifact_stat": {"mtime_ns": stat.st_mtime_ns, "bytes": stat.st_size}, "artifact_sha256": seal, **held}}, lambda _: None)
        part = Partition(train, (), Seal(seal, counts, tuple(reserved), "reserva_revisada"),
                         "real", manifest["content_sha256"], manifest["run_id"])
        spec = JobSpec(source="real", target=target, seed=settings.seed, trials=1, models=("tfidf_logreg",),
                       local=settings.training.local, manifest_version=manifest["run_id"])
        return spec, part

    return sample_path, index, bind, cases, grouped


def test_real_reader_verifies_human_references_and_hashes(settings, reviewed_seal):
    path, index, bind, _, _ = reviewed_seal
    spec, partition = bind()
    data = load_test(settings, {}, spec, partition)
    assert len(data.cases) == 10 and data.source == "real" and not data.strata
    assert {row.group for row in data.cases} == set(partition.test.groups)
    with pytest.raises(DatasetError, match="referencias verificables"):
        load_test(settings, {}, spec.model_copy(update={"target": "severidad"}), partition)
    index.write_bytes(index.read_bytes() + b" ")
    with pytest.raises(DatasetError, match="no pudieron verificarse"):
        load_test(settings, {}, spec, partition)
    path.unlink()
    with pytest.raises(AnalyticsError, match="sello de Prueba"):
        load_test(settings, {}, spec, partition)


def test_real_reader_rejects_unreviewed_and_insufficient_groups(settings, reviewed_seal):
    _, _, bind, cases, grouped = reviewed_seal
    broken = [{**cases[0], "reviews": cases[0]["reviews"][:1]}, *cases[1:]]
    spec, partition = bind(broken)
    with pytest.raises(DatasetError, match="no pudieron verificarse"):
        load_test(settings, {}, spec, partition)
    first, second, *_ = grouped
    spec, partition = bind(grouping={**grouped, first: grouped[second]})
    with pytest.raises(DatasetError, match="grupos independientes suficientes"):
        load_test(settings, {}, spec, partition)


@pytest.mark.parametrize(("target", "classes", "omitted"), [
    ("severidad", ("critica", "media"), "insuficiente"),
    ("activo_afectado", ("correo", "servidor compartido"), "ausente"),
])
def test_real_reader_accepts_versioned_target_and_accounts_for_missing_labels(settings, reviewed_seal, target, classes, omitted):
    _, index, bind, legacy, groups = reviewed_seal

    source = str(UUID(int=11))
    extra = {**legacy[-1], "source_id": source, "source_url": "https://example.test/notice-10", "group": "grupo-10",
             "descripcion": "El informe adicional carece de activo y contexto para valorar el impacto."}
    indexed = json.loads(index.read_text(encoding="utf-8"))
    indexed["candidates"].append({"source_id": source, "source_urls": [extra["source_url"]], "suggested_partition": "holdout_candidate"})
    index.write_text(json.dumps(indexed), encoding="utf-8")
    key = content_hash(["vcdb_holdout_preparation", ("id", source, 1)])
    reserved = {**groups, key: content_hash(["holdout-group", 10])}

    def decision(value):
        return {"status": "etiquetado", "value": value, "quote": "Comunicado de un incidente", "note": "Criterio documentado."}

    sample = []
    for i, row in enumerate((*legacy, extra)):
        severity = "critica" if i < 5 else "media" if i < 10 else None
        asset = "correo" if i < 5 else "servidor compartido" if i < 10 else None
        fields = {"tipo": decision(row["tipo"]),
                  "severidad": decision(severity) if severity else {"status": "insuficiente", "note": "Falta contexto sobre el impacto."},
                  "activo_afectado": decision(asset) if asset else {"status": "ausente", "note": "No se menciona un activo."}}
        reviews = [{"reviewer": reviewer, "reviewed_at": "2026-11-24T13:00:00Z", "tipo": row["tipo"], "fields": fields}
                   for reviewer in ("equipo uno", "equipo dos")]
        sample.append({**row, "severidad": severity, "activo_afectado": asset, "reviews": reviews})
    spec, partition = bind(sample, reserved, target=target, version=2)
    result = load_test(settings, {}, spec, partition)
    assert result.classes == classes and len(result.cases) == 10
    assert len(partition.test.groups) == 11 and key not in {row.key for row in result.cases}
    assert result.reference_status == {"etiquetado": 10, omitted: 1}
