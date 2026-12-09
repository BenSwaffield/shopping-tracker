FROM python:3.12-slim

WORKDIR /app

# tesseract-ocr brings the binary and English traineddata; needed by the
# self-hosted OCR provider (OCR_PROVIDER=tesseract).
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 5000

CMD ["python", "-u", "app.py"]
