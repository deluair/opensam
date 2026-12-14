# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# OpenSAM — clean-room US regional Input-Output & SAM engine
#
# Multi-stage build: dependencies are resolved in a throwaway build stage so
# the final image ships only a slim Python 3.12 + uv runtime with a relocatable
# virtualenv. Federal artifacts (BEA/BLS/Census/BTS) persist in /app/data.
# ---------------------------------------------------------------------------

# ---- Stage 1: build --------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS build

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Manifest-only copy so dependency resolution is cached across source edits.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Source + static assets, then install the project itself (editable).
COPY src ./src
COPY web ./web
COPY llms.txt ./
RUN uv sync --frozen --no-dev

# ---- Stage 2: runtime ------------------------------------------------------
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS runtime

WORKDIR /app

COPY --from=build /app/.venv ./.venv
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY web ./web
COPY llms.txt ./

ENV PATH="/app/.venv/bin:$PATH" \
    VIRTUAL_ENV="/app/.venv"

# Persistent federal artifacts (BEA/BLS/Census/BTS) live here.
RUN mkdir -p /app/data
VOLUME ["/app/data"]

EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8090/api/v1/health', timeout=5).status == 200 else 1)"

CMD ["uv", "run", "opensam", "serve", "--host", "0.0.0.0", "--port", "8090"]
