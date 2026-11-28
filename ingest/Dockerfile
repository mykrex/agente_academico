# Se construye desde la raíz del repo (ver .dockerignore) para poder copiar el contrato Chunk.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/cache/hf
WORKDIR /app

# torch CPU primero: el de PyPI para Linux arm64 trae ~3 GB de librerías CUDA que aquí no sirven
# (Docker en macOS no tiene GPU). Par torch/torchvision compatible del índice CPU de PyTorch.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
    torch==2.14.1 torchvision==0.29.1

COPY ingest/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app/schemas.py ingest/ingest.py ./

CMD ["python", "ingest.py"]
