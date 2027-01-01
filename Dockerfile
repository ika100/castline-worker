# syntax=docker/dockerfile:1.7

# devbox, for the nix stage (which checks it against the checksums there) and the runtime image. DEVBOX_USE_VERSION
# holds it: without that, devbox replaces itself with the newest release at its first run and once a day after that.
ARG DEVBOX_VERSION=0.23.2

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

# devbox + single-user Nix with the platform template's toolchain (sdlc-foundry's `cplat quiet` runs
# `devbox run <script>`). The store is garbage-collected to what the seed project needs and copied into
# the runtime image at /opt/nix-seed; the worker fills the pod's writable /nix volume from it at start.
FROM debian:bookworm-slim AS nix
# Change a version together with its checksums: devbox's from the GitHub release assets, Nix's from
# releases.nixos.org/nix/nix-<version>/install.sha256 (that script checks the tarball it downloads).
ARG NIX_VERSION=2.28.3
ARG NIX_INSTALL_SHA256=46b8d7165dceb471f4346366b3a93f1009407b99729b843b8664918f4cc800a0
ARG DEVBOX_VERSION
ENV DEVBOX_USE_VERSION=$DEVBOX_VERSION
ARG DEVBOX_SHA256_AMD64=79ad11e308b71f2fc454892771f2288fe40638c683fa3cd20a46be75669ca03a
ARG DEVBOX_SHA256_ARM64=d9f8674323346cbdf23e93cc91da93fe778816b216bd74e1113b956accf45b13
# The commit of devbox's release tag (git ls-remote, the ^{} line) and that commit's tree.
ARG DEVBOX_COMMIT=39b4e4f84b695abfa3d3a81a62474cbc2ff6cc3d
ARG DEVBOX_TREE=255b1ce516049ef4dd4fbe951863dc10e07593f7
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils git sqlite3 \
    && rm -rf /var/lib/apt/lists/*
RUN groupadd -r -g 10001 app && useradd -r -u 10001 -g app -d /app -m -s /bin/bash app \
    && mkdir -m 0755 /nix && chown app:app /nix
RUN arch="$(dpkg --print-architecture)" \
    && case "$arch" in amd64) sum="$DEVBOX_SHA256_AMD64" ;; arm64) sum="$DEVBOX_SHA256_ARM64" ;; *) exit 1 ;; esac \
    && curl -fsSL "https://github.com/jetify-com/devbox/releases/download/${DEVBOX_VERSION}/devbox_${DEVBOX_VERSION}_linux_${arch}.tar.gz" -o /tmp/devbox.tar.gz \
    && echo "$sum  /tmp/devbox.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/devbox.tar.gz -C /usr/local/bin devbox && rm /tmp/devbox.tar.gz \
    && devbox version
USER app
ENV USER=app HOME=/app
RUN curl -fsSL "https://releases.nixos.org/nix/nix-${NIX_VERSION}/install" -o /tmp/install-nix \
    && echo "$NIX_INSTALL_SHA256  /tmp/install-nix" | sha256sum -c - \
    && sh /tmp/install-nix --no-daemon --no-channel-add --no-modify-profile \
    && rm /tmp/install-nix
ENV PATH="/app/.nix-profile/bin:$PATH"
COPY --chown=app:app docker/devbox-seed /app/devbox-seed
COPY --chmod=755 docker/pin-devbox-ref.sh /usr/local/bin/pin-devbox-ref.sh
# The tag's commit is pinned, not asked from GitHub's rate-limited API; tarball-ttl keeps that answer valid
# in the pod. The garbage collection removes the answer and the nixpkgs sources, so pin and run once more
# without .devbox: the store and the fetch cache then hold everything a fresh clone needs. Without that
# each unit downloads about 1.8 GB of sources again.
# devbox patches Python with a program of its own, and repeats that for every repo whose package list differs from the
# seed's. The collection would remove that program, and a unit then compiles devbox from source, which fails behind the
# egress proxy (castline-control#22, 2027-01-01). So it gets a root of its own and stays in the store.
# Its file is replaced by the checksummed release of the same version from above: nixpkgs builds it with an older Go, which
# the image scan reports. Nix does not hash a store path again when it uses it.
RUN mkdir -p /app/.config/nix && echo "tarball-ttl = 315360000" > /app/.config/nix/nix.conf
RUN cd /app/devbox-seed \
    && pin="pin-devbox-ref.sh $DEVBOX_VERSION $DEVBOX_COMMIT $DEVBOX_TREE" \
    && $pin && devbox run ok \
    && nix-store --add-root /nix/var/nix/gcroots/castline-devbox \
         --realise "$(ls -d /nix/store/*-devbox-"$DEVBOX_VERSION")" >/dev/null \
    && nix-collect-garbage -d >/dev/null 2>&1 \
    && rm -rf .devbox .venv \
    && $pin && devbox run ok \
    && kept="$(ls -d /nix/store/*-devbox-"$DEVBOX_VERSION")/bin" \
    && chmod u+w "$kept" && rm "$kept/devbox" && cp /usr/local/bin/devbox "$kept/devbox" && chmod 555 "$kept/devbox" "$kept" \
    && "$kept/devbox" version \
    && mkdir -p /app/nix-bin && ln -s "$(readlink -f /app/.nix-profile/bin)"/* /app/nix-bin/ \
    && du -sh /nix/store
# The nixpkgs sources carry three published example keys (a NixOS test host, libcamera's image signing, a patch for
# Haskell's openssl-streams). No tool here evaluates those files, and the release scan rightly blocks private keys in an
# image, so they are taken out instead of excepted. Nix does not hash a store path again when it uses it.
RUN for file in nixos/modules/profiles/keys/ssh_host_ed25519_key pkgs/by-name/li/libcamera/ipa-priv-key.pem \
        pkgs/development/haskell-modules/patches/openssl-streams-cert.patch; do \
      for path in /nix/store/*-source/"$file"; do \
        [ -e "$path" ] || continue; \
        dir="$(dirname "$path")"; chmod u+w "$dir" && rm "$path" && chmod u-w "$dir" || exit 1; \
      done; \
    done
# In the runtime image the seed belongs to root and the worker (uid 10001) copies Nix's database from it.
RUN chmod -R a+rX /nix/var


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

# devbox and the seed Nix store (see the nix stage). /nix is an empty mount point here: the pod mounts a
# writable volume on it, which the worker fills from /opt/nix-seed (castline_worker.nix_seed), mostly with
# links to it. So the seed belongs to root: a unit runs as uid 10001 and must not be able to change it. The
# nix binaries are links into the store, so they resolve once /nix is filled.
ARG DEVBOX_VERSION
ENV DEVBOX_USE_VERSION=$DEVBOX_VERSION
COPY --from=nix /usr/local/bin/devbox /usr/local/bin/devbox
COPY --from=nix --chown=0:0 /nix /opt/nix-seed
COPY --from=nix --chown=10001:10001 /app/.cache /opt/nix-home-seed/.cache
COPY --from=nix --chown=10001:10001 /app/.config/nix /opt/nix-home-seed/.config/nix
COPY --from=nix /app/nix-bin/ /usr/local/bin/
RUN mkdir -m 0755 /nix && chown 10001:10001 /nix \
    && /app/.venv/bin/python -m castline_worker.nix_seed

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
