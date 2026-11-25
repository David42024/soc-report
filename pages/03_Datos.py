"""Streamlit presentation for the authenticated data workspace."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict
from functools import partial
import json
from typing import Callable

import streamlit as st

from src.benchmark.eurepoc import partition as benchmark_partition, read_cases as benchmark_cases
from src.data.dates import DATE_FIELDS
from src.data.exploration import (
    assisted_coverage, category_pairs, coverage_by_class, distinctive_terms, filter_audit, intensity_by_type, partition_overlaps, text_by_class, timeline,
)
from src.data.manifest import holdout_status
from src.data.demo import HISTORY_VERSION, HISTORY_YEAR, SOURCE_ID, demo_summary, is_demo
from src.data.models import DataRecord, DataSource, LABEL_NAMES, PROVENANCE_NAMES, SEVERITIES, TARGETS, TYPES, content_hash
from src.data.quality import quality_checks
from src.data.statistics import (
    NATURE_NAMES, NUMERIC_NAMES, RecordFilters, cohort_sizes, coverage, frequencies, label_fields, numeric_summary,
    numerical_values, page_slice, select_records, term_frequencies,
)
from src.data.workspace import DataView, DataWorkspace
from src.reports.data_presentation import (
    category_plot, coverage_comparison, coverage_plot, cross_heatmap, eda_export, histogram, inventory_rows, length_comparison, missing_plot, record_rows, term_plot,
)
from src.reports.figures import export_png
from src.reports.presentation import TableGuide
from src.utils.errors import DatasetError
from src.utils.streamlit_runtime import get_runtime, poll_task, render_guide, render_table, require_session, start_task

runtime = get_runtime()
st.title("Datos del SOC")
session = require_session(runtime)
if session is None:
    st.stop()

workspace = DataWorkspace(runtime.catalog)
config = runtime.settings.data
figures = runtime.settings.figures
token = session.token


def start(key: str, operation: Callable) -> None:
    start_task(runtime, key, operation)
    st.rerun()


def chart(figure_and_guide, key: str) -> None:
    figure, guide = figure_and_guide
    st.pyplot(figure, width="stretch", clear_figure=False)
    render_guide(guide)
    st.download_button("Descargar PNG a 600 DPI", data=partial(export_png, figure, figures),
                       file_name=key + ".png", mime="image/png", key="data_png_" + key, on_click="ignore")


def eda_context(sources, records: tuple[DataRecord, ...], filters: RecordFilters | None = None) -> dict:
    selection = asdict(filters) if filters else {}
    search = selection.pop("search", "").casefold().split()
    if search:
        selection["busqueda_sha256"] = content_hash(search)
    return {"fuentes": [{"id": source.id, "nombre": source.name, "origen": source.provenance,
                         "revision": source.revision, "sha256": source.sha256, "fuente_validada": source.verified_snapshot}
                        for source in sources],
            "filtros": selection, "registros_en_seleccion": len(records),
            "seleccion_sha256": content_hash([(r.key, r.base_sha256, r.revision_sha256) for r in records])}


def eda_table(rows: list[dict], guide: TableGuide, key: str, context: dict) -> None:
    render_table(rows, guide)
    if rows:
        st.download_button("Descargar tabla JSON", data=partial(eda_export, rows, guide, context),
                           file_name=key + ".json", mime="application/json", key="data_json_" + key, on_click="ignore")


def catalog_view(view: DataView) -> None:
    sources = view.inventory.sources
    rows = inventory_rows(sources)
    available = sum(source.sha256 is not None for source in sources)
    render_table(rows, TableGuide("Inventario de fuentes del SOC", "Filas y columnas se muestran como conteos.",
        "Fuente validada indica que el archivo coincide con su SHA-256 registrado. La cobertura indica la procedencia de las etiquetas.",
        f"{available} de {len(sources)} fuentes tienen una huella y lectura observadas.",
        "Una representación original y un índice pueden contener el mismo incidente. FastAPI entrega hasta 100 reportes recientes."))
    objective = st.selectbox("Objetivo de la comparación", TARGETS, format_func=LABEL_NAMES.get, key="data_catalog_target")
    rows = coverage_comparison(sources, objective)
    total = sum(row["Total (registros)"] for row in rows)
    human = sum(row["Referencia humana (registros)"] for row in rows)
    render_table(rows, TableGuide("Etiquetas disponibles y referencias por fuente", "Cada porcentaje usa el total de la fuente.",
        "Compara la cobertura observada, las referencias humanas registradas y las etiquetas asistidas por IA.",
        f"{human} de {total} filas del inventario aportan una referencia humana para el objetivo seleccionado.",
        "Los totales suman representaciones de incidentes. Una predicción, sugerencia o simulación conserva su propia procedencia."))
    if total:
        chart(coverage_plot(rows, objective, figures), "cobertura")
    series = [(source.name + (" · " + label if nature != "real" else ""), values)
              for source in sources for nature, label in NATURE_NAMES.items()
              if (values := numerical_values(tuple(record for record in source.records if record.nature == nature), "text_characters"))]
    if len(series) > 1:
        chart(length_comparison(series, figures), "longitud_por_fuente")
    with st.expander("Procedencia, esquema y huella"):
        by_id = {item.id: item for item in sources}
        source_id = st.selectbox("Detalle de la fuente", list(by_id), format_func=lambda key: by_id[key].name, key="data_catalog_detail")
        source = by_id[source_id]
        st.write(source.provenance)
        st.text(source.location)
        st.caption(source.limitation)
        if source.sha256:
            st.code(source.sha256, language=None)
            st.caption("SHA-256 · " + source.hash_scope)
        st.text(", ".join(source.columns))
        for note in source.notes:
            st.caption(note)


def optional_select(label: str, choices, key: str, format_value=str):
    return st.selectbox(label, [None, *choices], format_func=lambda value: "Todas" if value is None else format_value(value),
                        key=key)


def show_history(view: DataView, record: DataRecord) -> None:
    if st.button("Consultar historial", key="data_history_button", disabled="data_history" in st.session_state):
        st.session_state["data_history_key"] = record.key
        start("data_history", partial(workspace.history, view, record.key, token))
    if st.session_state.get("data_history_key") != record.key or "data_history_result" not in st.session_state:
        return
    history = st.session_state["data_history_result"]
    rows = [{"Versión": item.version, "Revisor": item.author, "Fecha (UTC)": item.created_at,
             "Campos": ", ".join(item.changes), "Huella": item.sha256, "Operación auditada": item.run_id}
            for item in history]
    render_table(rows, TableGuide("Historial de revisiones del registro", "Una fila por versión. Las fechas se expresan en UTC.",
        "Relaciona el identificador de la operación con la bitácora del SOC y consulta los campos guardados.",
        f"Se muestran {len(history)} revisiones. La versión aplicada al original consultado es {record.applied_version}.",
        f"La vista incluye hasta {config.max_history_entries} versiones recientes. Las correcciones guardan únicamente campos editados y protegidos."))
    if history:
        version = st.selectbox("Ver cambios de la versión", history, format_func=lambda item: str(item.version),
                               key="data_history_version_" + record.key)
        st.text(json.dumps(version.changes, ensure_ascii=False, indent=2))


def edit_record(view: DataView, record: DataRecord) -> None:
    if not session.user.can("review"):
        st.caption("Tu rol tiene acceso de lectura.")
        return
    def single(field: str):
        values = record.label(field).values
        return values[0] if len(values) == 1 else None
    defaults = {"titulo": record.title, "descripcion": record.description, "tipo": single("tipo"),
        "severidad": single("severidad"), "activo_afectado": single("activo_afectado"), "fuente": record.source_label,
        "origen": record.origin, "grupo": record.group, "observaciones": record.notes}
    with st.expander("Editar metadatos"):
        with st.form(f"data_edit_{record.key}_{record.version}"):
            title = st.text_input("Título", defaults["titulo"] or "", max_chars=500)
            description = st.text_area("Descripción protegida", defaults["descripcion"] or "",
                                       max_chars=config.max_text_characters, height=150)
            first, second, third = st.columns(3)
            with first:
                kind = st.selectbox("Tipo de incidente", (None, *TYPES), index=(None, *TYPES).index(defaults["tipo"]),
                                    format_func=lambda value: value or "Sin selección")
            with second:
                severity = st.selectbox("Severidad", (None, *SEVERITIES), index=(None, *SEVERITIES).index(defaults["severidad"]),
                                        format_func=lambda value: value or "Sin selección")
            with third:
                asset = st.text_input("Activo afectado", defaults["activo_afectado"] or "", max_chars=160)
            source = st.text_input("Fuente declarada", defaults["fuente"] or "", max_chars=160)
            origin = st.text_input("Origen declarado", defaults["origen"] or "", max_chars=160)
            group = st.text_input("Identificador de grupo", defaults["grupo"] or "", max_chars=100)
            state = st.selectbox("Estado de la revisión", (None, "pendiente", "revisado", "excluido"),
                                 format_func=lambda value: value or f"Sin cambios ({record.review_state})")
            reviewed = st.multiselect("Campos que confirmas al marcar Revisado", TARGETS, format_func=LABEL_NAMES.get)
            notes = st.text_area("Observaciones", defaults["observaciones"] or "", max_chars=1000)
            st.caption("La revisión conserva la fuente registrada y se atribuye a tu cuenta con la fecha del guardado.")
            confirmed = st.checkbox("Confirmo guardar esta revisión")
            submitted = st.form_submit_button("Guardar versión", type="primary", disabled="data_save" in st.session_state)
        if submitted:
            values = {"titulo": title, "descripcion": description, "tipo": kind, "severidad": severity,
                      "activo_afectado": asset, "fuente": source, "origen": origin, "grupo": group, "observaciones": notes}
            changes = {key: value or None for key, value in values.items() if (value or None) != defaults[key]}
            if state is not None or reviewed:
                changes.update(estado=state, campos_revisados=reviewed)
            if state == "excluido" and notes:
                changes["observaciones"] = notes
            start("data_save", partial(workspace.save_revision, view, record.key, changes, record.version, confirmed, token))


def detail(view: DataView, record: DataRecord) -> None:
    st.subheader("Detalle del registro")
    st.text(record.title or "Título ausente")
    if record.description:
        st.text(record.description)
    else:
        st.caption("Esta representación carece de una descripción protegida disponible.")
    group = view.groups.by_record[record.key]
    members = view.groups.members[group]
    render_table([{"Incidente": record.incident_id, "Fuente registrada": record.source_id, "Fuente declarada": record.source_label,
                   "Origen": record.origin, "Revisor": record.reviewer, "Fecha (UTC)": record.reviewed_at,
                   "Grupo calculado": group, "Clave del registro": record.key}], TableGuide(
        "Identidad y procedencia del registro", "La fecha de revisión se expresa en UTC cuando está registrada.",
        "Distingue la fuente registrada de la descripción editable de procedencia. La clave identifica esta representación.",
        f"El grupo contiene {len(members)} representaciones en el inventario. Se aplica la versión {record.applied_version}.",
        "Un vínculo por referencia o texto requiere revisión humana antes de asumir que dos registros describen el mismo evento."))
    labels = [{"Variable": LABEL_NAMES[field], "Valor": ", ".join(annotation.values),
               "Procedencia": PROVENANCE_NAMES[annotation.provenance], "Revisores (personas)": annotation.reviewers}
              for field, annotation in record.labels.items()]
    render_table(labels, TableGuide("Etiquetas del registro", "Revisores en personas asociadas a cada etiqueta.",
        "Consulta la procedencia por campo y el respaldo humano registrado.",
        f"{sum(label.human_reference for label in record.labels.values())} de {len(labels)} variables visibles tienen referencia humana.",
        "Una anotación analítica individual registra una confirmación. La prueba reservada exige el proceso de revisión independiente."))
    if record.predictions:
        original = [{"Variable": LABEL_NAMES[key], "Predicción guardada": ", ".join(value.values)}
                    for key, value in record.predictions.items()]
        render_table(original, TableGuide("Predicción operativa original", "Campos categóricos de la clasificación guardada.",
            "Contrasta el resultado original con la procedencia de las etiquetas que se muestran arriba.",
            f"Se observan {len(original)} campos de la predicción original.", "Los campos corresponden al reporte operativo consultado."))
    if record.notes:
        st.text(record.notes)
    edit_record(view, record)
    show_history(view, record)


def record_filters(source: DataSource) -> RecordFilters:
    first, second, third = st.columns(3)
    suffix = "_" + source.id
    with first:
        query = st.text_input("Buscar por texto protegido, incidente, clave o grupo", max_chars=200, key="data_search" + suffix)
        nature = optional_select("Naturaleza", sorted({r.nature for r in source.records}), "data_nature" + suffix, NATURE_NAMES.get)
    with second:
        state = optional_select("Estado de revisión", sorted({r.review_state for r in source.records}), "data_status" + suffix)
        partition = optional_select("Partición registrada", sorted({r.partition for r in source.records}), "data_partition" + suffix)
    with third:
        origins = sorted({label.provenance for r in source.records for label in r.labels.values()})
        provenance = optional_select("Procedencia de etiqueta", origins, "data_provenance" + suffix, PROVENANCE_NAMES.get)
    chosen = []
    fields = label_fields(source.records)
    if fields:
        columns = st.columns(min(3, len(fields)))
        for index, field in enumerate(fields):
            with columns[index % len(columns)]:
                options = sorted({value for record in source.records for value in record.label(field).values})
                value = optional_select(LABEL_NAMES[field], options, "data_filter_" + field + suffix)
                if value is not None:
                    chosen.append((field, value))
    return RecordFilters(search=query, nature=nature, review_state=state,
                         partition=partition, provenance=provenance, native_labels=tuple(chosen))


def explore_view(view: DataView, source: DataSource) -> None:
    records = select_records(source.records, record_filters(source), view.groups.by_record)
    first, second = st.columns(2)
    with first:
        size = st.selectbox("Registros por página", config.page_sizes, index=min(1, len(config.page_sizes) - 1), key="data_size")
    _, _, pages = page_slice(records, 1, size)
    with second:
        page = int(st.number_input("Página", min_value=1, max_value=pages, value=1, step=1, key="data_page_" + source.id))
    visible, current, pages = page_slice(records, page, size)
    render_table(record_rows(visible), TableGuide("Registros de la selección", f"Página {current} de {pages}. Una fila por registro.",
        "Combina los filtros. Elige una fila de esta página para consultar su detalle y sus revisiones.",
        f"{len(records)} de {len(source.records)} registros coinciden. Esta página muestra {len(visible)}.",
        "Los textos están protegidos. Las etiquetas pueden ser originales, sugeridas, revisadas, predichas o simuladas."))
    if visible:
        by_key = {record.key: record for record in visible}
        labels = {record.key: f"{record.incident_id} · {(record.title or '')[:70]} · {record.key[:8]}" for record in visible}
        key = st.selectbox("Registro para ver el detalle", (None, *by_key),
                           format_func=lambda item: labels.get(item, "Selecciona un registro"), key="data_detail_" + source.id)
        if key in by_key:
            detail(view, by_key[key])


def quality_view(view: DataView, source: DataSource | None) -> None:
    checks = quality_checks(view.inventory, view.groups, view.similarity, config, source.id if source else None)
    rows = [{"Criterio": item.name, "Estado": item.status, "Conteo": item.count, "Unidad": item.unit,
             "Regla de comprobación": item.criterion, "Acción recomendada": item.recommendation} for item in checks]
    states = Counter(item.status for item in checks)
    render_table(rows, TableGuide("Informe de calidad de los datos", "El conteo usa la unidad indicada en cada fila.",
        "Revisa las reglas de los criterios con Error o Advertencia y abre sus evidencias.",
        f"{states['Aprobado']} criterios aprobados, {states['Advertencia']} advertencias y {states['Error']} errores.",
        "Los vínculos y candidatos textuales describen las fuentes cargadas. La similitud requiere confirmación humana."))
    options = [item for item in checks if item.examples]
    if options:
        item = st.selectbox("Evidencia por criterio", options, format_func=lambda value: value.name, key="data_quality_evidence")
        render_table([{"Clave de registro o grupo": key} for key in item.examples], TableGuide(
            "Evidencia de la comprobación seleccionada", "Claves técnicas derivadas del inventario.",
            "Busca la clave del registro en el explorador o consulta la pertenencia del grupo en el manifiesto.",
            f"Se muestran {len(item.examples)} claves asociadas a la comprobación.",
            f"La muestra de evidencias está limitada a {config.max_examples} claves. El informe conserva el conteo completo."))
    pairs = view.similarity.examples
    if source:
        keys = {record.key for record in source.records}
        pairs = tuple(pair for pair in pairs if pair[1] in keys or pair[2] in keys)
    if pairs:
        render_table([{"Registro A": left, "Registro B": right, "Coseno (0–1)": score} for score, left, right in pairs],
                     TableGuide("Candidatos por similitud textual", "Puntaje coseno entre cero y uno.",
                         "Usa las claves para revisar el contexto de ambos registros.",
                         f"La similitud más alta mostrada es {pairs[0][0]:.3f} en {len(pairs)} parejas visibles.",
                         "Se muestran las parejas de mayor similitud. El puntaje depende del texto protegido y de los n-gramas."))


def statistics_view(view: DataView, source: DataSource) -> None:
    filters = record_filters(source)
    records = select_records(source.records, filters, view.groups.by_record)
    mode = st.selectbox("Análisis exploratorio", ("Frecuencias y distribuciones", "Cobertura por clase", "Filtros y duplicados",
                                                "Cruces entre variables", "Texto por clase", "Tendencias"),
                        key="data_eda_mode")
    if mode == "Cobertura por clase":
        coverage_view(view, source, records, filters)
        return
    if mode == "Filtros y duplicados":
        filter_audit_view(view)
        return
    opened = tuple(record for record in records if record.partition != "reservado")
    if mode == "Cruces entre variables":
        crossing_view(opened, source, eda_context((source,), opened, filters))
        return
    if mode == "Texto por clase":
        textual_view(opened, eda_context((source,), opened, filters))
        return
    if mode == "Tendencias":
        timeline_view(records, eda_context((source,), records, filters))
        return
    if records:
        render_table(cohort_sizes(records, view.groups.by_record), TableGuide(
            "Tamaño y composición de las cohortes", "Conteos por naturaleza y partición declarada.",
            "Compara filas con los identificadores originales distintos y con los grupos vinculados por el inventario.",
            f"Hay {len(records)} registros en la selección de {source.name}.",
            "Un incidente o grupo puede aparecer en varias filas. Los conteos de grupos por partición pueden solaparse."))
    rows = coverage(records)
    render_table(rows, TableGuide("Cobertura de anotaciones en la selección", "Conteos en registros y porcentajes sobre la selección.",
        "Compara los campos ausentes, los valores disponibles y su respaldo humano.",
        f"{sum(row['Válidos (registros)'] > 0 for row in rows)} de {len(rows)} variables tienen al menos un valor en {len(records)} registros.",
        "Las referencias humanas se cuentan por campo. Las etiquetas de fuentes externas y simulaciones tienen su propia escala."))
    if records:
        chart(missing_plot(rows, figures), "faltantes")
    fields = {field: LABEL_NAMES[field] for field in label_fields(records)}
    fields.update({field: field.replace("_", " ").capitalize() for record in records for field in record.categories})
    if fields:
        field = st.selectbox("Variable categórica", list(fields), format_func=fields.get, key="data_categorical")
        rows = frequencies(records, field, view.groups.by_record)
        render_table(rows, TableGuide(f"Frecuencias de {fields[field]}", "Conteo y porcentaje sobre registros válidos de cada estrato.",
            "Lee la naturaleza y procedencia para comparar etiquetas con el mismo significado. Cada grupo vinculado cuenta una vez por categoría.",
            f"Se observaron {len(rows)} combinaciones de categoría y procedencia.",
            "Las etiquetas múltiples cuentan una vez por categoría y pueden sumar más del 100 por ciento."))
        if rows:
            strata = sorted({(row["Naturaleza"], row["Procedencia"]) for row in rows})
            nature, origin = st.selectbox("Serie del gráfico", strata, format_func=lambda item: " · ".join(item), key="data_category_stratum")
            chart(category_plot([row for row in rows if (row["Naturaleza"], row["Procedencia"]) == (nature, origin)],
                                f"Distribución de {fields[field]}", figures, config.chart_categories), "categorias")
    measured = {field for record in records for field in record.numbers}
    if any(record.text_characters is not None for record in records):
        measured.add("text_characters")
    numeric = [key for key in NUMERIC_NAMES if key in measured]
    if numeric:
        field = st.selectbox("Variable numérica", numeric, format_func=lambda key: NUMERIC_NAMES[key][0], key="data_numeric")
        title, unit = NUMERIC_NAMES[field]
        samples = {}
        summaries = []
        for nature, label in NATURE_NAMES.items():
            subset = tuple(record for record in records if record.nature == nature)
            if subset:
                observations = numerical_values(subset, field)
                summaries.append({"Naturaleza": label, **numeric_summary(observations, len(subset), unit)})
                if observations:
                    samples[label] = observations
        total = sum(map(len, samples.values()))
        render_table(summaries, TableGuide(f"Resumen descriptivo de {title}", f"Media, mediana, dispersión y cuantiles en {unit}.",
            "Q1 y Q3 delimitan la mitad central. La desviación usa n−1 y requiere dos observaciones.",
            f"Se observaron {total} valores válidos de {len(records)} registros en {len(samples)} naturalezas.",
            "Se usa interpolación lineal para los cuartiles. Las fuentes y sus muestras describen poblaciones distintas."))
        choice = st.selectbox("Naturaleza del histograma", list(samples), key="data_numeric_stratum")
        chart(histogram(samples[choice], title + " · " + choice, unit, figures, config.histogram_bins), "histograma")
    if not fields and not numeric:
        st.info("La selección carece de variables válidas para graficar.")
    signature = (source.id, tuple(record.key for record in records), tuple(record.revision_sha256 for record in records))
    if st.button("Calcular frecuencias de términos protegidos", disabled="data_terms" in st.session_state, key="data_terms_button"):
        st.session_state["data_terms_scope"] = signature
        start("data_terms", partial(term_frequencies, records, config.vocabulary))
    if st.session_state.get("data_terms_scope") == signature and "data_terms_result" in st.session_state:
        rows, n = st.session_state["data_terms_result"]
        render_table(rows, TableGuide("Palabras y términos técnicos en descripciones protegidas",
            "Apariciones totales y porcentaje de documentos que contienen cada término.",
            "Un documento puede mencionar un término varias veces. El porcentaje cuenta documentos únicos por término.",
            f"{len(rows)} términos del vocabulario configurado aparecen en {n} documentos analizados.",
            "La lista técnica reduce la exposición de nombres y alias. Los términos compuestos pueden solaparse."))
        if rows:
            chart(term_plot(rows, n, figures, config.chart_categories), "terminos")
    st.caption("El análisis es descriptivo. Los muestreos y los incidentes compartidos limitan las comparaciones inferenciales.")


def coverage_view(view: DataView, source: DataSource, records: tuple[DataRecord, ...], filters: RecordFilters) -> None:
    all_sources = st.checkbox("Mostrar todas las fuentes", value=True, key="data_eda_all_sources")
    scope = view.inventory.records() if all_sources else records
    fields = tuple(dict.fromkeys((*TARGETS, *label_fields(scope))))
    field = st.selectbox("Etiqueta que se va a perfilar", fields, format_func=LABEL_NAMES.get, key="data_eda_coverage_label")
    context = {**(eda_context(view.inventory.sources, scope) if all_sources else eda_context((source,), scope, filters)),
               "parametros": {"variable": field, "todas_las_fuentes": all_sources}}
    rows = coverage_by_class(scope, view.groups.by_record, field)
    names = {item.id: item.name for item in view.inventory.sources}
    for row in rows:
        row["Fuente"] = names[row["Fuente"]]
    eda_table(rows, TableGuide("Cobertura por fuente, clase y partición", "Conteos de registros y grupos vinculados.",
        "La procedencia y el estado de revisión acompañan cada clase. El porcentaje usa el total de la misma fuente, naturaleza y partición.",
        f"Se analizaron {len(scope)} registros y se identificaron {len(rows)} combinaciones.",
        "Las categorías múltiples pueden sumar más de 100 %. Los grupos son vínculos detectados por el inventario."),
        "eda-cobertura", context)
    assisted = assisted_coverage(scope)
    if assisted:
        eda_table(assisted, TableGuide("Estado de las etiquetas asistidas por IA", "Decisiones por campo y partición.",
            "El total incluye las decisiones con etiqueta, ambiguas, insuficientes, ausentes y protegidas.",
            f"Se registraron {sum(row['Total'] for row in assisted)} decisiones asistidas en la selección.",
            "La revisión asistida se utiliza con alcance exploratorio."), "eda-revision-asistida",
            {**context, "parametros": {"todas_las_fuentes": all_sources}})
    if field in TARGETS and view.inventory.holdout.reserved_count:
        reserve = view.inventory.holdout
        status = reserve.review_status_by_target.get(field, {})
        st.caption(f"Reserva · {reserve.reserved_count} candidatos · {reserve.preparation_pending} pendientes de preparación. "
                   f"Con etiqueta {status.get('etiquetado', 0)} · evidencia insuficiente {status.get('insuficiente', 0)} · "
                   f"ausencia explícita {status.get('ausente', 0)}.")


def load_filter_audit() -> dict:
    settings = runtime.settings
    spec = runtime.catalog.source("eurepoc")
    cases, summary = benchmark_cases(settings.path(spec.path), spec.sha256, min_groups_per_class=20, require_feasible=False)
    if len(summary["classes"]) < 2:
        return summary
    try:
        split, _ = benchmark_partition(cases, settings.training, settings.seed, summary["source_sha256"])
    except DatasetError:
        return summary
    return {**summary, "partition": split.evidence()}


def filter_audit_view(view: DataView) -> None:
    records = view.inventory.records()
    overlaps = partition_overlaps(records, view.groups.by_record)
    eda_table(overlaps, TableGuide("Grupos vinculados entre particiones declaradas", "Conteos por par de particiones.",
        "Usa los grupos compartidos y la similitud textual para priorizar la revisión de duplicados.",
        f"Se observaron {len(overlaps)} pares de particiones declaradas y "
        f"{view.similarity.cross_reserved_pairs} pares textuales candidatos entre la reserva y el resto.",
        "La similitud señala candidatos. El mapa usa las particiones documentadas en las fuentes cargadas."),
        "eda-solapamientos", eda_context(view.inventory.sources, records))
    if "eurepoc" not in runtime.catalog.sources or is_demo(view.inventory):
        return
    if st.button("Auditar los filtros del benchmark EuRepoC", key="data_eda_audit_load",
                 disabled="data_eda_audit" in st.session_state):
        start("data_eda_audit", load_filter_audit)
    if summary := st.session_state.get("data_eda_audit_result"):
        steps, classes = filter_audit(summary)
        context = {"fuentes": [{"id": "eurepoc", "origen": runtime.catalog.source("eurepoc").provenance,
                                "sha256": summary["source_sha256"]}],
                   "filtros": {"etiqueta_unica": True, "minimo_grupos_por_clase": 20},
                   "registros_en_seleccion": summary["cases"], "grupos_en_seleccion": summary["groups"]}
        eda_table(steps, TableGuide("Flujo de selección de EuRepoC", "Registros por paso y tipo de efecto.",
            "Las exclusiones reducen la cohorte. La agrupación conserva los registros en un mismo grupo.",
            f"De {summary['input_rows']} filas iniciales se conservaron {summary['cases']} registros en {summary['groups']} grupos.",
            "La auditoría reproduce los filtros del benchmark de etiqueta única con un mínimo de 20 grupos por clase."),
            "eda-filtros-eurepoc", context)
        eda_table(classes, TableGuide("Distribución antes y después de los filtros", "Registros con cada tipo original.",
            "Compara el soporte inicial de las clases con el que aporta la cohorte seleccionada.",
            f"Se observaron {len(classes)} tipos en el archivo original o en la selección.",
            "Los conteos de entrada se superponen donde un incidente tiene varias etiquetas."), "eda-clases-eurepoc", context)
        if split := summary.get("partition"):
            st.caption(f"Particiones EuRepoC · Desarrollo {split['development']['groups']} grupos · "
                       f"Validación {split['validation']['groups']} · Prueba {split['test']['blocked_groups']} · 0 grupos compartidos.")


def crossing_view(records: tuple[DataRecord, ...], source: DataSource, context: dict) -> None:
    fields = {field: LABEL_NAMES[field] for field in dict.fromkeys((*label_fields(records), *TARGETS))}
    fields.update({name: name.replace("_", " ").capitalize() for record in records for name in record.categories})
    preferred = "tipo_fuente" if "tipo_fuente" in fields else "tipo"
    left = st.selectbox("Variable del eje vertical", list(fields), index=list(fields).index(preferred),
                        format_func=fields.get, key="data_eda_cross_y_" + source.id)
    choices = [key for key in fields if key != left]
    preferred_right = next((key for key in ("activo_fuente", "receiver_category", "severidad") if key in choices), choices[0])
    right = st.selectbox("Variable del eje horizontal", choices, index=choices.index(preferred_right),
                         format_func=fields.get, key=f"data_eda_cross_x_{source.id}_{left}")
    reviewed = st.checkbox("Solo casos con revisión humana en ambos campos", value=False,
                           key=f"data_eda_cross_reviewed_{source.id}_{left}_{right}")
    samples = category_pairs(records, left, right, human_only=reviewed)
    if not samples:
        st.info("La selección carece de registros con ambos campos y la procedencia solicitada.")
    else:
        stratum = st.selectbox("Naturaleza y procedencia de ambos campos", list(samples),
            format_func=lambda key: " · ".join((NATURE_NAMES[key[0]], *(PROVENANCE_NAMES.get(item, item) for item in key[1:]))),
            key="data_eda_cross_stratum")
        sample = samples[stratum]
        counts, n = sample["counts"], sample["valid"]
        rows = [{fields[left]: a, fields[right]: b, "Registros": count, "% de casos con ambos campos": round(100 * count / n, 2)}
                for (a, b), count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
        eda_table(rows, TableGuide("Frecuencias de las combinaciones", "Registros y porcentaje sobre el estrato.",
            "Cada fila muestra una combinación observada. El denominador cuenta los registros con ambos campos.",
            f"{n} de {sample['total']} registros de esta naturaleza aportan ambos valores con la procedencia elegida.",
            "Un incidente con varias etiquetas puede aportar a más de una combinación."), "eda-cruces",
            {**context, "denominador": n, "parametros": {"variables": [left, right], "estrato": stratum, "solo_revision_humana": reviewed}})
        chart(cross_heatmap(counts, (fields[left], fields[right]), figures, min(config.chart_categories, 16)), "cruce_eda")
    if source.id == "eurepoc" and any("weighted_intensity" in record.numbers for record in records):
        rows = intensity_by_type(records, "weighted_intensity")
        eda_table(rows, TableGuide("Intensidad ponderada por tipo original de EuRepoC", "Puntos del índice propio de la fuente.",
            "Compara la mediana y los cuartiles de intensidad para cada tipo.",
            f"Hay mediciones por tipo en {sum(row['n (registros)'] > 0 for row in rows)} categorías.",
            "Un incidente multietiqueta puede aparecer en varias categorías."), "eda-intensidad-eurepoc", context)


def textual_view(records: tuple[DataRecord, ...], context: dict) -> None:
    fields = tuple(dict.fromkeys((*label_fields(records), "tipo")))
    field = st.selectbox("Etiqueta para agrupar el texto", fields, format_func=LABEL_NAMES.get, key="data_eda_text_field")
    rows = text_by_class(records, field)
    context = {**context, "parametros": {"variable": field}}
    eda_table(rows, TableGuide("Descripción protegida por clase", "Conteos y medianas en caracteres y palabras.",
        "Compara longitud, textos modificados por protección y las señales de español e inglés por clase.",
        f"Se analizaron {sum(bool(record.description) for record in records)} descripciones protegidas.",
        "La señal de idioma es léxica y conserva los casos indeterminados. Las comparaciones con originales usan solo longitudes agregadas."),
        "eda-texto", context)
    strata = sorted({(r.nature, r.label(field).provenance) for r in records if r.label(field).values})
    if not strata:
        return
    nature, provenance = st.selectbox("Estrato para comparar términos", strata, key="data_eda_text_prov",
        format_func=lambda key: NATURE_NAMES[key[0]] + " · " + PROVENANCE_NAMES.get(key[1], key[1]))
    comparable = tuple(r for r in records if r.nature == nature and r.label(field).provenance == provenance and r.label(field).values)
    categories = sorted({value for record in comparable for value in record.label(field).values})
    category = optional_select("Clase para términos distintivos", categories, "data_eda_term_class")
    if category is not None:
        terms = distinctive_terms(comparable, field, category, config.vocabulary)
        eda_table(terms, TableGuide("Términos distintivos de la clase", "Presencia por documento y diferencia en puntos porcentuales.",
            "Compara la proporción de documentos con cada término entre esta clase y los demás casos del mismo estrato.",
            f"{len(terms)} términos comparables del vocabulario técnico aparecen en la clase.",
            "Los términos se cuentan sobre textos protegidos. Con denominadores pequeños, la diferencia es inestable."),
            "eda-terminos", {**context, "parametros": {"variable": field, "naturaleza": nature, "procedencia": provenance, "clase": category}})


def timeline_view(records: tuple[DataRecord, ...], context: dict) -> None:
    fields = [field for field in DATE_FIELDS if any(field in record.dates for record in records)]
    if not fields:
        st.info("Esta selección carece de fechas de incidente, publicación o recepción.")
        return
    field = st.selectbox("Fecha de referencia", fields, format_func=DATE_FIELDS.get, key="data_eda_timeline_date")
    monthly = st.radio("Período", ("Año", "Mes"), horizontal=True, key="data_eda_timeline_unit") == "Mes"
    series, completeness = timeline(records, field, monthly=monthly)
    context = {**context, "parametros": {"fecha": field, "frecuencia": "mes" if monthly else "año"}}
    eda_table(completeness, TableGuide("Cobertura y precisión de las fechas", "Registros por precisión y naturaleza.",
        "El gráfico mensual usa registros con mes conocido. La serie anual incorpora las fechas con solo año.",
        f"La serie cubre {sum(row['Registros'] for row in series)} de {len(records)} registros de la selección.",
        "Las fechas de inicio, publicación, actualización y recepción describen hitos diferentes."),
        "eda-cobertura-fechas", context)
    if series:
        st.line_chart(series, x="Período", y="Registros", color="Naturaleza")
        eda_table(series, TableGuide("Serie de fechas", "Registros por período y naturaleza.",
            "La frecuencia elegida determina qué precisiones de fecha ingresan en el conteo.",
            f"Se observaron {len({row['Período'] for row in series})} períodos con registros.",
            "Los períodos sin registros se omiten. Un período puede contener varios registros de un incidente."),
            "eda-serie-fechas", context)


def fetch_history(filters: dict, cursors: list, previous: dict | None, *, synthetic: bool) -> dict:
    reader = workspace.demo_history_page if synthetic else workspace.history_page
    page = reader({**filters, **(cursors[-1] or {}), "incluir_serie": previous is None}, token)
    return {"filters": filters, "cursors": cursors, "page": page,
            "series": page.get("serie") if previous is None else previous["series"],
            "composition": page.get("distribucion") if previous is None else previous["composition"]}


def history_view(*, synthetic: bool) -> None:
    busy = "data_history_page" in st.session_state
    fetch = partial(fetch_history, synthetic=synthetic)
    if synthetic:
        st.caption(f"DEMO · Recepciones, revisiones y derivaciones simuladas de enero a diciembre de {HISTORY_YEAR}.")
    with st.form("data_history_filters"):
        first, second = st.columns(2)
        with first:
            since = st.date_input("Recepción desde", value=None)
            kind = optional_select("Tipo registrado", TYPES, "data_history_type")
        with second:
            until = st.date_input("Recepción hasta", value=None)
            severity = optional_select("Severidad registrada", SEVERITIES, "data_history_severity")
        real_only = not synthetic and st.checkbox("Solo reportes reales", value=True)
        page_size = st.selectbox("Registros por página del histórico", config.page_sizes)
        load = st.form_submit_button("Consultar histórico", disabled=busy)
    if load:
        if since and until and since > until:
            st.error("La fecha inicial debe preceder a la final.")
        else:
            selection = {key: value for key, value in (("desde", since.isoformat() if since else None),
                       ("hasta", until.isoformat() if until else None), ("tipo", kind), ("severidad", severity)) if value}
            start("data_history_page", partial(fetch, {**selection, "limite": page_size, "solo_reales": real_only}, [None], None))
    loaded = st.session_state.get("data_history_page_result")
    if not loaded or busy:
        return
    filters, cursors, page, series, composition = (loaded[key] for key in ("filters", "cursors", "page", "series", "composition"))
    if series:
        st.line_chart(series, x="Período", y="Registros", color="Naturaleza")
    total = sum(row["Registros"] for row in series or [])
    source = ({"id": SOURCE_ID, "origen": "Generador local de recepciones simuladas", "revision": HISTORY_VERSION,
               "semilla": runtime.settings.seed} if synthetic else
              {"id": "operational_reports", "origen": "Recepciones y clasificaciones almacenadas en el SOC"})
    context = {"fuentes": [source], "filtros": filters, "registros_en_seleccion": total,
               "zona_horaria": "America/Lima", "sintetico": synthetic}
    series_title = "Serie mensual del histórico sintético" if synthetic else "Serie mensual del histórico operativo"
    eda_table(series or [], TableGuide(series_title, "Reportes, revisiones y derivaciones.",
        "La serie cubre todo el intervalo consultado aunque el detalle esté paginado.",
        f"Se registraron {total} recepciones en el intervalo.",
        "Todos los eventos de esta serie son simulados." if synthetic else
        "La fecha se agrupa según la recepción en Lima. DEMO se identifica en una serie propia cuando se incluye."),
        "eda-demo-mensual" if synthetic else "eda-historico-mensual", context)
    if composition:
        period_mix(composition, context)
    detail_rows = [{"Reporte": row["id"], "Recibido": row["recibido_at"], "Tipo": row["tipo"], "Severidad": row["severidad"],
                    "Naturaleza": "DEMO" if row["demo"] else "Real", "Tipo revisado": row["tipo_revisado"],
                    "Severidad revisada": row["severidad_revisada"]} for row in page["registros"]]
    detail_guide = TableGuide("Registros históricos sintéticos" if synthetic else "Registros históricos",
        f"Página {len(cursors)} en orden de recepción descendente.",
        "La tabla muestra los tipos, severidades y revisiones simuladas." if synthetic else
        "La tabla muestra la clasificación registrada y la corrección cuando exista.",
        f"Esta página contiene {len(detail_rows)} registros.",
        "El identificador desempata reportes recibidos en el mismo instante.")
    if synthetic or session.user.can("report_export"):
        eda_table(detail_rows, detail_guide, "eda-demo-pagina" if synthetic else "eda-historico-pagina",
                  {**context, "parametros": {"pagina": len(cursors), "cursor": cursors[-1]}})
    else:
        render_table(detail_rows, detail_guide)
    previous, forward = st.columns(2)
    aggregate = {"series": series, "composition": composition}
    if previous.button("Página anterior", disabled=len(cursors) == 1, key="data_history_previous"):
        start("data_history_page", partial(fetch, filters, cursors[:-1], aggregate))
    if forward.button("Página siguiente", disabled=page["siguiente"] is None, key="data_history_next"):
        start("data_history_page", partial(fetch, filters, [*cursors, page["siguiente"]], aggregate))


def period_mix(composition: list[dict], context: dict) -> None:
    field = st.selectbox("Variable a comparar entre meses", ("tipo", "severidad"), format_func=LABEL_NAMES.get)
    metric = st.radio("Medida de la serie mensual", ("% del período", "Registros"), horizontal=True)
    rows = [row for row in composition if row["Variable"] == field]
    series = [{**row, "Serie": f"{row['Clase']} · {row['Naturaleza']}"} for row in rows]
    st.line_chart(series, x="Período", y=metric, color="Serie")
    eda_table(rows, TableGuide("Composición mensual por clase", "Registros, total del mes y porcentaje por clase.",
        "El denominador es el total de la misma naturaleza y mes después de aplicar los filtros. Las clases sin casos aportan cero en los meses con datos.",
        f"Se comparan {len({row['Período'] for row in rows})} meses observados.",
        "La distribución se generó para ejercitar los filtros y las comparaciones del EDA." if context["sintetico"] else
        "La clasificación registrada proviene del sistema. Una variación con pocos casos puede ser inestable."),
        "eda-demo-composicion" if context["sintetico"] else "eda-historico-composicion",
        {**context, "parametros": {"variable": field, "medida_de_grafico": metric}})


def manifests_view(view: DataView) -> None:
    status = holdout_status(view.inventory, view.groups)
    if is_demo(view.inventory):
        demo = demo_summary(view.inventory)
        rows = [{"Objetivo": LABEL_NAMES[key], "Prueba sintética": "Disponible" if ready else "Pendiente",
                 "Casos de prueba con etiqueta": sum(demo["reserved_counts_by_target"][key].values()),
                 "Cobertura total (%)": 100 * demo["complete_by_target"][key] / demo["total_cases"],
                 "Procedencia": "Generada; sin revisión humana"} for key, ready in demo["ready_by_target"].items()]
        render_table(rows, TableGuide("Estado de la demostración sintética por objetivo", "Casos artificiales y porcentajes de cobertura.",
            "Los tres objetivos tienen etiquetas simuladas. El manifiesto conserva su naturaleza sintética.",
            f"{demo['total_cases']} casos completos: {demo['development_cases']} para desarrollo y {demo['reserved_cases']} para prueba sintética.",
            "La disponibilidad simulada no modifica la reserva real ni acredita desempeño operacional."))
        partitions = Counter(record.partition for record in view.inventory.records())
        render_table([{"Partición": name, "Casos": count} for name, count in partitions.items()],
            TableGuide("Distribución de la demostración", "Una fila por partición sintética.",
                "Las particiones usan grupos distintos.", f"{len(view.groups.members)} grupos identificados.",
                "Los textos y etiquetas son artificiales; esta distribución es para demostración."))
        source_path = runtime.settings.path(view.inventory.sources[0].location)
        st.download_button("Descargar los casos sintéticos", source_path.read_bytes(), file_name=source_path.name,
                           mime="application/json", key="data_demo_download", on_click="ignore")
    else:
        rows = [{"Objetivo": LABEL_NAMES[key], "Prueba disponible": "Sí" if ready else "Pendiente",
                 "Referencias etiquetadas": sum(status["reviewed_counts_by_target"][key].values()),
                 "Insuficientes": status["review_status_by_target"].get(key, {}).get("insuficiente"),
                 "Ausencias explícitas": status["review_status_by_target"].get(key, {}).get("ausente")}
                for key, ready in status["test_ready_by_target"].items()]
        render_table(rows, TableGuide("Estado de la prueba reservada por objetivo", "Casos en registros. La disponibilidad depende de evidencia de revisión.",
            "Consulta el resultado por objetivo antes de preparar experimentos.",
            f"{status['preparation_pending']} de {status['reserved_count']} candidatos reservados tienen decisiones pendientes. "
            f"El artefacto revisado figura como {status['artifact_status']}.", status["field_scope"]))
    for reason in status["reasons"]:
        st.warning(reason)
    if session.user.can("write") and st.button("Guardar manifiesto versionado", type="primary",
                                               disabled="data_manifest" in st.session_state, key="data_make_manifest"):
        start("data_manifest", partial(workspace.save_manifest, view, token))
    if saved := st.session_state.get("data_manifest_result"):
        st.success("Manifiesto guardado " + saved["run_id"])
        st.code(saved["content_sha256"], language=None)
        if st.button("Preparar descarga del manifiesto guardado", key="data_latest_manifest", disabled="data_download" in st.session_state):
            start("data_download", partial(workspace.read_manifest, saved["run_id"], token))
    if st.button("Consultar versiones guardadas", key="data_manifest_list", disabled="data_versions" in st.session_state):
        start("data_versions", partial(workspace.list_manifests, token))
    if "data_versions_result" in st.session_state:
        versions = st.session_state["data_versions_result"]
        render_table(versions, TableGuide("Manifiestos guardados", "Una fila por versión. Tamaño en bytes.",
            "Selecciona una versión para comprobar su huella y descargarla.",
            f"Hay {len(versions)} versiones en la vista.", "La fecha UTC forma parte del identificador de versión."))
        if versions:
            selected = st.selectbox("Versión para descargar", [row["Versión"] for row in versions], key="data_manifest_selection")
            if st.button("Preparar descarga de la versión", key="data_version_download", disabled="data_download" in st.session_state):
                start("data_download", partial(workspace.read_manifest, selected, token))
    if download := st.session_state.get("data_download_result"):
        version, payload = download
        st.download_button("Descargar manifiesto " + version, payload, file_name="manifest-" + version + ".json",
                           mime="application/json", key="data_manifest_download", on_click="ignore")


def change_data_mode() -> None:
    for key in list(st.session_state):
        if key.startswith("data_") and key != "data_mode":
            del st.session_state[key]


mode = st.radio("Datos a consultar", ("Fuentes existentes", "Demostración sintética"), horizontal=True,
                key="data_mode", on_change=change_data_mode,
                disabled="data_save" in st.session_state or "data_manifest" in st.session_state)
demo_mode = mode == "Demostración sintética"
if demo_mode:
    st.info("Demostración sintética: todos los casos y etiquetas son artificiales. Las fuentes originales conservan su estado.")
    if "data_view_result" not in st.session_state and "data_view_error" not in st.session_state:
        start_task(runtime, "data_view", workspace.open_demo, token)

for operation, label in (
    ("data_view", "Leyendo fuentes y comprobando grupos y calidad…"),
    ("data_save", "Protegiendo la edición y registrando su autorización…"),
    ("data_history", "Consultando el historial…"),
    ("data_terms", "Contando términos técnicos en texto protegido…"),
    ("data_eda_audit", "Reproduciendo los filtros y las particiones de EuRepoC…"),
    ("data_history_page", "Consultando el histórico de reportes…"),
    ("data_manifest", "Calculando la huella y guardando el manifiesto…"),
    ("data_versions", "Consultando versiones guardadas…"),
    ("data_download", "Comprobando la huella de la versión…"),
):
    poll_task(runtime, operation, label)
    if error := st.session_state.get(operation + "_error"):
        st.error(error)

view = st.session_state.get("data_view_result")
if revision := st.session_state.pop("data_save_result", None):
    st.session_state["data_last_saved"] = revision.version
    st.session_state.pop("data_history_result", None)
    st.session_state.pop("data_terms_result", None)
    if view:
        start("data_view", partial(workspace.refresh_revisions, view.original, token))
if saved_version := st.session_state.get("data_last_saved"):
    st.success(f"Revisión {saved_version} guardada y vinculada a la auditoría del SOC.")
if st.button("Actualizar inventario" if view else "Cargar inventario", type="primary",
             disabled="data_view" in st.session_state or "data_save" in st.session_state, key="data_load"):
    st.session_state.pop("data_history_result", None)
    st.session_state.pop("data_terms_result", None)
    start("data_view", partial(workspace.open_demo if demo_mode else workspace.open, token))
if view is None:
    st.caption("Consulta las fuentes registradas con tu sesión del SOC.")
    st.stop()

history_section = "Histórico sintético" if demo_mode else "Histórico operativo"
sections = ("Explorar", "Catálogo", "Calidad", "Estadística", "Manifiestos", history_section)
section = st.radio("Vista", sections, horizontal=True, key="data_section")
if section == "Catálogo":
    catalog_view(view)
elif section == history_section:
    history_view(synthetic=demo_mode)
elif section == "Manifiestos":
    manifests_view(view)
elif section == "Calidad":
    sources = {item.id: item for item in view.inventory.sources}
    source_id = st.selectbox("Ámbito del informe", (None, *sources),
                             format_func=lambda key: sources[key].name if key in sources else "Inventario completo",
                             key="data_quality_source")
    quality_view(view, sources.get(source_id))
else:
    sources = {item.id: item for item in view.inventory.sources}
    identifiers = list(sources)
    index = next((identifiers.index(key) for key in ("vcdb_original", "eurepoc", "vcdb_pilot")
                  if key in sources and sources[key].records), 0)
    source_id = st.selectbox("Fuente", identifiers, index=index, format_func=lambda key: sources[key].name, key="data_source")
    source = sources[source_id]
    if source.status != "disponible":
        st.warning("La fuente seleccionada figura como " + source.status + ".")
    elif source.verified_snapshot:
        st.caption("Fuente validada · el SHA-256 coincide con el registro del catálogo.")
    if section == "Explorar":
        explore_view(view, source)
    else:
        statistics_view(view, source)
