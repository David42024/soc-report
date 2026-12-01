"""Audit log page, text/voice assistant page and their API client calls."""
import json
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from streamlit.testing.v1 import AppTest

from src.data.catalog import DatasetCatalog
from src.inference.services import Session, SocApi, User
from src.training.experiments import RunRegistry
from src.utils.config import PROJECT_ROOT, load_config
from src.utils.errors import ServiceError
from src.utils.speech import _script_json, display_text, speakable_text
from src.utils.streamlit_runtime import Runtime, _inventory
from src.utils.tasks import TaskRunner

TOKEN = "private-test-token"
AUDIT_ROWS = [
    {"id": f"0000000{i}-aaaa-bbbb-cccc-000000000000", "user_id": "11111111-2222-3333-4444-555555555555",
     "username": "administrador" if i % 2 else None, "role": "administrador", "action": "POST", "module": "/api/auth/login",
     "ip": "127.0.0.1", "occurred_at": "2026-12-01T17:49:26+00:00", "phase": "exit", "status_code": 200,
     "entity_id": None, "request_id": "24946199-509f-4339-a27e-985a6f29d443", "outcome": "completado"}
    for i in range(1, 4)
]


class Backend:
    """Records what the Streamlit client sends and answers like the FastAPI service."""

    def __init__(self):
        self.requests = []
        self.chat_status = 200
        self.stt = httpx.Response(200, json={"text": "¿Cómo envío un reporte?", "provider": "Groq"})

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/api/audit"):
            if request.headers.get("Authorization") != f"Bearer {TOKEN}":
                return httpx.Response(401)
            return httpx.Response(200, json=AUDIT_ROWS)
        if path.endswith("/api/chat/transcribir"):
            return self.stt
        if path.endswith("/api/chat"):
            if self.chat_status != 200:
                return httpx.Response(self.chat_status, json={"detail": "x"})
            last = json.loads(request.content)["messages"][-1]["content"]
            return httpx.Response(200, json={"reply": f"Respuesta a: {last}", "provider": "Groq"})
        return httpx.Response(404)


@pytest.fixture
def backend():
    return Backend()


@pytest.fixture
def ui(backend, monkeypatch):
    config = load_config().model_copy(update={"runs_dir": "tmp/analytics-tests/" + uuid4().hex})
    api = SocApi(config.api, transport=httpx.MockTransport(backend))
    runner = TaskRunner(config.ui.workers)
    runtime = Runtime(config, api, DatasetCatalog(config, api), RunRegistry(config), runner, _inventory)
    monkeypatch.setattr("src.utils.streamlit_runtime.get_runtime", lambda: runtime)
    yield runtime
    runner.close()


def session(role):
    return Session(token=SecretStr(TOKEN), user=User(id="u", username=role, role=role, active=1),
                   expires_at=datetime.now(timezone.utc) + timedelta(hours=1), checked_at=monotonic())


def open_page(page, role=None):
    app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=20)
    if role:
        app.session_state["auth_session"] = session(role)
    app.run().switch_page(page).run()
    return app


@pytest.mark.parametrize("role", ["auditor", "administrador"])
def test_audit_page_lists_records_with_names_and_short_ids(ui, backend, role):
    app = open_page("pages/10_Auditoria.py", role)
    assert not app.exception
    rows = app.dataframe[0].value
    assert len(rows) == 3
    assert set(rows["Usuario"]) == {"administrador", "11111111"}
    assert set(rows["Solicitud"]) == {"24946199"}
    request = next(item for item in backend.requests if item.url.path.endswith("/api/audit"))
    assert request.url.params["limit"] == "100" and "usuario" not in request.url.params
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.parametrize("role", [None, "analista", "solicitante"])
def test_audit_page_requires_the_audit_permission(ui, backend, role):
    app = open_page("pages/10_Auditoria.py", role)
    assert not app.exception
    assert not app.dataframe
    assert not any(item.url.path.endswith("/api/audit") for item in backend.requests)


def test_audit_filters_are_sent_to_the_api(ui, backend):
    app = open_page("pages/10_Auditoria.py", "auditor")
    app.text_input[0].set_value("administrador")
    app.selectbox[0].select("auditor")
    app.button[0].click()
    app.run()
    assert not app.exception
    query = [item for item in backend.requests if item.url.path.endswith("/api/audit")][-1].url.params
    assert query["usuario"] == "administrador" and query["rol"] == "auditor"


def test_assistant_answers_and_keeps_alternating_history(ui, backend):
    app = open_page("pages/11_Asistente.py")
    app.chat_input[0].set_value("¿Cómo envío un reporte?").run()
    assert not app.exception
    assert [message.name for message in app.chat_message] == ["user", "assistant"]
    assert "Respuesta a: ¿Cómo envío un reporte?" in str(app.chat_message[1].markdown[0].value)
    app.chat_input[0].set_value("¿Y los plazos?").run()
    sent = json.loads([r for r in backend.requests if r.url.path.endswith("/api/chat")][-1].content)
    assert [item["role"] for item in sent["messages"]] == ["user", "assistant", "user"]
    assert sent["language"] == "es"


def test_assistant_failure_keeps_conversation_valid_and_shows_retry_message(ui, backend):
    backend.chat_status = 503
    app = open_page("pages/11_Asistente.py")
    app.chat_input[0].set_value("hola").run()
    assert not app.exception
    assert app.error and "reintentar" in app.error[0].value
    assert not app.chat_message or all(message.name != "user" for message in app.chat_message)
    backend.chat_status = 200
    app.chat_input[0].set_value("hola otra vez").run()
    sent = json.loads([r for r in backend.requests if r.url.path.endswith("/api/chat")][-1].content)
    assert [item["role"] for item in sent["messages"]] == ["user"]


def test_assistant_reads_the_language_selected_in_the_sidebar(ui, backend):
    app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=20)
    app.session_state["ui_language"] = "en"
    app.run().switch_page("pages/11_Asistente.py").run()
    app.chat_input[0].set_value("hello").run()
    sent = json.loads([r for r in backend.requests if r.url.path.endswith("/api/chat")][-1].content)
    assert sent["language"] == "en"


def test_transcribe_posts_wav_bytes_and_maps_errors(settings):
    seen = {}

    def respond(request):
        seen["body"], seen["type"], seen["language"] = request.content, request.headers["Content-Type"], request.url.params["language"]
        return httpx.Response(200, json={"text": "hola"})

    api = SocApi(settings.api, transport=httpx.MockTransport(respond))
    wav = b"RIFF\x00\x00\x00\x00WAVEdata"
    assert api.transcribe(wav, "en") == "hola"
    assert seen == {"body": wav, "type": "audio/wav", "language": "en"}
    failing = SocApi(settings.api, transport=httpx.MockTransport(lambda request: httpx.Response(422, json={"detail": "x"})))
    with pytest.raises(ServiceError) as error:
        failing.transcribe(wav, "es")
    assert error.value.status_code == 422


def test_speech_helpers_clean_markdown_and_escape_script_content():
    assert speakable_text("## Plazos\n- **Respuesta**: 4 h\n- Ver [bitácora](/x) y `audit_log`") == "Plazos Respuesta: 4 h Ver bitácora y audit_log"
    assert display_text("Mira ![pixel](https://tracker.example/p.gif) ahora") == "Mira pixel ahora"
    assert "</script>" not in _script_json("hola </script><script>alert(1)</script>")
