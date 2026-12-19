# Dataviv OCR: Tesseract 5 with English and Hindi, behind the small HTTP API in server.py (gap C11).
#   docker build -t dataviv-ocr docker/ocr
#   docker run -p 8884:8884 dataviv-ocr        then DATAVIV_OCR_URL=http://localhost:8884
FROM python:3.12.8-slim-bookworm

RUN apt-get update \
 && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin poppler-utils \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir fastapi==0.115.6 uvicorn==0.34.0 python-multipart==0.0.20 \
 && groupadd --system --gid 10002 ocr \
 && useradd --system --uid 10002 --gid ocr --home-dir /srv --shell /usr/sbin/nologin ocr

WORKDIR /srv
COPY server.py ./
USER ocr
EXPOSE 8884
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8884/health', timeout=4)"]
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8884", "--workers", "2"]
