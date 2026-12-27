# syntax=docker/dockerfile:1.7

FROM python:3.12-slim AS builder

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN --mount=type=secret,id=netrc,target=/root/.netrc,required=false uv sync --locked --no-dev --no-install-project

COPY src ./src
COPY README.md ./
RUN --mount=type=secret,id=netrc,target=/root/.netrc,required=false uv sync --locked --no-dev


FROM node:22-bookworm-slim AS claude-cli
# Node LTS and the pinned Claude Code CLI; the runtime stage copies the result.
ARG CLAUDE_CODE_VERSION=2.1.311
RUN npm install -g --include=optional --prefix /opt/claude "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" && npm cache clean --force


# gh: the pinned release's build command needs it (`cplat pr open`, and build-claim asks GitHub for
# the unit's pull request); from GitHub's apt repo like castline-control, one static binary copied over.
FROM debian:bookworm-slim AS gh-cli
ARG GH_VERSION_GLOB="2.*"
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl \
    && curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends "gh=${GH_VERSION_GLOB}" \
    && rm -rf /var/lib/apt/lists/*

FROM python:3.12-slim AS runtime
# Links the GHCR package to this repository, so CI's GITHUB_TOKEN can push to it (no manual "Manage Actions access" step).
LABEL org.opencontainers.image.source="https://github.com/ika100/castline-worker" \
      org.opencontainers.image.description="Worker: one slot of pinned sdlc-foundry, own worktree and token, pulls its next unit from control"

# Debian security updates published after the base image was built (e.g. apt 2.6.1 → 2.6.2, CVE-2026-109518): the release
# image scan blocks fixable HIGH/CRITICAL findings, and a rebuild of the same base tag would not pick them up.
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Fixed numeric IDs: Kubernetes cannot verify runAsNonRoot for a named user.
RUN groupadd -r -g 10001 app && useradd -r -u 10001 -g app -d /app -s /usr/sbin/nologin app

WORKDIR /app

COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder --chown=app:app /app/src /app/src

COPY --from=claude-cli /usr/local/bin/node /usr/local/bin/node
COPY --from=claude-cli /opt/claude /opt/claude
RUN ln -s /opt/claude/bin/claude /usr/local/bin/claude

COPY --from=gh-cli /usr/bin/gh /usr/local/bin/gh

# Test-only fake model (castline_worker.fake_model): not on PATH; the worker puts this directory
# first on the build command's PATH only when CASTLINE_FAKE_MODEL=1 and its ACK names the claim's repo.
COPY --chmod=755 docker/fake-model/claude /app/fake-model/claude

# cplat runs its platform scripts through uv: the same binary the builder stage installed.
COPY --from=builder /usr/local/bin/uv /usr/local/bin/uv

# The release of sdlc-foundry lives in one file: installed here, read at runtime for the checks report.
COPY sdlc-foundry.version /app/sdlc-foundry.version
COPY docker/install-sdlc-foundry.sh /usr/local/bin/install-sdlc-foundry.sh
RUN bash /usr/local/bin/install-sdlc-foundry.sh /app/sdlc-foundry.version \
    && chown -R 10001:10001 /app/.claude /app/sdlc-foundry /app/.cache

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    CPLAT_PLATFORM=/app/sdlc-foundry \
    PORT=8080

USER 10001:10001

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request, sys; urllib.request.urlopen('http://localhost:8080/health', timeout=3); sys.exit(0)" || exit 1

CMD ["uvicorn", "castline_worker.main:app", "--host", "0.0.0.0", "--port", "8080"]
