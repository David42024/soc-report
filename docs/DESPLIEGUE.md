# Despliegue en hosting gratuito

El despliegue público usa tres servicios gratuitos. El código y los datos de ejemplo se publican en GitHub.

| Pieza | Servicio gratuito | Qué publica |
|---|---|---|
| Base de datos | [Neon](https://neon.tech) (o Supabase) | PostgreSQL gestionado. El esquema `db/schema.sql` se crea al arrancar la API |
| API + frontend | [Render](https://render.com), plan *Free* con Docker | FastAPI. También sirve el build de React en `/`; mismo dominio, sin CORS |
| Motor analítico | [Streamlit Community Cloud](https://share.streamlit.io) | `app.py` y `pages/` |
| Frontend aparte (opcional) | [Vercel](https://vercel.com) | Solo `frontend/`, configurado con `frontend/vercel.json` |

En la nube, el clasificador funciona en modo `demo` y el enrutamiento en modo `local`. LangFlow, n8n y Redis necesitan servidores propios y no tienen un plan gratuito estable. El chatbot llama directamente a Groq y Gemini con las claves del servidor.

## 1. Código y datos en GitHub

```powershell
git push -u origin replicabilidad-streamlit
```

Integra la rama en `main` con un pull request. Render y Streamlit despliegan desde `main`.

Los datos publicables ya están versionados:

- `integrations/dataset/vcdb-pilot.json`, `vcdb-pilot-exclusions.json` y `vcdb-assisted-review.json`, bajo la licencia CC BY-SA 4.0 de VCDB.
- `config/datasets.yaml`, con las huellas SHA-256 de cada fuente.

Los datos de trabajo (`tmp/`, `runs/`) quedan fuera del repositorio. Se regeneran con los scripts descritos en [REPLICABILIDAD.md](REPLICABILIDAD.md).

## 2. PostgreSQL en Neon

1. Crea un proyecto en Neon y una base llamada `soc_reports`.
2. Copia la *connection string*, por ejemplo `postgresql://usuario:clave@ep-xxx.aws.neon.tech/soc_reports?sslmode=require`.

No hace falta ejecutar SQL a mano. Al arrancar, el contenedor ejecuta `python -m backend.manage bootstrap-cloud`. Ese comando crea las tablas, los triggers de auditoría y el primer administrador.

## 3. API y frontend en Vercel (despliegue actual)

Publicado en https://soc-report-router.vercel.app. El React se sirve desde la CDN de Vercel y la API FastAPI corre como función Python (`deploy/vercel/api/index.py`) con dependencias livianas (`deploy/vercel/requirements.txt`). No incluye WeasyPrint, así que la exportación a **PDF no está disponible en Vercel**; Word y Excel sí.

Primera vez (crea el esquema y el administrador en Neon; la contraseña queda en `.venv/soc-runtime/access-vercel.json`, fuera de Git):

```powershell
$env:DATABASE_URL="postgresql://...neon.tech/neondb?sslmode=require"; $env:SOC_ADMIN_PASSWORD="<contraseña de 12+ caracteres>"; .\.venv\Scripts\python.exe -m backend.manage bootstrap-cloud
```

Variables del proyecto en Vercel (`vercel env add NOMBRE production`): `DATABASE_URL`, `JWT_SECRET`, `OPERATOR_TOKEN`, `CLASSIFIER_MODE=demo`, `ROUTER_MODE=local`, `LEGACY_OPERATOR_ENABLED=false` y, para el chatbot, `GROQ_API_KEY` y `GEMINI_API_KEY`.

El `vercel.json` de la raíz desactiva los despliegues automáticos desde GitHub: la raíz del repositorio incluye Streamlit y las dependencias de entrenamiento, que no caben en una función de Vercel. Cada versión se publica desde `.vercel-build` con la CLI:

```powershell
.\.venv\Scripts\python.exe -m scripts.build_vercel
```

```powershell
cd .vercel-build; vercel deploy --prod
```

## 3b. Alternativa: API y frontend en Render

1. En Render, abre **New → Blueprint** y elige el repositorio. Render lee el archivo `render.yaml`.
2. Completa las variables que el asistente solicita:

| Variable | Valor |
|---|---|
| `DATABASE_URL` | La URL de Neon |
| `SOC_ADMIN_PASSWORD` | Contraseña del primer administrador, de al menos 12 caracteres |
| `GROQ_API_KEY`, `GEMINI_API_KEY` | Claves del chatbot. Sin ellas, el chat muestra un error y no responde |
| `TOTP_ENCRYPTION_KEY` | Opcional, para el 2FA. Genera el valor con `python -c "import base64,secrets;print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"` |
| `CORS_ORIGINS` | Déjala vacía salvo que publiques el frontend en Vercel |

Render genera `JWT_SECRET` y `OPERATOR_TOKEN`. Al terminar, la aplicación queda en `https://soc-report-router.onrender.com`. Inicia sesión con `administrador` y crea las demás cuentas desde **Usuarios**.

El plan gratuito suspende el servicio tras 15 minutos sin tráfico, y la primera visita posterior tarda alrededor de un minuto. Antes de una demostración, abre `/health`.

Para probar la misma imagen en tu equipo, copia `deploy/cloud.env.example` como `deploy/cloud.env` y completa sus valores:

```powershell
docker build -t soc-report-router .
```

```powershell
docker run --rm -p 8000:8000 --env-file deploy/cloud.env soc-report-router
```

## 4. Motor Streamlit en Community Cloud

1. En share.streamlit.io, elige **Create app**. Indica el repositorio, la rama `main` y el archivo principal `app.py`.
2. En **Advanced settings**, selecciona Python 3.12.
3. En **Secrets**, pega el contenido de `.streamlit/secrets.toml.example`, con la URL de Render en `SOC_API_URL`. La URL debe usar HTTPS.

Streamlit instala `requirements.txt` y los paquetes del sistema de `packages.txt`. El inicio de sesión del panel lateral usa las cuentas de la API desplegada.

## 5. Frontend en Vercel (opcional)

Úsalo solo si necesitas React en un dominio aparte de la API:

1. Importa el repositorio en Vercel con **Root Directory** = `frontend`. Vercel lee `vercel.json`.
2. Crea la variable `VITE_API_URL` con la URL de Render.
3. En Render, define `CORS_ORIGINS` con la URL de Vercel, por ejemplo `https://soc-report.vercel.app`.

## Asistente con voz y bitácora en Streamlit

El motor Streamlit incluye dos páginas que usan la API desplegada (`SOC_API_URL`):

- **Bitácora de auditoría** (`pages/10_Auditoria.py`): lee `GET /api/audit`. Solo para los roles `administrador` y `auditor`. Permite filtrar por usuario, rol, módulo, acción, resultado y fechas, cargar registros anteriores y descargar un CSV.
- **Asistente SOC** (`pages/11_Asistente.py`): chat por escritura o por voz. El micrófono (`st.audio_input`) envía un WAV a `POST /api/chat/transcribir`, que lo transcribe con Groq Whisper (`CHAT_STT_MODEL`, por defecto `whisper-large-v3-turbo`). La respuesta se lee en voz alta con la síntesis del navegador, con un botón *Escuchar* y la opción *Leer las respuestas en voz alta*.
- **Tema claro / oscuro:** menú ⋮ de Streamlit → *Light*, *Dark* o *System*.

## Funciones de la práctica y dónde verlas

| Requisito | Dónde se ve |
|---|---|
| Fondo claro / oscuro | React: **Preferencias** (claro, oscuro o según el sistema). Streamlit: menú ⋮ → *Settings* → *Theme* |
| Bilingüe ES / EN | React: selector de idioma. Streamlit: control **Idioma · Language** del panel lateral |
| Chatbot por voz y escritura | React: burbuja del Asistente SOC (micrófono y altavoz; Chrome y Edge). Streamlit: página **Asistente SOC** (graba audio, transcribe con Groq y lee la respuesta) |
| Bitácora de auditoría | Rol `auditor` o `administrador` → **Auditoría** (React) o **Bitácora de auditoría** (Streamlit). Se exporta a PDF, Word, Excel o CSV |
| React + FastAPI + PostgreSQL | `frontend/`, `backend/`, Neon |
| Streamlit desplegado | URL de Streamlit Community Cloud |
