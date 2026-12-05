FROM python:3.11-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8050

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgdal-dev gdal-bin curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY openalbedo ./openalbedo
COPY scripts ./scripts

RUN pip install --no-cache-dir -e .

RUN mkdir -p /app/data/sovereign_tiles

# Persist generated/hydrated geospatial data across container restarts.
VOLUME ["/app/data"]

EXPOSE 8050

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -f http://localhost:8050/health || exit 1

CMD ["python", "-m", "uvicorn", "openalbedo.api.app:app", "--host", "0.0.0.0", "--port", "8050"]
