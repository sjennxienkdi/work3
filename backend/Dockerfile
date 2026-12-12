FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RULES_PATH=/app/config/rules.yaml \
    DB_PATH=/app/data/review.db \
    SAMPLES_DIR=/app/samples

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --timeout 60 -r /app/requirements.txt

COPY backend/app /app/app
COPY backend/config /app/config
COPY samples /app/samples

RUN mkdir -p /app/data

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
