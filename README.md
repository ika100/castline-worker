# castline-worker

> [!WARNING]
> **Under construction, not ready for use.** Castline is being built in the open; nothing here works end to end yet.
> There is **no license yet**: the code is visible but not licensed for reuse. A license follows once milestone M1 works.

**The worker of [Castline](https://ika100.github.io/castline-gitops/)**, which runs sdlc-foundry on a server you own.
Each replica is one remote slot of the sdlc-foundry dispatcher that runs in
[castline-control](https://github.com/ika100/castline-control). A worker:

- claims one unit from control and builds it with a pinned sdlc-foundry release, in a fresh container that is used for
  that one unit only;
- pushes only with the short-lived token control mints for that unit, and reaches only allowlisted hosts through the
  egress proxy;
- reports the outcome, cost and run record back to control, and ends its build before the unit's lease runs out.

- **Website:** https://ika100.github.io/castline-gitops/ ([vision](https://ika100.github.io/castline-gitops/vision/),
  [repositories](https://ika100.github.io/castline-gitops/repositories/))
- **System repo:** [ika100/castline-gitops](https://github.com/ika100/castline-gitops) holds the specs, the plan, every
  Kubernetes manifest and the installer. This repo only builds and publishes the container image
  `ghcr.io/ika100/castline-worker`.
- **What this repo builds for M1:** the `castline-worker` section of
  [plan 001](https://github.com/ika100/castline-gitops/blob/main/docs/plan/001-m1-one-owner-s-server.md#castline-worker--worker-is-one-remote-dispatcher-slot-that-builds-one-claimed-unit-per-container-life-isolated-and-reports-back),
  against [spec 001](https://github.com/ika100/castline-gitops/blob/main/docs/specs/001-m1-one-owner-s-server/spec.md).
- **Status:** not built yet. The build starts once sdlc-foundry releases the dispatcher pieces Castline relies on; until
  then this is the sdlc-foundry service template.

Owned by @ika100.

## Quick start

```bash
devbox shell                  # enter the dev environment
devbox run quality            # ruff + mypy
devbox run test               # pytest with coverage
devbox run -- uv run uvicorn castline_worker.main:app --reload --port 8080
```

Then `curl http://localhost:8080/ping`.

## Conventions

- Config from environment variables only
- `/health` (liveness) and `/ready` (readiness) on every HTTP service
- Structured JSON logging
- `devbox run <script>` is the only sanctioned entry point for tooling

See `CLAUDE.md` for the full agent workflow and `devbox.json` for the canonical recipes.

## Deploy

| Target | Command |
|---|---|
| Staging / prod | Open a PR in the platform gitops repo or `/instance:promote castline-worker --to <env>` |

Image: `ghcr.io/ika100/castline-worker` — built and tagged automatically by CI.
