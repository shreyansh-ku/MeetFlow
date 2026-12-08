FROM node:24-slim AS frontend-build

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime

ENV UV_LINK_MODE=copy \
    HF_HOME=/opt/huggingface \
    BACKUP_PATH=/data/backups \
    PATH="/app/backend/.venv/bin:$PATH"

WORKDIR /app/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN pip install --no-cache-dir uv \
    && uv sync --frozen --no-dev
RUN useradd --create-home --uid 1000 meetflow \
    && mkdir -p /data /opt/huggingface /app/scripts \
    && chown meetflow:meetflow /data /opt/huggingface /app/scripts
COPY --chown=meetflow:meetflow backend/app ./app
COPY --chown=meetflow:meetflow backend/scripts ./scripts
COPY --chown=meetflow:meetflow scripts/backup_sqlite.py /app/scripts/backup_sqlite.py
COPY --from=frontend-build --chown=meetflow:meetflow /app/frontend/dist /app/frontend/dist

USER meetflow
RUN HF_HOME=/opt/huggingface uv run python -c \
    "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')" \
    && python -c "import torch; assert torch.__version__.endswith('+cpu'), torch.__version__"

EXPOSE 7860
CMD ["sh", "-c", "if [ -z \"${DATABASE_PATH:-}\" ]; then if [ -w /data ]; then export DATABASE_PATH=/data/meetflow.db; else export DATABASE_PATH=/tmp/meetflow.db; fi; fi; exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
