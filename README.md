# castline-worker

> [!WARNING]
> **Under construction, not ready for use.** Castline is being built in the open; nothing here works end to end yet.
> There is **no license yet**: the code is visible but not licensed for reuse. A license follows once milestone M1 works.

Worker: one slot of pinned sdlc-foundry, own worktree and token, pulls its next unit from control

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
