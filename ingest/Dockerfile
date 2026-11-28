FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

RUN pip install --no-cache-dir opensearch-py==3.2.0

COPY ingest.py .

CMD ["python", "ingest.py"]
