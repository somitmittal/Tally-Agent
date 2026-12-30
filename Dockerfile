# TallyBridge AI / Bridge AI — hosted server image.
# The connector agent is NOT in this image: it runs on the customer's
# Tally machine (python -m connector_agent run --executor tally).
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
RUN useradd --create-home --uid 10001 bridge \
    && mkdir -p /data/workspaces \
    && chown -R bridge:bridge /app /data
USER bridge
VOLUME ["/data"]
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health', timeout=4)"

CMD ["python", "web/server.py"]
