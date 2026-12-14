FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY pyproject.toml ./
COPY thrift_ai ./thrift_ai
RUN pip install --no-cache-dir .

COPY alembic.ini ./
COPY migrations ./migrations
COPY evals ./evals

EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn thrift_ai.proxy.main:app --host 0.0.0.0 --port 8000"]
