FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN groupadd --gid 10001 training && useradd --uid 10001 --gid training --create-home training \
    && mkdir -p /app/.local /app/data && chown -R training:training /app
WORKDIR /app/backend
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY --chown=training:training backend/ /app/backend/
COPY --chown=training:training data/ /app/data/
COPY --chown=training:training .env.example /app/.env.example
USER 10001:10001
EXPOSE 8000
CMD ["sh", "-c", "python -m alembic upgrade head && python -m scripts.bootstrap && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
