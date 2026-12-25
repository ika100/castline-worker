---
spec_id: 001-worker-is-one-remote-dispatcher-slot
shape: service-python
spec_hash: 06400464f098
summary: One-unit-per-container worker that claims from control, builds with pinned sdlc-foundry under a lease guard, refreshes its item token, reports the outcome unchanged, wipes its worktree and exits
tasks:
  - id: t1
    title: Add httpx as a runtime dependency
    files: [pyproject.toml, uv.lock]
    covers: []
    parallel_safe: true
    depends_on: []
    done: true
  - id: t2
    title: Settings, clock, claim/check models and the startup isolation guard
    files: [src/castline_worker/config.py, src/castline_worker/clock.py, src/castline_worker/models.py, src/castline_worker/isolation.py, docs/env-vars.md, tests/unit/test_config.py, tests/unit/test_models.py, tests/unit/test_isolation.py]
    covers: [AC-001.5, AC-001.9, AC-001.10]
    parallel_safe: true
    depends_on: []
    done: true
  - id: t3
    title: Image with pinned sdlc-foundry, git, Claude Code CLI, uid 10001 and no nonessential traffic
    files: [Dockerfile, docker/install-sdlc-foundry.sh, sdlc-foundry.version, docs/project-notes.md, tests/unit/test_image.py]
    covers: [AC-001.1, AC-001.6, AC-001.7]
    parallel_safe: true
    depends_on: []
    done: true
  - id: t4
    title: Control client for the four worker calls
    files: [src/castline_worker/control.py, tests/unit/test_control.py]
    covers: [AC-001.1, AC-001.3, AC-001.5, AC-001.8, AC-001.9]
    parallel_safe: true
    depends_on: [t1, t2]
    done: true
  - id: t5
    title: Workspace - wipe, fresh and resume checkout, token files, build environment
    files: [src/castline_worker/workspace.py, tests/unit/test_workspace.py]
    covers: [AC-001.4, AC-001.5, AC-001.7, AC-001.10]
    parallel_safe: true
    depends_on: [t2]
    done: true
  - id: t6
    title: Build runner with lease guard and outcome capture
    files: [src/castline_worker/foundry.py, tests/unit/test_foundry.py]
    covers: [AC-001.1, AC-001.2, AC-001.4, AC-001.9]
    parallel_safe: true
    depends_on: [t2]
    done: true
  - id: t7
    title: Pod-local checks through the proxy
    files: [src/castline_worker/checks.py, tests/unit/test_checks.py]
    covers: [AC-001.7, AC-001.8]
    parallel_safe: true
    depends_on: [t1, t2]
    done: true
  - id: t8
    title: Worker life - isolation guard, wipe, claim loop, token refresher, checks loop, report, wipe and exit; readiness
    files: [src/castline_worker/worker.py, src/castline_worker/main.py, tests/unit/test_worker.py, tests/test_health.py]
    covers: [AC-001.1, AC-001.2, AC-001.3, AC-001.4, AC-001.5, AC-001.8, AC-001.9, AC-001.10]
    parallel_safe: false
    depends_on: [t4, t5, t6, t7]
    done: true
  - id: g1
    title: Wire the worker's auth, Claude credential, auth mode and probes into the castline-worker entry
    repo: ika100/castline-gitops
    order: before-merge
    files: [system.yaml]
    apps: [castline-worker-dev]
    covers: [AC-001.1, AC-001.8]
    parallel_safe: true
    depends_on: []
    done: true
human_steps:
  - Confirm the sdlc-foundry release carrying specs 262, 263, 264 and 265 is published; its tag goes into sdlc-foundry.version (t3) and its remote-slot build command into foundry.BUILD_ARGV (t6)
---

# Plan — 001 Worker is one remote dispatcher slot

Levels: t1 (done), t2, t3, g1 → t4, t5, t6, t7 → t8. Design: [design.md](design.md).

This is the second plan (the first is [plan.v1.md](plan.v1.md)). The amendment split the old AC-001.6:
AC-001.6 is now a guard (image runs as uid 10001, no baked credentials; already true, kept true by t3),
and AC-001.10 covers the process-level defences (startup isolation guard, allowlisted build env,
worktree wipe before claim and before every exit). t1 is unchanged and already merged (524031b).

## t1 — Add httpx as a runtime dependency

**Files:** pyproject.toml, uv.lock
**Covers:** none (package task)
**Goal:** `httpx` moves from the dev extra into `[project] dependencies` so the control client and the checks can use it in the image. Done in 524031b.

**Implementation notes:**
- Add `"httpx>=0.27"` to `dependencies`; regenerate `uv.lock` through devbox (`devbox run -- uv lock`), never `uv add`/`pip` directly.

**Done when:** `devbox run audit` and `devbox run test-fast` pass.

## t2 — Settings, clock, claim/check models and the startup isolation guard

**Files:** src/castline_worker/config.py, src/castline_worker/clock.py, src/castline_worker/models.py, src/castline_worker/isolation.py, docs/env-vars.md, tests/unit/test_config.py, tests/unit/test_models.py, tests/unit/test_isolation.py
**Covers:** AC-001.5, AC-001.9, AC-001.10
**Goal:** the pure building blocks every other module imports: configuration from env, an injectable clock, the claim view, token, checks and outcome-rule models, and the isolation guard.

**Implementation notes:**
- `Settings` (pydantic-settings) with the variables of design.md "Configuration"; `worker_auth` and the Claude credential as `SecretStr`; `worker_id` from `HOSTNAME`, max 253. Loaded lazily (never at import of `main`).
- `Clock` protocol (`now() -> datetime`, tz-aware UTC) and `SystemClock`.
- `models.py`: `IssueText`, `Claim` (view with `extra="allow"`, `admission_value: SecretStr`, max 4096), `Claim.issue_ok()` (sha256 of UTF-8 text equals `sha256`, constant-time compare), `ItemToken`, `Check` (`status: Literal["ok","fail"]`, `fix` max 200), `ChecksReport` (`sdlc_foundry_version` required), `check_outcome_rules(raw: bytes, claim) -> list[str]` per design.md.
- `isolation.violations(env, uid, sa_token_dir)` exactly as design.md: one line per violation (uid 0, SA token dir present, each forbidden variable by name); every violation listed in one call; names only, never values.
- Document every variable in `docs/env-vars.md` (new "Worker" section).

**Done when:** unit tests pass, including one per isolation defence and an issue-hash mismatch; the `isolation.violations` tests of `tests/acceptance/test_ac_001_10_isolation.py` (clean env, root, SA dir, each forbidden variable, all listed) pass.

## t3 — Image with pinned sdlc-foundry, git, Claude Code CLI, uid 10001 and no nonessential traffic

**Files:** Dockerfile, docker/install-sdlc-foundry.sh, sdlc-foundry.version, docs/project-notes.md, tests/unit/test_image.py
**Covers:** AC-001.1, AC-001.6, AC-001.7
**Goal:** the runtime image carries the pinned sdlc-foundry release, `git`, Node and the Claude Code CLI, runs as uid 10001 (the AC-001.6 guard stays true), and sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`.

**Implementation notes:**
- `sdlc-foundry.version` holds one tag (the release of the human step). `docker/install-sdlc-foundry.sh <version-file>` installs the plugins and `cplat` of exactly that tag headless, for user 10001's plugin home under `/app`, and fails the build on any other version.
- Runtime stage: `git`, `ca-certificates`, Node LTS and a pinned `@anthropic-ai/claude-code` version; copy the version file to `/app/sdlc-foundry.version`.
- `ENV CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`; keep `USER 10001:10001` as the last USER of the final stage, port 8080 and the HEALTHCHECK; no `ENV` of a token, secret, password or kubeconfig and no mention of the service-account path.
- `docs/project-notes.md`: record the Dockerfile as a deliberate deviation from the skeleton (why, what an update must keep).
- `tests/unit/test_image.py` parses the Dockerfile: final `USER 10001`, the ENV line, the version file copied, no `USER root` after it.

**Done when:** unit tests pass, `tests/acceptance/test_ac_001_6_isolation.py` still passes, the AC-001.7 image tests pass, `devbox run image-build` and `devbox run image-scan` pass.

## t4 — Control client for the four worker calls

**Files:** src/castline_worker/control.py, tests/unit/test_control.py
**Covers:** AC-001.1, AC-001.3, AC-001.5, AC-001.8, AC-001.9
**Goal:** one class that speaks the contract and maps every answer to a typed result, so `worker.py` holds no HTTP details.

**Implementation notes:**
- `ControlClient(base_url, auth, worker_id, transport=None)`; per-call timeouts (connect 5 s; 10/60/120 s).
- `claim() -> Claimed(raw: bytes, claim) | NoClaim(reason)`; `mint_token(claim) -> ItemToken`; `report_outcome(claim, raw) -> str` (the `result`), sending the raw bytes unchanged with `Content-Type: application/json`; `post_checks(report) -> None`.
- Exceptions: `ControlUnavailable` (5xx, unlisted 4xx, transport errors), `WorkerAuthRefused` (401), `ClaimNotHeld` (403), `WorkerBug(status, body)` (422, 409 `outcome_refused`).
- Admission header only on token and outcome; `claim_id` percent-encoded; `trust_env` keeps `NO_PROXY` routing control direct.
- Never log the admission value or a token; redact both from any logged body.

**Done when:** unit tests with `httpx.MockTransport` cover every row of design.md's consumed-contract table.

## t5 — Workspace: wipe, fresh and resume checkout, token files, build environment

**Files:** src/castline_worker/workspace.py, tests/unit/test_workspace.py
**Covers:** AC-001.4, AC-001.5, AC-001.7, AC-001.10
**Goal:** everything that touches the worker's disk and the build's environment.

**Implementation notes:**
- `wipe()` empties worktree and runtime dirs: complete (nested dirs, files, symlinks removed as links), idempotent, survives missing dirs, never follows a symlink out of the two dirs.
- `write_token()` writes `gh/hosts.yml` and `gh-token` (0600, temp + `os.replace`); `gitconfig` sets a credential helper that reads `gh-token`.
- `checkout(claim)` per design.md; resume asserts `HEAD == resume_commit`, raising `CheckoutMismatch`.
- `build_env(settings)` returns exactly the allowlist of design.md (no `CASTLINE_WORKER_AUTH`, no `GH_TOKEN`/`GITHUB_TOKEN`, nothing inherited outside the list); `HOME` under the runtime dir.
- Unit tests use a local bare repo as the remote (`file://`), not GitHub.

**Done when:** unit tests pass; `test_ac_001_10_workspace_wipe_is_complete_and_idempotent` and `test_ac_001_10_build_env_is_the_allowlist_only` pass.

## t6 — Build runner with lease guard and outcome capture

**Files:** src/castline_worker/foundry.py, tests/unit/test_foundry.py
**Covers:** AC-001.1, AC-001.2, AC-001.4, AC-001.9
**Goal:** run the pinned build command for one claim and return `Finished`, `LeaseGuardFired` or `NoOutcome`.

**Implementation notes:**
- `BUILD_ARGV` from the pinned release (human step); `run_build(...)` signature per design.md.
- Claim raw bytes on stdin, stdout captured whole in memory, stderr streamed to the structured log line by line (truncated, redacted).
- Own process group; guard polls `clock.now()` at least every second against `lease_expires_at - margin`; SIGTERM group, 20 s grace, SIGKILL.
- A run whose stdout is not one JSON object is `NoOutcome`.
- Tests use small Python scripts as fake build commands and a fake clock.

**Done when:** unit tests pass, including a fake claim whose lease ends 6 minutes after hand-off where the guard ends a sleeping fake build before the lease ends.

## t7 — Pod-local checks through the proxy

**Files:** src/castline_worker/checks.py, tests/unit/test_checks.py
**Covers:** AC-001.7, AC-001.8
**Goal:** compute the `ChecksReport` of design.md.

**Implementation notes:**
- `run_checks(settings, transport=None) -> ChecksReport`; the three checks, each fix one line, <= 200 chars.
- HTTPS requests use `httpx.Client(proxy=settings.https_proxy, trust_env=False)`; with no proxy set the check fails without connecting.
- Version from `CASTLINE_SDLC_FOUNDRY_VERSION_FILE`; expiry from `CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT` or `null`.

**Done when:** unit tests pass (credential present/absent per mode, proxy reachable/unreachable/unset, expiry parse and null).

## t8 — Worker life: isolation guard, wipe, claim loop, token refresher, checks loop, report, wipe and exit; readiness

**Files:** src/castline_worker/worker.py, src/castline_worker/main.py, tests/unit/test_worker.py, tests/test_health.py
**Covers:** AC-001.1, AC-001.2, AC-001.3, AC-001.4, AC-001.5, AC-001.8, AC-001.9, AC-001.10
**Goal:** tie the modules into one container life and expose readiness.

**Implementation notes:**
- `Worker(settings, control, workspace, clock, sleep, exit, build_argv=BUILD_ARGV).run()`: isolation guard (any violation: log names, exit 1 before any control call) → wipe → start checks loop (now, then every 10 min) → claim loop (204: 15 s; unavailable: 15/30/60 s backoff) → validate claim (view, resume commit, issue hash, lease > 5 min left) → first token → checkout → build with token refresher thread (mint when < 10 min left, retry 30 s; 403 ends the build) → outcome rules → report (retry 30 s until lease passes) → wipe → exit.
- Every exit path after the first wipe wipes again before calling `exit` (success, invalid claim, lease guard, 403, worker bug, outcome retries past the lease), e.g. through one `try/finally` around the life.
- Exit codes per design.md; `exit` defaults to `Lifecycle.exit` (flush logs, `os._exit`).
- No claim is ever requested twice in one life; a 204 never starts a build; pause/budget answers only affect claims, never a running build.
- `main.py`: lifespan builds `Settings` and starts the worker thread; shutdown (SIGTERM) terminates a running build group and wipes. `/ready` returns 503 `{"status": "waiting for control"}` until the first claim answer, then 200 `{"status": "ready"}`; lifespan does not run under plain `TestClient(app)`.
- Update `tests/test_health.py` for the new `/ready` behaviour.

**Done when:** all acceptance tests of AC-001.1 to AC-001.10 that run in-process pass (for AC-001.10 also the worker-level tests: exit before any call on a violation, wipe before claim and before exit, wipe on a failed exit), `devbox run ci` passes.

## g1 — Wire the worker's auth, Claude credential, auth mode and probes into the castline-worker entry

**Repo:** ika100/castline-gitops (`order: before-merge`)
**Files:** system.yaml
**Covers:** AC-001.1, AC-001.8
**Goal:** the worker starts with what it needs beyond the env the system already provides (`CASTLINE_CONTROL_URL`, `HTTPS_PROXY`, `NO_PROXY`, replicas 2).

**Implementation notes:**
- env `CASTLINE_WORKER_AUTH` from the secret control shares with workers; env `CASTLINE_CLAUDE_AUTH` and the matching Claude credential (`CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`) from the Claude secret; optional `CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT` from the installer.
- Port 8080, liveness `/health`, readiness `/ready`.
- When the pod's root filesystem is read-only: a pod-local `emptyDir` at `/tmp/castline` (not shared with any other pod).
- Skip any item the gitops part of plan 001 already wires; nothing else in the entry changes.

**Done when:** the castline-worker-dev app is Synced/Healthy and both slots report ready after control answers their first claim.
