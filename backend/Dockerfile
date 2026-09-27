FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app/backend

COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY data/reference/eufy_service/s1_pro.json /app/data/reference/eufy_service/s1_pro.json
RUN pip install --no-cache-dir .

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && python -m app.manage ingest --catalog-only && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
