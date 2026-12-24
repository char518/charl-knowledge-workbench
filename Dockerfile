FROM node:22-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      nginx curl unzip tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim \
      libgl1 libglib2.0-0 libsm6 libxext6 libxrender1 \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend/ /app/backend/
COPY --from=frontend-build /frontend/dist /usr/share/nginx/html
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY docker/entrypoint.sh /entrypoint.sh
RUN rm -f /etc/nginx/sites-enabled/default \
    && mkdir -p /app/backend/data/uploads /app/backend/data \
    && groupadd -r appuser && useradd -r -g appuser -d /app appuser \
    && chown -R appuser:appuser /app/backend/data /var/log/nginx /var/lib/nginx

ENV DATA_DIR=/app/backend/data VECTOR_BACKEND=auto MILVUS_URI=http://milvus:19530 OCR_ENGINE=auto
EXPOSE 8080
VOLUME ["/app/backend/data"]
USER appuser
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s CMD curl -fsS http://127.0.0.1:8787/api/health || exit 1
ENTRYPOINT ["/entrypoint.sh"]
