"""Guard label provenance and literal evidence for assisted review artifacts."""
from copy import deepcopy

import pytest

from scripts.soc_assisted_review import validate_decisions
from src.data.models import content_hash
from src.utils.errors import AnalyticsError


def test_assisted_decisions_require_open_cohort_and_literal_quote():
    packet = {"schema_version": 1, "cases": [{"case": "test-1", "stage": "desarrollo",
                                             "text": "Un correo falso puso en riesgo una cuenta."}]}
    packet["content_sha256"] = content_hash(packet)
    submission = {"provenance": "revision_asistida_ia", "packet_sha256": packet["content_sha256"],
                  "decisions": {"test-1": {
                      "tipo": {"status": "etiquetado", "value": "phishing", "quote": "correo falso", "note": "La evidencia es literal."},
                      "severidad": {"status": "insuficiente", "note": "El impacto sigue abierto."},
                      "activo_afectado": {"status": "etiquetado", "value": "cuenta", "quote": "una cuenta", "note": "Activo indicado en el texto."}}}}
    assert validate_decisions(packet, submission)["test-1"]["tipo"]["value"] == "phishing"
    tampered = deepcopy(submission)
    tampered["decisions"]["test-1"]["activo_afectado"]["quote"] = "un servidor"
    with pytest.raises(AnalyticsError, match="evidencia literal"):
        validate_decisions(packet, tampered)
    packet["cases"][0]["stage"] = "holdout"
    packet["content_sha256"] = content_hash({key: value for key, value in packet.items() if key != "content_sha256"})
    submission["packet_sha256"] = packet["content_sha256"]
    with pytest.raises(AnalyticsError, match="cohortes abiertas"):
        validate_decisions(packet, submission)
