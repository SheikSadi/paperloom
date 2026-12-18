FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    STORAGE=local \
    DATA_DIR=/app/data \
    PORT=8080

RUN apt-get update \
    && apt-get install -y --no-install-recommends gosu \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 --shell /usr/sbin/nologin paperloom

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra gcp

COPY app ./app
COPY docker-entrypoint.sh /entrypoint.sh
RUN chmod 755 /entrypoint.sh \
    && mkdir -p /app/data \
    && chown -R paperloom:paperloom /app
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8080
# Start as root only long enough for the entrypoint to chown the local data
# volume. It then execs uvicorn as paperloom, which is the Cloud Run process.
ENTRYPOINT ["/entrypoint.sh"]
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]
