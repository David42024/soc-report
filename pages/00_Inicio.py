"""Phase-0 landing page; service results come from the operational API."""
import streamlit as st

from src.inference.services import health_rows
from src.reports.presentation import service_guide
from src.utils.i18n import language, tr
from src.utils.reproducibility import software_versions
from src.utils.streamlit_runtime import get_runtime, poll_task, render_table, start_task

runtime = get_runtime()
st.title(runtime.settings.ui.title)
st.write(tr("Entorno analítico del sistema de clasificación y gestión de reportes de seguridad.",
            "Analytical environment of the security report classification and management system."))
st.caption(tr("Datos, experimentación y evaluación del SOC", "SOC data, experimentation and evaluation"))
st.write(tr("FastAPI conserva la clasificación en LangFlow con Groq y respaldo Gemini, la persistencia en PostgreSQL, las reglas de SLA y la automatización n8n.",
            "FastAPI keeps classification in LangFlow with Groq and Gemini fallback, persistence in PostgreSQL, SLA rules and n8n automation."))
st.caption(tr(f"Semilla analítica: {runtime.settings.seed}. La reproducibilidad numérica no garantiza respuestas idénticas de proveedores cloud.",
              f"Analytical seed: {runtime.settings.seed}. Numerical reproducibility does not guarantee identical answers from cloud providers."))

if st.button(tr("Comprobar servicios", "Check services"), key="health_check", disabled="health_task" in st.session_state):
    start_task(runtime, "health_task", runtime.api.health)
poll_task(runtime, "health_task", tr("Consultando la salud del sistema sin ejecutar clasificaciones…",
                                     "Checking system health without running classifications…"))
snapshot = st.session_state.get("health_task_result")
error = st.session_state.get("health_task_error")
if error:
    st.warning(error)
rows = health_rows(snapshot, unavailable=bool(error))
render_table(rows, service_guide(rows))
if snapshot:
    unknown = tr("sin informar", "not reported")
    st.caption(tr("Modo observado: base=", "Observed mode: database=") + str(snapshot.get("base", unknown)) +
               tr("; clasificador=", "; classifier=") + str(snapshot.get("clasificador", unknown)) +
               tr("; enrutador=", "; router=") + str(snapshot.get("enrutador", unknown)))
    with st.expander(tr("Diagnóstico de los proveedores", "Provider diagnostics")):
        st.write(tr("El botón de salud reutiliza GET /health. Los diagnósticos cloud se ejecutan desde Operaciones → Salud en el sistema SOC y se consultan aquí cuando el backend los informa.",
                    "The health button reuses GET /health. Cloud diagnostics run from Operations → Health in the SOC system and appear here when the backend reports them."))
        for name in ("groq", "gemini"):
            provider = snapshot.get("proveedores", {}).get(name, {})
            current = tr("sí", "yes") if provider.get("vigente") else tr("no", "no")
            st.write(tr(f"{name.capitalize()}: {provider.get('estado', 'sin comprobar')}; diagnóstico vigente: {current}.",
                        f"{name.capitalize()}: {provider.get('estado', 'not checked')}; current diagnostic: {current}."))

st.subheader(tr("Accesos disponibles", "Available sections"))
for page in runtime.settings.ui.pages[1:]:
    st.page_link(str(runtime.settings.path(page.path)), label=page.label(language()))
st.link_button(tr("Abrir el sistema operativo SOC", "Open the SOC operational system"), runtime.settings.api.base_url)
with st.expander(tr("Módulos previstos en las siguientes fases", "Modules planned for the next phases")):
    st.write(tr("Reportes científicos, inferencia y optimización.", "Scientific reports, inference and optimization."))
    st.caption(tr("Su implementación se habilita únicamente al solicitar la fase correspondiente.",
                  "They are enabled only when the corresponding phase is requested."))
with st.expander(tr("Versiones del entorno", "Environment versions")):
    for package, version in software_versions(runtime.settings.software).items():
        st.text(f"{package} · {version}")
