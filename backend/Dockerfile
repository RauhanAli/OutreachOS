FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN useradd --create-home --uid 10001 app
COPY pyproject.toml ./
COPY app ./app
RUN pip install --upgrade pip && pip install .
COPY alembic.ini ./
COPY alembic ./alembic
COPY evals ./evals
USER app
EXPOSE 8000
# Railway/Render inject $PORT. The same image runs the worker with a different start command.
# Client IPs come from X-Forwarded-For per TRUSTED_PROXY_COUNT (see app/api/deps.py:client_ip), not from uvicorn's
# proxy-header rewriting, which would trust the client-controlled leftmost entry.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
