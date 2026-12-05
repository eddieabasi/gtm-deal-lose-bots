FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /uvx /bin/

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PORT=8080

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY gtm_agents ./gtm_agents
COPY evals ./evals
COPY langgraph.json ./

RUN uv sync --frozen --no-dev \
    && mkdir -p /app/data \
    && useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app

USER appuser
EXPOSE 8080

CMD ["uv", "run", "--no-dev", "gtm-serve"]
