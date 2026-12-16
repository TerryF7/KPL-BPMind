FROM node:24-bookworm-slim AS node
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund

FROM python:3.12-slim-bookworm AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/backend PATH="/app/.venv/bin:${PATH}"

FROM base AS build
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.13 && \
    uv sync --locked --no-dev --group analytics --no-install-project
COPY backend/kpl_core backend/kpl_core
COPY scripts/check_kpl.py scripts/
RUN python scripts/check_kpl.py
COPY analytics analytics
RUN python -m analytics.web build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /app/frontend/node_modules frontend/node_modules
COPY frontend frontend
RUN cd frontend && node node_modules/vite/bin/vite.js build --mode local-app

FROM base
RUN useradd --create-home --uid 10001 bpmind && \
    install -d -m 700 -o bpmind -g bpmind /home/bpmind/.config/bpmind
COPY --from=build /app/.venv .venv
COPY --from=build /app/.cache/kpl-dataset .cache/kpl-dataset
COPY --from=build --chown=bpmind:bpmind /app/data/analytics data/analytics
COPY --from=build /app/frontend/dist frontend/dist
COPY analytics analytics
COPY backend backend
USER bpmind
EXPOSE 8080
CMD ["uvicorn", "bpmind.local:app", "--host", "0.0.0.0", "--port", "8080", "--no-proxy-headers"]
