"""Tables and reading guides for the EuRepoC benchmark, independent of Streamlit."""
from __future__ import annotations

from src.benchmark.runner import FAMILIES, LABELS_ES
from src.reports.presentation import TableGuide
from src.training.local import FAMILY_NAMES

BASELINES = {"baseline_mayoritaria": "Línea base · clase mayoritaria", "baseline_estratificada": "Línea base · estratificada"}


def _ci(metrics: dict, name: str) -> str:
    interval = metrics["intervals"].get(name) or {}
    values = interval.get("ci95")
    return f"[{values[0]:.3f}, {values[1]:.3f}]" if values else "—"


def runs_table(rows: list[dict]) -> tuple[list[dict], TableGuide]:
    data = [{"Corrida": row["run_id"], "Semilla": row["seed"], "Trials por fold (n)": row["trials"],
             "F1 macro Prueba · regresión logística": round(row["f1_tfidf_logreg"], 4),
             "F1 macro Prueba · SVM lineal": round(row["f1_tfidf_svm"], 4)} for row in rows]
    distinct = {(row["f1_tfidf_logreg"], row["f1_tfidf_svm"]) for row in rows if row["seed"] == (rows[0]["seed"] if rows else None)}
    return data, TableGuide(
        "Corridas del benchmark EuRepoC", "F1 macro en escala 0–1; trials por fold externo y modelo.",
        "Cada fila es una ejecución completa con su huella verificada. Dos filas con la misma semilla y trials deberían coincidir.",
        f"Se registran {len(rows)} corridas." + (" Las corridas con la semilla más reciente producen el mismo F1." if len(distinct) == 1 and rows else ""),
        "Solo se listan resultados cuyo content_sha256 coincide con su contenido.")


def results_table(result: dict) -> tuple[list[dict], TableGuide]:
    final = result["final"]["models"]
    rows = []
    for name in (*FAMILIES, *BASELINES):
        metrics = final[name]
        summary = result["families"][name]["summary"] if name in FAMILIES else None
        rows.append({
            "Modelo": FAMILY_NAMES.get(name, BASELINES.get(name, name)),
            "F1 macro 5 folds (media ± DE)": f"{summary['mean']:.3f} ± {summary['sample_sd']:.3f}" if summary else "—",
            "F1 macro Prueba": round(metrics["overall"]["f1_macro"], 4), "IC 95 % F1 (bootstrap por grupo)": _ci(metrics, "f1_macro"),
            "Exactitud Prueba": round(metrics["overall"]["accuracy"], 4), "IC 95 % exactitud": _ci(metrics, "accuracy"),
            "Kappa": round(metrics["overall"]["kappa"] or 0.0, 4), "MCC": round(metrics["overall"]["mcc"], 4),
        })
    best = max(FAMILIES, key=lambda family: final[family]["overall"]["f1_macro"])
    paired = next(iter(result["final"]["paired"].values()), None)
    test = paired["test"] + (f", p = {paired['p']:.3f}" if paired and paired["p"] is not None else f": {paired['reason']}") if paired else "sin contraste"
    return rows, TableGuide(
        "Benchmark externo EuRepoC · Prueba independiente", "Métricas en escala 0–1. Prueba contiene el 15 % de los grupos, medido una sola vez por modelo.",
        "Los folds resumen la validación anidada 5×3 en Desarrollo. Prueba mide la configuración elegida en Validación, entrenada solo con Desarrollo. "
        "Las líneas base fijan el mínimo que cualquier modelo útil debe superar.",
        f"{FAMILY_NAMES[best]} obtiene F1 macro {final[best]['overall']['f1_macro']:.3f} en Prueba. Contraste entre modelos: {test}.",
        "Taxonomía nativa de EuRepoC (incidentes geopolíticos en inglés, descritos a posteriori). No mide el triaje SOC ni usa la reserva sellada. "
        "Solo incluye incidentes de un único tipo.")


def classes_table(result: dict) -> tuple[list[dict], TableGuide]:
    by_family = {family: {row["label"]: row for row in result["final"]["models"][family]["by_class"]} for family in FAMILIES}
    labels = result["final"]["labels"]
    split = {row["label"]: row["counts"] for row in result["partition"]["by_label"]}
    rows = [{"Clase EuRepoC": label, "Clase (es)": LABELS_ES.get(label, label),
             "Desarrollo / Validación / Prueba (n)": " / ".join(map(str, split[label])),
             "F1 Prueba · regresión logística": round(by_family["tfidf_logreg"][label]["f1"], 3),
             "F1 Prueba · SVM lineal": round(by_family["tfidf_svm"][label]["f1"], 3)} for label in labels]
    weakest = min(labels, key=lambda label: by_family["tfidf_logreg"][label]["f1"])
    dataset = result["dataset"]
    return rows, TableGuide(
        "Clases, cuotas y F1 por clase", "Casos por partición en conteos; F1 en escala 0–1.",
        "Las cuotas 70/15/15 se calculan por clase con grupos completos. El F1 por clase procede de la única medición en Prueba.",
        f"La clase más difícil es {LABELS_ES.get(weakest, weakest)}. Se excluyeron {dataset['exclusions'].get('multietiqueta', 0)} incidentes multietiqueta "
        f"y {dataset['exclusions'].get('sin_tipo', 0)} sin tipo.",
        "Las clases ausentes como etiqueta única (por ejemplo, Ransomware) quedan fuera de la tarea. Los grupos unen solo descripciones idénticas.")
