FROM python:3.11-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    PORT=8000 HOME=/home/rag
WORKDIR /srv/rag
RUN useradd --create-home --uid 10001 rag && mkdir -p data/uploads && chown rag:rag data/uploads
COPY requirements-onnx.txt ./
COPY app/ingestion/ocr_data.py app/ingestion/
RUN python app/ingestion/ocr_data.py
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --timeout 90 --only-binary=:all: --no-compile -r requirements-onnx.txt && python -m pip check
CMD ["sh", "-c", "exec python -m uvicorn app.api.main:app --host 0.0.0.0 --port \"$PORT\" --no-access-log"]

FROM base AS onnx
ENV EMBEDDING_BACKEND=onnx
COPY app/ ./app/
USER rag

FROM base AS full
COPY requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    python -m pip install --timeout 90 --only-binary=:all: --no-compile -r requirements.txt && python -m pip check
COPY app/ ./app/
USER rag
