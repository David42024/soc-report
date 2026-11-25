"""Cohort, textual and temporal EDA on the inventory's protected records."""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from itertools import combinations, product
from statistics import median

from src.data.models import DataRecord, LABEL_NAMES, PROVENANCE_NAMES, TARGETS
from src.data.quality import normalized_words
from src.data.statistics import NATURE_NAMES, numeric_summary, term_frequencies

ES_MARKERS = frozenset("el del los las una para por con entre como durante este esta hasta cuando desde tras sobre sus hay".split())
EN_MARKERS = frozenset("the and was were with from that their this these which after during into have has they are for of".split())


def coverage_by_class(records: tuple[DataRecord, ...], groups: Mapping[str, str], field: str) -> list[dict]:
    cohorts = Counter()
    counts = Counter()
    linked = defaultdict(set)
    for record in records:
        cohort = (record.source_id, record.nature, record.partition)
        cohorts[cohort] += 1
        label = record.label(field)
        state = label.provenance
        for value in label.values or ("Sin etiqueta",):
            cell = (*cohort, value, state, label.status or record.review_state)
            counts[cell] += 1
            linked[cell].add(groups[record.key])
    return [{"Fuente": source, "Naturaleza": NATURE_NAMES[nature], "Partición": partition,
             "Clase": value, "Procedencia": PROVENANCE_NAMES.get(origin, origin), "Revisión": review_state,
             "Registros": n, "Grupos": len(linked[source, nature, partition, value, origin, review_state]),
             "Total en la cohorte": cohorts[source, nature, partition],
             "% de la cohorte": round(100 * n / cohorts[source, nature, partition], 2)}
            for (source, nature, partition, value, origin, review_state), n in sorted(counts.items())]


def assisted_coverage(records: tuple[DataRecord, ...]) -> list[dict]:
    """Count each assisted decision once, including explicit missing outcomes."""
    counts = defaultdict(Counter)
    for record in records:
        for field in TARGETS:
            label = record.label(field)
            if label.provenance == "revision_asistida_ia":
                counts[record.partition, field][label.status] += 1
    return [{"Partición": partition, "Variable": LABEL_NAMES[field], "Total": sum(states.values()),
             "Con etiqueta": states["etiquetado"], "Ambiguos": states["ambiguo"],
             "Evidencia insuficiente": states["insuficiente"], "Ausentes": states["ausente"], "Protegidos": states["protegido"]}
            for (partition, field), states in sorted(counts.items())]


def partition_overlaps(records: tuple[DataRecord, ...], groups: Mapping[str, str]) -> list[dict]:
    partitions = defaultdict(set)
    for record in records:
        if record.partition not in ("sin_asignar", "demo", "simulada"):
            partitions[record.partition].add(groups[record.key])
    return [{"Partición A": a, "Partición B": b, "Grupos A": len(partitions[a]), "Grupos B": len(partitions[b]),
             "Grupos compartidos": len(partitions[a] & partitions[b])}
            for a, b in combinations(sorted(partitions), 2)]


def filter_audit(summary: dict) -> tuple[list[dict], list[dict]]:
    counts = summary["exclusions"]
    steps = [
        ("Archivo de origen", "Entrada", summary["input_rows"]),
        ("Filas con estructura incompleta", "Exclusión", counts.get("columnas_inconsistentes", 0)),
        ("Sin tipo", "Exclusión", counts.get("sin_tipo", 0)),
        ("Multietiqueta", "Exclusión", counts.get("multietiqueta", 0)),
        ("Identificador o texto insuficiente", "Exclusión", counts.get("texto_insuficiente", 0)),
        ("Clase con soporte de grupos insuficiente", "Exclusión", counts.get("clase_soporte_insuficiente", 0)),
        ("Registros seleccionados", "Salida", summary["cases"]),
        ("Descripciones iguales detectadas", "Agrupación", counts.get("descripcion_duplicada", 0)),
        ("Títulos que exceden el límite del benchmark", "Recorte", counts.get("titulo_recortado", 0)),
        ("Descripciones que exceden el límite del benchmark", "Recorte", counts.get("descripcion_recortada", 0)),
    ]
    initial, final = summary["label_occurrences_all_rows"], summary["classes"]
    truncation = summary.get("truncation_by_type", {})
    return ([{"Paso": label, "Efecto": action, "Registros": n} for label, action, n in steps],
            [{"Tipo original": label, "Registros iniciales con etiqueta": initial.get(label, 0),
              "Registros seleccionados": final.get(label, 0),
              "Títulos recortados antes del mínimo de grupos": truncation.get(label, {}).get("titles", 0),
              "Descripciones recortadas antes del mínimo de grupos": truncation.get(label, {}).get("descriptions", 0)}
             for label in sorted(initial.keys() | final.keys())])


def _category(record: DataRecord, field: str) -> tuple[tuple[str, ...], str]:
    label = record.label(field)
    if label.values:
        return label.values, label.provenance
    value = record.categories.get(field)
    return ((value,), "fuente_externa") if value else ((), "sin_etiqueta")


def category_pairs(records: tuple[DataRecord, ...], left: str, right: str, *, human_only: bool) -> dict:
    strata = defaultdict(Counter)
    coverage = Counter()
    totals = Counter()
    for record in records:
        totals[record.nature] += 1
        if human_only and not (record.label(left).human_reference and record.label(right).human_reference):
            continue
        first, from_first = _category(record, left)
        second, from_second = _category(record, right)
        if first and second:
            stratum = (record.nature, from_first, from_second)
            coverage[stratum] += 1
            strata[stratum].update(product(set(first), set(second)))
    return {key: {"counts": dict(pairs), "valid": coverage[key], "total": totals[key[0]]}
            for key, pairs in sorted(strata.items())}


def intensity_by_type(records: tuple[DataRecord, ...], field: str) -> list[dict]:
    values = defaultdict(list)
    totals = Counter()
    for record in records:
        for category in record.label("tipo_fuente").values:
            totals[category] += 1
            if field in record.numbers:
                values[category].append(record.numbers[field])
    return [{"Tipo original": category, **numeric_summary(values[category], n, "puntos")}
            for category, n in sorted(totals.items())]


def _language_signal(words: list[str]) -> str:
    counts = Counter(words)
    spanish = sum(counts[word] for word in ES_MARKERS)
    english = sum(counts[word] for word in EN_MARKERS)
    stronger, weaker = max(spanish, english), min(spanish, english)
    if stronger < 5 or stronger < 2 * weaker:
        return "Indeterminada"
    return "Español" if spanish > english else "Inglés"


def text_by_class(records: tuple[DataRecord, ...], field: str) -> list[dict]:
    buckets = defaultdict(list)
    for record in records:
        label = record.label(field)
        for category in label.values or ("Sin etiqueta",):
            buckets[record.nature, label.provenance, category].append(record)
    rows = []
    for (nature, provenance, category), cases in sorted(buckets.items()):
        texts = [record for record in cases if record.description]
        tokens = [normalized_words(record.description) for record in texts]
        languages = Counter(_language_signal(words) for words in tokens)
        comparable = [record for record in texts if record.original_text_characters is not None]
        rows.append({"Naturaleza": NATURE_NAMES[nature], "Procedencia": PROVENANCE_NAMES.get(provenance, provenance),
                     "Clase": category, "Registros": len(cases), "Con texto protegido": len(texts),
                     "Mediana caracteres protegidos": median(len(record.description) for record in texts) if texts else None,
                     "Mediana palabras protegidas": median(map(len, tokens)) if tokens else None,
                     "Textos comparables con su original": len(comparable),
                     "Modificados al proteger": sum(record.text_changed_by_protection is True for record in comparable),
                     "Mediana diferencia de caracteres": median(
                         len(record.description) - record.original_text_characters for record in comparable) if comparable else None,
                     "Texto fuera del límite de lectura": sum("texto_fuera_de_limite" in record.issues for record in cases),
                     "Señal de español": languages["Español"], "Señal de inglés": languages["Inglés"],
                     "Señal indeterminada": languages["Indeterminada"]})
    return rows


def distinctive_terms(records: tuple[DataRecord, ...], field: str, category: str, vocabulary: tuple[str, ...]) -> list[dict]:
    selected = tuple(record for record in records if category in record.label(field).values)
    other = tuple(record for record in records if category not in record.label(field).values)
    inside, n_inside = term_frequencies(selected, vocabulary)
    outside, n_outside = term_frequencies(other, vocabulary)
    if not n_inside or not n_outside:
        return []
    counts = {row["Término"]: row["Documentos (registros)"] for row in outside}
    rows = []
    for row in inside:
        term, n = row["Término"], row["Documentos (registros)"]
        rate = 100 * n / n_inside
        other_rate = 100 * counts.get(term, 0) / n_outside
        rows.append({"Término": term, "Documentos de la clase": n, "Total de la clase": n_inside,
                     "Total otras clases": n_outside, "% en la clase": rate, "% en otras clases": other_rate,
                     "Diferencia (puntos porcentuales)": rate - other_rate})
    return sorted(rows, key=lambda row: (-row["Diferencia (puntos porcentuales)"], row["Término"]))


def timeline(records: tuple[DataRecord, ...], field: str, *, monthly: bool) -> tuple[list[dict], list[dict]]:
    buckets = Counter()
    totals = defaultdict(Counter)
    precision = {4: "Solo año", 7: "Mes conocido", 10: "Día conocido"}
    length = 7 if monthly else 4
    for record in records:
        nature = NATURE_NAMES[record.nature]
        value = record.dates.get(field, "")
        totals[nature][precision.get(len(value), "Sin fecha")] += 1
        if len(value) >= length:
            buckets[value[:length], nature] += 1
    return ([{"Período": period, "Naturaleza": nature, "Registros": n}
             for (period, nature), n in sorted(buckets.items())],
            [{"Naturaleza": nature, **{name: counts[name] for name in (*precision.values(), "Sin fecha")}}
             for nature, counts in sorted(totals.items())])
