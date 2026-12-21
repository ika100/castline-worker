# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

**castline-worker** — Worker: one slot of pinned sdlc-foundry, own worktree and token, pulls its next unit from control

Owned by @ika100. Python module: `castline_worker`. Container image: `ghcr.io/ika100/castline-worker`.

## Development Environment

This project uses [devbox](https://www.jetify.com/devbox) to manage the dev environment (`devbox shell`).

Canonical `devbox run` scripts (configured in `devbox.json`):

| Script | Purpose |
|---|---|
| `test` | Full pytest run with coverage (`--cov=castline_worker --cov-report=term-missing`) |
| `test-fast` | Quick pytest run without coverage |
| `lint` | `ruff check` + `ruff format --check` |
| `lint-fix` | `ruff check --fix` + `ruff format` |
| `typecheck` | `mypy .` |
| `quality` | `lint` then `typecheck` — the gate CI runs |
| `audit` | `pip-audit` on `uv.lock` |
| `secrets-scan` | `detect-secrets-hook` against `.secrets.baseline.json` |
| `bandit` | `bandit -q` on `src/` and each workspace member's `src/`; fails when there is none |
| `security` | `audit` + `secrets-scan` + `bandit` |
| `secrets-baseline` | refresh `.secrets.baseline.json` with fixed flags, stage it (`git add`) and print the new or moved entries to audit (never run `detect-secrets scan` by hand) |
| `ci` | `quality` + `test` + `security`: the gates CI runs, then `ci-extra` when your repo defines it; run it before every push |
| `image-build` | Build local container image `castline-worker:scan` |
| `image-scan` | `trivy image --severity CRITICAL,HIGH` against `castline-worker:scan`; CI reads the accepted findings in `.trivyignore.yaml` (reason, expiry at most 30 days ahead) |

**Rule for every agent (human, CI, and AI): never call `ruff`, `mypy`, `pytest`, `pip-audit`, `detect-secrets`, `trivy`, `bandit`, `pip`, or `uv add` directly. Always go through `devbox run <script>`.**

## Claude Code agents

**Install the plugins once.** `.claude/settings.json` only enables them: a plugin installed at project scope for another directory does not count here, and without them `cplat` is not on the PATH and the slash commands are missing. Install them once at user scope (it leaves `.claude/settings.json` as it is; first `claude plugin marketplace add ika100/sdlc-foundry` when `claude plugin marketplace list` lacks it), then start a new Claude Code session; `cplat component ready` confirms them:

```bash
for p in component api instance issue platform svc shared; do claude plugin install "$p@sdlc-foundry"; done
```

Agents and slash commands come from the [`ika100/sdlc-foundry`](https://github.com/ika100/sdlc-foundry) marketplace, enabled in `.claude/settings.json`; each command's description says what it does. Read the platform's `docs/AGENTS.md` for the full orchestration model.

### Spec first

A feature starts with a spec, not code ([ADR-026](https://github.com/ika100/sdlc-foundry/blob/main/docs/adr/026-feature-specs.md)): `/component:spec <description>` writes `docs/specs/<NNN>-<slug>/spec.md` with acceptance criteria `AC-<NNN>.<n>` and asks you its open questions; approve it (`/component:spec approve <NNN>`), plan it (`/component:plan <NNN>`), then build it (`/component:build <NNN>`): acceptance tests are written from the criteria first and fail, the code makes them pass, a reviewer checks the result against the spec, and the PR lists every criterion. Tests that name a criterion are the spec in code: never weaken them; change the spec instead (`/component:spec --amend <NNN> <change>`). `/component:spec --all` shows where each spec stands; `devbox run spec-check` validates every spec and traces built ones to their tests (also the warn-only `specs` CI workflow). Small changes and bug fixes (`/component:fix`) need no spec, but stop when they would change a criterion.

## Feature Branch Workflow

Branch prefixes: `feature/`, `fix/`, `chore/`, `docs/`, `refactor/`, `release/`. Slugs: lowercase, hyphens, ≤40 chars.

Main is protected. All changes via PR. Required CI checks: `quality`, `test`, `security`, `pr-title`, `docker`.

PR title format: `<type>(<optional-scope>): <description ≤72 chars>`. Valid types: `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `chore`, `ci`, `build`, `revert`.

## Where your additions go

Updates (`/platform:update`) overwrite the skeleton files below. Put your own work next to them, where an update keeps it:

| Updates overwrite | Your additions go in |
|---|---|
| the template's recipes in `devbox.json` (including `ci`) | gates: the `ci-extra` recipe (`devbox run ci` and the `ci-extra` CI check run it); other tools: recipes of your own in `devbox.json` (kept) |
| `.github/workflows/ci.yml` | a workflow file of your own in `.github/workflows/` |
| `.claude/settings.json` | your own permission entries (allow, ask, deny) in it; they are kept |
| `CLAUDE.md` | `docs/project-notes.md` (guidance, deliberate deviations from the skeleton) |
| other skeleton files (Dockerfile, lint config ...) | nowhere: propose the change to the platform (`/issue:report`) |

CI runs every job on `ubuntu-latest` unless the repository variable `CI_RUNNER` names a runner label. Set it when jobs stay queued without starting (a GitHub Enterprise host whose organization provides its own runners) or for self-hosted runners: `gh variable set CI_RUNNER --body <label>`; `cplat platform doctor` reminds you on such a host ([self-hosted runners](https://github.com/ika100/sdlc-foundry/blob/main/docs/self-hosted-runners.md)).

## Conventions

- **Config:** read exclusively from environment variables
- **HTTP services:** expose `/health` and `/ready` endpoints
- **Logging:** structured JSON via structlog
- **Tests:** pytest, in `tests/`, fixtures in `conftest.py`
- **Docs:** feature specs in `docs/specs/` (index in `docs/backlog.md`), ADRs in `docs/adr/`

## Smoke tests

`devbox run smoke` runs the smoke tests against a deployed instance (`SMOKE_BASE_URL`); the platform runs it after every deploy to dev and staging and on `/instance:verify <env>`. It also sets `SMOKE_ENV` (`dev`, `staging`, `prod`) and, outside dev, `SMOKE_READ_ONLY=1`: then tests marked `@pytest.mark.writes` are skipped, so staging and prod never get smoke data.

- A smoke test is `@pytest.mark.smoke` and the `smoke_base_url` fixture (`tests/test_smoke_health.py`).
- A smoke test reaches the service only through the base URL, creates its own uniquely named data (`smoke-<uuid>`) and never changes or deletes data it did not create.
- Mark every smoke test that creates, changes or deletes data as writing: `@pytest.mark.smoke` plus `@pytest.mark.writes`. It runs only in dev.
- Keep at least one read-only smoke check (reads, health, lists, a page that loads) for every behaviour you want checked in staging and prod. Outside dev, a run in which no smoke test passed is reported as **not run** (no read-only smoke test), never as passed.

## Contract check

When this service provides the shared input rules of a feature, `contract/<plan_id>.json` holds the copy of them (written by `/component:spec --from-plan <plan> <repo-id>`; never edit it by hand, rerun the command after a contract change). `devbox run test` and `test-fast` send the boundary values of every rule with `role: provider` to the app in-process (`tests/test_contract.py`, engine `scripts/contract_pytest.py`) and fail naming the rule, field, expected and actual result until the code follows the contract. The default FastAPI 422 passes when the plan states the native errors block (`body: {list: detail, field: loc, rule: type, message: msg}`) with a `code:` per rule. Without a copy there are no cases.

The defaults call `TestClient(app)` with an empty base body. Override the fixtures `contract_send` (`(endpoint, body) -> (status, json or text)`, needed for paths with `{param}` or auth) and `contract_base` (`endpoint -> a valid body`) in `tests/conftest.py`.

## Docker image pipeline

Whenever a `Dockerfile` exists, the CI workflow includes a `docker (build + push)` job that:

| Trigger | Tags pushed |
|---|---|
| PR | Build only — no push |
| Merge to `main` | `latest`, `sha-<40>`, `sha-<short>` |
| Version tag `v1.2.3` | `1.2.3`, `1.2`, `1`, `latest`, `sha-<40>`, `sha-<short>` |

Registry: `ghcr.io/ika100/castline-worker`. Authentication via `GITHUB_TOKEN`.

## Deployment

This repo ships **only a container image**. Kubernetes manifests, environment wiring (e.g. `API_URL`), replicas, resources and exposure belong to the system's `system` repo (platform ADR-017): register the component with `/component:add castline-worker` in the system's repo (needs the GitHub topic `deployable-service`, set by `/component:new`), then `/instance:promote castline-worker --to <env>`. Change how the service runs by editing its entry under `components:` in that repo's `system.yaml`; change the port, probe paths or user in the Dockerfile/app and update the entry to match.

## Project notes

Project-specific guidance for Claude Code, and every deliberate deviation from the skeleton, goes in `docs/project-notes.md` (create it when needed). Plans and agents write that file, never `.claude/project-notes.md`: Claude Code protects files under `.claude/`, so an unattended run cannot write them. Both files are loaded below; updates change neither.

@.claude/project-notes.md
@docs/project-notes.md
