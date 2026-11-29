FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /uvx /bin/

WORKDIR /app

# Create non-root user for runtime least privilege
RUN groupadd --system appgroup && useradd --system --gid appgroup --create-home appuser

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY alembic.ini ./
COPY alembic ./alembic
COPY src ./src

RUN uv sync --frozen --no-dev --no-editable && chown -R appuser:appgroup /app

USER appuser

EXPOSE 8000

CMD ["uvicorn", "product_intelligence.main:app", "--host", "0.0.0.0", "--port", "8000"]
