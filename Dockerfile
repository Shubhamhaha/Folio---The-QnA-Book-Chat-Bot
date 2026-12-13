FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ENV VITE_API_URL=""
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 TOKENIZERS_PARALLELISM=false \
    FOLIO_STATIC_DIR=/app/web
WORKDIR /app
COPY backend/requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.11.0' && \
    pip install -r requirements.txt 'transformers==4.57.6'
RUN groupadd --gid 10001 folio && useradd --uid 10001 --gid folio --create-home folio && \
    install -d -o folio -g folio /var/data
COPY --chown=folio:folio backend/app ./app
COPY --chown=folio:folio backend/main.py backend/start_container.py ./
COPY --from=web /web/dist ./web
EXPOSE 10000
CMD ["python", "start_container.py"]
