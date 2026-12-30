# TallyBridge AI / Bridge AI — hosted server image.
# Stage 1 builds the single-file Windows connector exe (Go, cross-
# compiled) so the site serves a real .exe download; it runs on the
# customer's Tally machine, never in this image.
FROM golang:1.22-bookworm AS connector-build
WORKDIR /src
COPY connector_agent/go/ ./
RUN CGO_ENABLED=0 GOOS=windows GOARCH=amd64 go build -trimpath \
      -ldflags="-s -w" -o /TallyBridge-Connector.exe .

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 \
    PORT=8080 \
    TALLYBRIDGE_HOSTED=1 \
    PLATFORM_DB_PATH=/data/platform.db \
    PLATFORM_SETTINGS_PATH=/data/settings.json \
    TALLYBRIDGE_WORKSPACES_DIR=/data/workspaces

WORKDIR /app
# opencv-python (via rapidocr-onnxruntime) needs libGL/glib at import
# time; python:*-slim ships neither, which silently disabled OCR.
RUN apt-get update \
    && (apt-get install -y --no-install-recommends libgl1 libglib2.0-0t64 \
        || apt-get install -y --no-install-recommends libgl1 libglib2.0-0) \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
COPY --from=connector-build /TallyBridge-Connector.exe web/static/downloads/TallyBridge-Connector.exe
RUN useradd --create-home --uid 10001 bridge \
    && mkdir -p /data/workspaces \
    && chown -R bridge:bridge /app /data
USER bridge
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health', timeout=4)"

CMD ["python", "web/server.py"]
