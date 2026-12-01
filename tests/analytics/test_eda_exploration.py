"""Verify descriptive EDA denominators on controlled, non-operational examples."""
from dataclasses import replace
import json

from src.data.dates import csv_date, reception_date, vcdb_date
from src.data.exploration import assisted_coverage, category_pairs, coverage_by_class, distinctive_terms, filter_audit, partition_overlaps, text_by_class, timeline
from src.data.models import Annotation, DataRecord, content_hash
from src.reports.data_presentation import eda_export
from src.reports.presentation import TableGuide


def example(key, **changes):
    record = DataRecord(key, "eurepoc", key, key, "Fuente", "real", "desarrollo", "público",
                        labels={"tipo_fuente": Annotation(("Phishing", "Malware"), "fuente_externa"),
                                "activo_fuente": Annotation(("Servidor",), "fuente_externa")})
    return replace(record, **changes)


def test_eda_counts_multilabel_pairs_groups_and_missing_annotations():
    records = (example("one"), example("two", partition="validacion"),
               example("three", labels={}))
    groups = {"one": "shared", "two": "shared", "three": "separate"}
    coverage = coverage_by_class(records, groups, "tipo_fuente")
    assert next(row for row in coverage if row["Clase"] == "Sin etiqueta")["Total en la cohorte"] == 2
    overlaps = partition_overlaps(records, groups)
    assert overlaps == [{"Partición A": "desarrollo", "Partición B": "validacion",
                         "Grupos A": 2, "Grupos B": 1, "Grupos compartidos": 1}]
    sample = category_pairs(records, "tipo_fuente", "activo_fuente", human_only=False)
    assert sample["real", "fuente_externa", "fuente_externa"] == {
        "counts": {("Phishing", "Servidor"): 2, ("Malware", "Servidor"): 2}, "valid": 2, "total": 3}
    assert not category_pairs(records, "tipo_fuente", "activo_fuente", human_only=True)


def test_eda_text_privacy_and_partial_dates_preserve_denominators():
    assert csv_date("31.01.2026") == "2026-01-31"
    assert csv_date("31.02.2026") is None
    assert vcdb_date({"year": 2026, "month": 0}) == "2026"
    assert vcdb_date({"year": 2026, "month": 2}) == "2026-02"
    assert reception_date("2026-02-01T04:59:00Z") == "2026-01-31"
    protected = "El reporte de las cuentas con acceso durante este incidente indica correo."
    first = example("one", description=protected, original_text_characters=len(protected) + 3,
                    text_changed_by_protection=True, dates={"inicio_incidente": "2026"})
    second = example("two", description="Reporte con malware documentado por el equipo.",
                     labels={"tipo_fuente": Annotation(("Malware",), "fuente_externa")},
                     dates={"inicio_incidente": "2026-02"})
    rows = text_by_class((first, second), "tipo_fuente")
    phishing = next(row for row in rows if row["Clase"] == "Phishing")
    assert phishing["Señal de español"] == phishing["Modificados al proteger"] == 1
    assert phishing["Mediana diferencia de caracteres"] == -3
    assert distinctive_terms((first, second), "tipo_fuente", "Phishing", ("correo",))[0]["Diferencia (puntos porcentuales)"] == 100
    series, coverage = timeline((first, second), "inicio_incidente", monthly=True)
    assert series == [{"Período": "2026-02", "Naturaleza": "Real", "Registros": 1}]
    assert coverage[0]["Solo año"] == coverage[0]["Mes conocido"] == 1
    annual, _ = timeline((first, second), "inicio_incidente", monthly=False)
    assert annual[0]["Registros"] == 2


def test_eda_filter_audit_keeps_aggregation_and_truncation_out_of_exclusions():
    rows, classes = filter_audit({"input_rows": 5, "cases": 2,
        "exclusions": {"columnas_inconsistentes": 1, "multietiqueta": 2, "descripcion_duplicada": 1, "titulo_recortado": 1},
        "label_occurrences_all_rows": {"Malware": 4, "Otro": 2}, "classes": {"Malware": 2}})
    assert sum(row["Registros"] for row in rows if row["Efecto"] == "Exclusión") == 3
    assert classes[-1]["Registros seleccionados"] == 0


def test_assisted_status_and_export_preserve_evidence_scope():
    reviewed = example("one", labels={"tipo": Annotation(("phishing",), "revision_asistida_ia", status="etiquetado"),
                                      "severidad": Annotation((), "revision_asistida_ia", status="insuficiente")})
    assert not reviewed.label("tipo").human_reference
    rows = assisted_coverage((reviewed,))
    assert sum(row["Con etiqueta"] for row in rows) == sum(row["Evidencia insuficiente"] for row in rows) == 1
    row, = coverage_by_class((reviewed,), {"one": "g"}, "severidad")
    assert (row["Procedencia"], row["Revisión"]) == ("Etiqueta asistida por IA", "insuficiente")
    context = {"filtros": {"naturaleza": "real"}, "fuentes": [{"id": "vcdb_assisted_review"}]}
    guide = TableGuide("Prueba", "Registros", "Lee la tabla", "Un caso", "Exploratorio")
    result = json.loads(eda_export(rows, guide, context))
    assert result.pop("content_sha256") == content_hash(result)
    assert result["filas"] == rows and result["filtros"] == context["filtros"]
