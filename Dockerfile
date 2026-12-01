# SOC Report Router: React build served by FastAPI, for free hosts that run containers (Render, Koyeb, Railway).
# Build:  docker build -t soc-report-router .
# Run:    docker run -p 8000:8000 --env-file deploy/cloud.env soc-report-router

FROM node:22-bookworm-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
# Pango/HarfBuzz and fonts are what WeasyPrint needs for the PDF exports.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt requirements.lock.txt ./
RUN pip install -r requirements.txt
COPY backend/ backend/
COPY src/ src/
COPY config/ config/
COPY db/ db/
COPY integrations/ integrations/
COPY deploy/start-api.sh deploy/start-api.sh
COPY --from=frontend /app/frontend/dist frontend/dist
RUN useradd --create-home --uid 10001 soc && mkdir -p runs .venv/soc-runtime && chown -R soc runs .venv
USER soc
ENV PORT=8000 CLASSIFIER_MODE=demo ROUTER_MODE=local LEGACY_OPERATOR_ENABLED=false
EXPOSE 8000
CMD ["sh", "deploy/start-api.sh"]
