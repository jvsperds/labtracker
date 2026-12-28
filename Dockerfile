FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

# Deterministic local extraction stack (zero AI/external APIs):
# - poppler-utils: pdftotext -layout (text PDFs) and pdftoppm (300 DPI rasterization for scanned PDFs)
# - tesseract-ocr + tesseract-ocr-eng: local OCR with TSV bounding-box table reconstruction
# - qpdf: robust decryption for password-protected patient portal PDFs
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        poppler-utils \
        tesseract-ocr \
        tesseract-ocr-eng \
        qpdf \
        gosu \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN chmod +x /usr/local/bin/docker-entrypoint.sh \
    && sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
    && mkdir -p /data \
    && useradd -r -u 10001 appuser \
    && chown -R appuser:appuser /app /data

EXPOSE 8000

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
