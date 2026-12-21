# syntax=docker/dockerfile:1.7

FROM python:3.12-slim AS builder

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=netrc,target=/root/.netrc,required=false uv sync --locked --no-dev --no-install-project

COPY src ./src
COPY README.md ./
RUN --mount=type=secret,id=netrc,target=/root/.netrc,required=false uv sync --locked --no-dev


FROM python:3.12-slim AS runtime
# Links the GHCR package to this repository, so CI's GITHUB_TOKEN can push to it (no manual "Manage Actions access" step).
LABEL org.opencontainers.image.source="https://github.com/ika100/castline-worker" \
      org.opencontainers.image.description="Worker: one slot of pinned sdlc-foundry, own worktree and token, pulls its next unit from control"

# Debian security updates published after the base image was built (e.g. apt 2.6.1 → 2.6.2, CVE-2026-109518): the release
# image scan blocks fixable HIGH/CRITICAL findings, and a rebuild of the same base tag would not pick them up.
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*

# Fixed numeric IDs: Kubernetes cannot verify runAsNonRoot for a named user.
RUN groupadd -r -g 10001 app && useradd -r -u 10001 -g app -d /app -s /usr/sbin/nologin app

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/src /app/src

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request, sys; urllib.request.urlopen('http://localhost:8080/health', timeout=3); sys.exit(0)" || exit 1

CMD ["uvicorn", "castline_worker.main:app", "--host", "0.0.0.0", "--port", "8080"]
