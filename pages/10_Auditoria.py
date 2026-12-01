"""Audit log of system use: the same immutable audit_log the React client shows, read through FastAPI RBAC."""
import csv
from datetime import datetime, timezone
from io import StringIO
from zoneinfo import ZoneInfo

import streamlit as st

from src.utils.errors import AnalyticsError
from src.utils.i18n import tr
from src.utils.streamlit_runtime import get_runtime, require_session

LIMA = ZoneInfo("America/Lima")
PAGE = 100
ROLES = ["", "administrador", "analista", "gestor", "auditor", "solicitante"]
FORMULA_START = ("=", "+", "-", "@", chr(9), chr(13))
OUTCOMES = ["", "iniciado", "registrado", "completado", "rechazado", "error", "expirado"]

runtime = get_runtime()
st.title(tr("Bitácora de auditoría", "Audit log"))
st.write(tr("Entradas, salidas y cambios críticos registrados por el servidor. Los registros no se pueden modificar ni borrar.",
            "Request entry, exit and critical changes recorded by the server. Records cannot be edited or deleted."))
session = require_session(runtime, "audit")
if session is None:
    st.caption(tr("La bitácora está disponible para los roles administrador y auditor.",
                  "The audit log is available to the administrator and auditor roles."))
    st.stop()


def local_time(value: str | None) -> str:
    if not value:
        return "—"
    stamp = datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(LIMA).strftime("%d/%m/%Y %H:%M:%S")


def short(value: str | None) -> str:
    return (value or "—")[:8]


with st.form("audit_form"):
    first, second, third = st.columns(3)
    user = first.text_input(tr("Usuario", "User"), max_chars=80)
    role = second.selectbox(tr("Rol", "Role"), ROLES, format_func=lambda value: value or tr("Todos", "All"))
    module = third.text_input(tr("Módulo", "Module"), max_chars=200, placeholder="/api/auth/login")
    fourth, fifth, sixth, seventh = st.columns(4)
    action = fourth.text_input(tr("Acción", "Action"), max_chars=40, placeholder="POST")
    outcome = fifth.selectbox(tr("Resultado", "Outcome"), OUTCOMES, format_func=lambda value: value or tr("Todos", "All"))
    since = sixth.date_input(tr("Desde", "From"), value=None)
    until = seventh.date_input(tr("Hasta", "To"), value=None)
    submitted = st.form_submit_button(tr("Consultar", "Search"))

filters = {"usuario": user.strip() or None, "rol": role or None, "modulo": module.strip() or None,
           "accion": action.strip() or None, "desenlace": outcome or None,
           "desde": since.isoformat() if since else None, "hasta": until.isoformat() if until else None}


def load(more: bool = False) -> None:
    rows = st.session_state.get("audit_rows", []) if more else []
    before = rows[-1]["id"] if rows else None
    try:
        with st.spinner(tr("Consultando la bitácora…", "Reading the audit log…")):
            page = runtime.api.audit(session.token, st.session_state["audit_filters"], limit=PAGE, before=before)
    except AnalyticsError as error:
        st.session_state["audit_error"] = str(error)
        return
    st.session_state.pop("audit_error", None)
    st.session_state["audit_rows"] = rows + page
    st.session_state["audit_more"] = len(page) == PAGE


if submitted or "audit_rows" not in st.session_state:
    st.session_state["audit_filters"] = filters
    load()

if st.session_state.get("audit_error"):
    st.error(st.session_state["audit_error"])
    st.stop()

rows = st.session_state.get("audit_rows", [])
if not rows:
    st.info(tr("No hay registros para esos filtros.", "No records match these filters."))
    st.stop()

table = [{
    tr("Fecha (Perú)", "Date (Peru)"): local_time(row.get("occurred_at")),
    tr("Usuario", "User"): row.get("username") or short(row.get("user_id")),
    tr("Rol", "Role"): row.get("role"),
    tr("Módulo", "Module"): row.get("module"),
    tr("Acción", "Action"): row.get("action"),
    tr("Fase", "Phase"): row.get("phase"),
    tr("Resultado", "Outcome"): row.get("outcome") or "—",
    "HTTP": row.get("status_code") or "—",
    "IP": row.get("ip"),
    tr("Solicitud", "Request"): short(row.get("request_id")),
} for row in rows]
st.dataframe(table, hide_index=True, width="stretch")
st.caption(tr(f"{len(rows)} registros cargados, del más reciente al más antiguo. Horas de Perú (UTC−5).",
              f"{len(rows)} records loaded, newest first. Peru time (UTC−5)."))

left, right = st.columns([1, 1])
if st.session_state.get("audit_more") and left.button(tr("Cargar anteriores", "Load older entries")):
    load(more=True)
    st.rerun()

buffer = StringIO()
writer = csv.writer(buffer)
writer.writerow(["id", "occurred_at", "user_id", "username", "role", "module", "action", "phase", "outcome",
                 "status_code", "ip", "request_id", "entity_id"])
def safe(value) -> str:
    """Values that start like a formula are text, never spreadsheet formulas."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in FORMULA_START else text

for row in rows:
    writer.writerow([safe(row.get(key)) for key in
                     ("id", "occurred_at", "user_id", "username", "role", "module", "action", "phase", "outcome",
                      "status_code", "ip", "request_id", "entity_id")])
right.download_button(tr("Descargar CSV", "Download CSV"), buffer.getvalue().encode("utf-8-sig"),
                      file_name="soc-auditoria.csv", mime="text/csv")
