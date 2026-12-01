"""Controlled checks for independent, staged review and adjudication."""
from copy import deepcopy
from hashlib import sha256
import json

import pytest

from src.data.models import content_hash
from src.explainability.evidence import text_hash
from src.explainability.review import (
    COORDINATION_FILE, FIRST_FILE, JUDGMENTS, SECOND_FILE, ReviewPacket, read_review, summarize_review,
)
from src.utils.errors import AnalyticsError


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def make_packet(directory):
    text = "Aviso de la prueba técnica."
    case = {"caso": "test-01", "texto_sha256": text_hash(text)}
    common = {"schema_version": 1, "fuente": "prueba técnica", "particion": "validacion",
              "fuente_sha256": "fixture", "casos_n": 1}
    first = {**common, "etapa": 1, "analista_id": None, "finalizado_utc": None, "tipos_posibles": ["phishing"],
             "casos": [{**case, "texto_protegido": text, "tipo_propuesto": None, "fragmentos_del_analista": [], "comentario": None}]}
    second = {**common, "etapa": 2, "analista_id": None, "finalizado_utc": None, "etapa_1_guardada_sha256": None,
              "juicios_de_apoyo": list(JUDGMENTS), "casos": [{**case, "alternativas": [
                  {"opcion": "b", "tipo_predicho": "phishing", "comentario": None, "ayuda_a_localizar_evidencia": None,
                   "fragmentos": [{"inicio": 0, "fin": 5, "cita": "Aviso", "campo": "tipo", "juicio_de_apoyo": None}]}]}]}
    coordination = {**common, "casos": [{"caso": "test-01", "opciones_modelo": {"b": "modelo_tecnico"}}]}
    for name, value in ((FIRST_FILE, first), (SECOND_FILE, second), (COORDINATION_FILE, coordination)):
        write(directory / name, {**value, "content_sha256": content_hash(value)})
    return ReviewPacket.load(directory)


def analyst_copy(packet, directory, reviewer, verdict):
    directory.mkdir()
    first, second = deepcopy(packet.first), deepcopy(packet.second)
    first.update(analista_id=reviewer, finalizado_utc="2026-11-23T13:00:00Z")
    first["casos"][0].update(tipo_propuesto="phishing", fragmentos_del_analista=[{"inicio": 0, "fin": 5, "cita": "Aviso"}])
    write(directory / FIRST_FILE, first)
    second.update(analista_id=reviewer, finalizado_utc="2026-11-23T13:30:00Z",
                  etapa_1_guardada_sha256=sha256((directory / FIRST_FILE).read_bytes()).hexdigest())
    alternative = second["casos"][0]["alternativas"][0]
    alternative["ayuda_a_localizar_evidencia"] = True
    alternative["fragmentos"][0]["juicio_de_apoyo"] = verdict
    write(directory / SECOND_FILE, second)


def test_blind_reviews_validate_stage_binding_and_record_adjudication(tmp_path):
    packet = make_packet(tmp_path)
    analyst_copy(packet, tmp_path / "first", "Analista A", "sustenta")
    analyst_copy(packet, tmp_path / "second", "Analista B", "contradice")
    first = read_review(packet, tmp_path / "first")
    second = read_review(packet, tmp_path / "second")
    with pytest.raises(AnalyticsError, match="analistas distintos"):
        summarize_review(packet, first, first, {})
    result = summarize_review(packet, first, second, {})
    unit = "test-01/b/cita_tipo/1"
    assert result["estado"] == "pendiente_de_adjudicacion" and list(result["pendientes"]) == [unit]
    assert result["acuerdo_por_modelo_o_proveedor"]["modelo_tecnico"]["cita_tipo"]["n"] == 1
    assert result["acuerdo"]["cita_tipo"]["kappa_cohen"] == 0.
    assert result["acuerdo"]["tipo"]["kappa_cohen"] is None
    adjudication = {unit: {"adjudicador": " Analista A ", "decision": "insuficiente", "finalizado_utc": "2026-11-23T14:00:00Z"}}
    with pytest.raises(AnalyticsError, match="tercer analista"):
        summarize_review(packet, first, second, adjudication)
    adjudication[unit]["adjudicador"] = "Analista C"
    sealed = summarize_review(packet, first, second, adjudication)
    assert sealed["estado"] == "cerrado" and sealed["decisiones_resueltas"][unit] == "insuficiente"
    stage1 = tmp_path / "first" / FIRST_FILE
    stage1.write_bytes(stage1.read_bytes() + b"\n")
    with pytest.raises(AnalyticsError, match="primera ya finalizada"):
        read_review(packet, tmp_path / "first")
    stage2 = tmp_path / "second" / SECOND_FILE
    changed = json.loads(stage2.read_bytes())
    changed["casos"][0]["alternativas"][0]["fragmentos"][0]["cita"] = "Texto alterado"
    write(stage2, changed)
    with pytest.raises(AnalyticsError, match="cambió datos fijados"):
        read_review(packet, tmp_path / "second")
