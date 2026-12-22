FROM python:3.11-slim-bookworm

# The release tag and commit, reported by /monitoring/health-check (set by docker-publish.yml)
ARG APP_VERSION=""
ARG APP_COMMIT=""

COPY --from=ghcr.io/astral-sh/uv:0.6.8 /uv /bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app

# Install the locked dependencies only; the service code is copied below so that
# code changes do not invalidate this layer
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

# DuckDB's postgres extension, for datasets that live in a database. It is installed
# here because the service never downloads extensions while it runs
ENV DUCKDB_EXTENSION_DIR=/app/duckdb_extensions
RUN /app/.venv/bin/python -c "import duckdb; duckdb.connect(config={'extension_directory': '/app/duckdb_extensions'}).execute('INSTALL postgres')"

COPY chat_orchestrator /app/chat_orchestrator

RUN useradd --system --uid 10001 --no-create-home app
USER 10001

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH=/app \
    APP_VERSION=${APP_VERSION} \
    APP_COMMIT=${APP_COMMIT}
EXPOSE 8000

CMD ["uvicorn", "chat_orchestrator.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
