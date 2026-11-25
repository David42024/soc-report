"""Verify AI-assisted VCDB decisions and replay an archived pilot offline."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import perf_counter

from scripts.vcdb import FieldDecision
from scripts.vcdb_review import source_key
from src.data.models import SEVERITIES, TARGETS, content_hash, normalize_reference
from src.evaluation.contracts import Observation
from src.evaluation.metrics import encode, summarize
from src.inference.experimental import Prediction, severity_thresholds
from src.training.local import pipeline
from src.utils.config import load_config
from src.utils.errors import AnalyticsError


def verified(payload: dict) -> dict:
    digest = content_hash({key: value for key, value in payload.items() if key != "content_sha256"})
    if payload.get("content_sha256") != digest or payload.get("schema_version") != 1:
        raise AnalyticsError("Cambió la huella o versión de un archivo de revisión.")
    return payload


def validate_decisions(packet: dict, submission: dict) -> dict:
    """Check all fields and literal evidence without creating a human review artifact."""
    verified(packet)
    if submission["provenance"] != "revision_asistida_ia" or submission["packet_sha256"] != packet["content_sha256"]:
        raise AnalyticsError("El borrador debe identificar su procedencia de IA y el paquete exacto.")
    texts = {item["case"]: item for item in packet["cases"]}
    if len(texts) != len(packet["cases"]) or texts.keys() != submission["decisions"].keys():
        raise AnalyticsError("Las decisiones deben cubrir todos los casos del paquete, sin repeticiones.")
    decisions = {}
    for case_id, item in texts.items():
        fields = submission["decisions"][case_id]
        if item["stage"] not in ("desarrollo", "piloto_archivado") or set(fields) != set(TARGETS):
            raise AnalyticsError("La revisión requiere los tres campos en cohortes abiertas.")
        decisions[case_id] = {}
        for field, payload in fields.items():
            try:
                result = FieldDecision.model_validate(payload)
                result.validate_for(field, "", item["text"])
                if field == "activo_afectado" and result.value is not None and result.value.casefold() not in result.quote.casefold():
                    raise ValueError
            except (TypeError, ValueError) as error:
                raise AnalyticsError(f"Revisa etiqueta y evidencia literal en {case_id}, campo {field}.") from error
            decisions[case_id][field] = result.model_dump()
    return decisions


def assisted_result(packet: dict, submission: dict, snapshot_bytes: bytes, campaign_bytes: bytes,
                    thresholds: tuple[float, ...]) -> dict:
    decisions = validate_decisions(packet, submission)
    snapshot = verified(json.loads(snapshot_bytes))
    if (sha256(snapshot_bytes).hexdigest() != packet["inputs"]["piloto-nativo-registros-verificados.json"]
            or sha256(campaign_bytes).hexdigest() != snapshot["source_archive_sha256"]):
        raise AnalyticsError("La revisión y las predicciones archivadas tienen huellas incompatibles.")
    campaign = json.loads(campaign_bytes)
    archive = {content_hash(["vcdb-pilot-native-03", source_id]): row for source_id, row in campaign["cases"].items()}
    saved = {row["case_sha256"]: row for row in snapshot["observations"]}
    summaries = {}
    references, predictions, assets = [], [], []
    for row in packet["cases"]:
        stage, answers = row["stage"], decisions[row["case"]]
        summary = summaries.setdefault(stage, {field: Counter() for field in TARGETS})
        for field, decision in answers.items():
            summary[field][decision["status"]] += 1
        if stage != "piloto_archivado":
            continue
        key = row["source_key_sha256"]
        previous, original = archive[key], saved[key]
        if row["text"] != original["protected_report"] or previous["provider"] != original["provider"]:
            raise AnalyticsError("Cambió el texto protegido o proveedor del caso archivado.")
        prediction = original["prediction"]
        if reference := answers["severidad"]["value"]:
            reason = previous["review_reason"]
            references.append(reference)
            predictions.append(Prediction(prediction["severidad"], prediction["confianza"], original["provider"],
                                          review=None if reason == "confianza_baja" else reason))
        if asset := answers["activo_afectado"]["value"]:
            assets.append(normalize_reference("activo_afectado", asset) ==
                          normalize_reference("activo_afectado", prediction["activo_afectado"]))
    result = {"schema_version": 1, "created_at": datetime.now(timezone.utc).isoformat(),
              "provenance": "revision_asistida_ia", "reference_scope": "exploratoria_fuera_de_prueba",
              "packet_sha256": packet["content_sha256"], "campaign_sha256": snapshot["source_archive_sha256"],
              "cases": len(decisions), "human_reviews": 0, "external_requests": 0,
              "status_by_cohort": {stage: {field: dict(counts) for field, counts in fields.items()}
                                   for stage, fields in summaries.items()},
              "severity_by_cohort": {stage: dict(Counter(decisions[row["case"]]["severidad"]["value"]
                                    for row in packet["cases"] if row["stage"] == stage
                                    and decisions[row["case"]]["severidad"]["value"])) for stage in summaries},
              "pilot": {"references_severity": dict(Counter(references)), "provider": "groq",
                        "thresholds": severity_thresholds(references, predictions, SEVERITIES, thresholds) if references else [],
                        "asset_exact": {"matches": sum(assets), "denominator": len(assets),
                                        "scope": "coincidencia textual con el borrador del analista IA"}},
              "reviewed_cases": decisions}
    return {**result, "content_sha256": content_hash(result)}


def compare_archived_pilot(packet: dict, result: dict, index_bytes: bytes, campaign_bytes: bytes) -> dict:
    """Compare the same archived reports using fixed baselines and their original type reference."""
    if (sha256(index_bytes).hexdigest() != packet["inputs"]["preview.json"]
            or sha256(campaign_bytes).hexdigest() != result["campaign_sha256"]):
        raise AnalyticsError("Cambió el índice o el archivo de resultados del piloto.")
    index = {content_hash(row["source_id"]): row for row in json.loads(index_bytes)["candidates"]}
    previous = json.loads(campaign_bytes)
    pilot = {content_hash(["vcdb-pilot-native-03", key]): row for key, row in previous["cases"].items()}
    reviews = result["reviewed_cases"]
    development = [row for row in packet["cases"] if row["stage"] == "desarrollo" and reviews[row["case"]]["tipo"]["value"]]
    evaluation = [row for row in packet["cases"] if row["stage"] == "piloto_archivado"]
    train_sources = {row["source_key_sha256"] for row in development}
    test_sources = {content_hash(row["source_id"]) for row in pilot.values()}
    train_urls = {source_key(url) for key in train_sources for url in index[key]["source_urls"]}
    pilot_urls = {source_key(url) for key in test_sources for url in index[key]["source_urls"]}
    if train_sources & test_sources or train_urls & pilot_urls:
        raise AnalyticsError("El desarrollo exploratorio comparte registros o referencias con el piloto.")
    truth = [pilot[row["source_key_sha256"]]["reference_type"] for row in evaluation]
    labels = [reviews[row["case"]]["tipo"]["value"] for row in development]
    if len(set(labels)) < 2 or not evaluation:
        raise AnalyticsError("Los casos disponibles no aportan soporte para la comparación exploratoria.")
    classes = tuple(sorted(set(truth)))
    settings = load_config()
    output = {}
    for family in ("tfidf_logreg", "tfidf_svm"):
        model = pipeline(family, settings.training.local, settings.seed)
        start = perf_counter()
        model.fit([row["text"] for row in development], labels)
        fit_seconds = perf_counter() - start
        start = perf_counter()
        predicted = list(map(str, model.predict([row["text"] for row in evaluation])))
        output[family] = {"raw": predicted, "fit_seconds": fit_seconds, "predict_seconds": perf_counter() - start}
    output["groq_archivado"] = {"raw": [pilot[row["source_key_sha256"]]["prediction"] for row in evaluation],
                               "fit_seconds": None, "predict_seconds": None}
    for item in output.values():
        rows = tuple(Observation(row["case"], row["source_key_sha256"], reference, predicted)
                     for row, reference, predicted in zip(evaluation, truth, item.pop("raw"), strict=True))
        matrix = encode(rows, classes, "tipo")
        item["metrics"] = summarize(matrix.matrix(), classes, matrix.columns, "tipo")["overall"]
        item["correct"] = sum(row.correct for row in rows)
        item["predictions"] = [{"case": row.key, "reference": row.truth, "prediction": row.predicted} for row in rows]
    return {"schema_version": 1, "source": "VCDB", "scope": "comparacion_exploratoria_del_piloto_archivado",
            "development_provenance": "revision_asistida_ia", "reference": "tipo, un revisor por reporte histórico",
            "unavailable_family": "gemini", "external_requests": 0, "sealed_test_evaluations": 0,
            "configuration": settings.training.local.model_dump(mode="json"), "seed": settings.seed,
            "training_cases": len(development), "training_types": dict(Counter(labels)), "evaluation_cases": len(evaluation),
            "evaluation_types": dict(Counter(truth)), "input_scope": "mismos reportes, captura exacta al proveedor no disponible",
            "type_label_scope": "predicciones originales antes de aplicar el umbral", "models": output}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("packet", "decisions", "pilot-snapshot", "pilot-results", "output"):
        parser.add_argument("--" + flag, required=True, type=Path)
    parser.add_argument("--vcdb-index", type=Path, help="Agregar la comparación exploratoria local con el piloto archivado.")
    options = parser.parse_args()
    try:
        packet = json.loads(options.packet.read_bytes())
        raw_campaign = options.pilot_results.read_bytes()
        result = assisted_result(packet, json.loads(options.decisions.read_bytes()),
                                 options.pilot_snapshot.read_bytes(), raw_campaign,
                                 load_config().training.cloud.thresholds)
        if options.vcdb_index:
            result.pop("content_sha256")
            result["type_comparison"] = compare_archived_pilot(packet, result, options.vcdb_index.read_bytes(), raw_campaign)
            result["content_sha256"] = content_hash(result)
        with options.output.open("x", encoding="utf-8") as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2)
        print(f"Decisiones asistidas verificadas en {result['cases']} casos.")
        print(options.output)
    except AnalyticsError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (TypeError, ValueError, KeyError, OSError):
        print("No se pudieron validar los archivos de revisión.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
