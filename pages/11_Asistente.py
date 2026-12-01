"""SOC assistant: typed or spoken questions, replies on screen and read aloud. Same /api/chat as the React client."""
import streamlit as st

from src.utils.errors import AnalyticsError, ServiceError
from src.utils.i18n import language, tr
from src.utils.speech import display_text, render_speaker
from src.utils.streamlit_runtime import get_runtime

MAX_MESSAGES = 21
MAX_CHARS = 24000

runtime = get_runtime()
st.title(tr("Asistente SOC", "SOC assistant"))
st.write(tr("Pregunta por escrito o por voz cómo enviar un reporte, seguir un caso o entender los plazos. "
            "Responde Groq, con Gemini como respaldo.",
            "Ask in writing or by voice how to submit a report, follow a case or understand deadlines. "
            "Groq answers, with Gemini as fallback."))

messages: list[dict] = st.session_state.setdefault("chat_messages", [])
labels = (tr("Escuchar", "Listen"), tr("Detener", "Stop"),
          tr("Tu navegador no admite voz", "Your browser does not support speech"))

controls = st.columns([2, 1])
read_aloud = controls[0].toggle(tr("Leer las respuestas en voz alta", "Read replies aloud"), key="chat_read_aloud")
if controls[1].button(tr("Nueva conversación", "New conversation"), disabled=not messages):
    st.session_state["chat_messages"] = []
    st.session_state.pop("chat_error", None)
    st.rerun()

if not messages:
    with st.chat_message("assistant"):
        st.write(tr("Hola, soy tu Asistente SOC. Puedo ayudarte a reportar un incidente, seguir un caso o entender sus plazos. ¿Por dónde empezamos?",
                    "Hi, I'm your SOC assistant. I can help you report an incident, follow a case, or understand its deadlines. Where shall we start?"))
    suggestions = [tr("¿Cómo envío un reporte?", "How do I submit a report?"),
                   tr("¿Dónde está mi reporte?", "Where is my report?"),
                   tr("¿Qué es el SLA?", "What is the SLA?")]
    columns = st.columns(len(suggestions))
    for column, suggestion in zip(columns, suggestions):
        if column.button(suggestion, key="chat_hint_" + suggestion):
            st.session_state["chat_pending"] = suggestion
            st.rerun()

autoplay_index = st.session_state.pop("chat_autoplay", None)
for index, message in enumerate(messages):
    with st.chat_message(message["role"]):
        st.markdown(display_text(message["content"]))
        if message["role"] == "assistant":
            if message.get("provider"):
                st.caption(message["provider"] + (tr(" · respaldo", " · fallback") if message["provider"] == "Gemini" else ""))
            render_speaker(message["content"], language(), autoplay=(index == autoplay_index), labels=labels)

if st.session_state.get("chat_error"):
    st.error(st.session_state["chat_error"])

# Voice: the recording is transcribed on the server; the widget key changes afterwards so it is never sent twice.
nonce = st.session_state.setdefault("chat_audio_nonce", 0)
recording = st.audio_input(tr("O habla tu pregunta (graba y detén para enviar)", "Or speak your question (record, then stop to send)"),
                           key=f"chat_audio_{nonce}")
typed = st.chat_input(tr("Escribe tu pregunta", "Type your question"), max_chars=1500)

prompt, spoken = st.session_state.pop("chat_pending", None), False
if typed:
    prompt = typed
if recording is not None and not prompt:
    try:
        with st.spinner(tr("Transcribiendo el audio…", "Transcribing the audio…")):
            prompt = runtime.api.transcribe(recording.getvalue(), language()).strip() or None
        spoken = prompt is not None
        if prompt is None:
            st.session_state["chat_error"] = tr("No se detectó voz. Inténtalo de nuevo.", "No speech was detected. Try again.")
    except ServiceError as error:
        st.session_state["chat_error"] = (tr("No se detectó voz. Inténtalo de nuevo.", "No speech was detected. Try again.")
                                          if error.status_code == 422 else str(error))
    except AnalyticsError as error:
        st.session_state["chat_error"] = str(error)
    st.session_state["chat_audio_nonce"] = nonce + 1
    if prompt is None:
        st.rerun()

if prompt:
    st.session_state.pop("chat_error", None)
    messages.append({"role": "user", "content": prompt[:1500]})
    context = messages[-MAX_MESSAGES:]
    while len(context) > 1 and sum(len(item["content"]) for item in context) > MAX_CHARS:
        context = context[2:]
    try:
        with st.spinner(tr("Preparando la respuesta…", "Preparing a reply…")):
            reply = runtime.api.chat(language(), [{"role": item["role"], "content": item["content"]} for item in context])
    except AnalyticsError as error:
        messages.pop()
        st.session_state["chat_error"] = (tr("No se pudo obtener una respuesta. Puedes reintentar tu pregunta.",
                                             "A reply could not be retrieved. You can retry your question.")
                                          if getattr(error, "status_code", None) in (None, 503) else str(error))
    else:
        messages.append({"role": "assistant", "content": reply["reply"], "provider": reply.get("provider")})
        if spoken or read_aloud:
            st.session_state["chat_autoplay"] = len(messages) - 1
    st.rerun()

st.caption(tr("Tus mensajes se envían al proveedor de IA tras proteger datos sensibles; la voz se transcribe con Groq. "
              "El asistente no ve reportes, credenciales ni datos personales.",
              "Your messages are sent to the AI provider after sensitive data is protected; speech is transcribed with Groq. "
              "The assistant cannot see reports, credentials or personal data."))
