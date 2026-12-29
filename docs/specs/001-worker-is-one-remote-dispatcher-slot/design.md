# Design — 001 Worker is one remote dispatcher slot

The worker is one process per container: a small FastAPI app (probes, metrics) plus one background
thread that claims at most one unit, builds it with the pinned sdlc-foundry build command, reports
the outcome and exits. Control (`castline-control`) is the only Castline peer; the worker consumes
the system contract of plan `001-m1-one-owner-s-server` and provides no API of its own beyond probes.

## Decisions

- **One thread, sync I/O, exit by `os._exit`.** The life of a worker is a straight line (wipe, claim
  loop, build, report, wipe, exit), so a single daemon thread with sync `httpx` and `subprocess`
  is simpler to test than asyncio. Uvicorn only serves probes. After the outcome is accepted the
  thread calls `Lifecycle.exit(0)` (flush logs, `os._exit`); the pod's restart gives the next unit a
  fresh container (AC-001.1). Any other end (lease guard, 403, worker bug, outcome retries past the
  lease) exits 1 and sends no outcome; the dispatcher's lease expiry handles it (AC-001.2, AC-001.3).
- **The worker mints the first token too.** Right after a 200 claim it calls
  `POST /v1/claims/{claim_id}/token`, so there is one token source and no assumption about a token
  inside spec 265's claim document (AC-001.5).
- **The build subprocess gets an allowlisted environment.** The build reads text written by
  strangers, so it never sees `CASTLINE_WORKER_AUTH`, the admission value as an env var, or any
  variable not on the list below. The claim (with its admission value) goes to the build command on
  **stdin**; the outcome comes back as the single JSON document on **stdout** (spec 263 `--json`
  style, logs on stderr). Neither is written to disk by the worker (AC-001.5, AC-001.10).
- **Token refresh through files the tools re-read.** A running process cannot get a new env var, so
  the item token lives in `$CASTLINE_RUNTIME_DIR/gh/hosts.yml` (read by every `gh` call through
  `GH_CONFIG_DIR`) and `$CASTLINE_RUNTIME_DIR/gh-token` (read by a git credential helper set in
  `$CASTLINE_RUNTIME_DIR/gitconfig`, `GIT_CONFIG_GLOBAL`). Both mode 0600, replaced atomically
  (write temp + `os.replace`), wiped with the worktree. **Departure (2026-12-27, spec A1):**
  sdlc-foundry 6.0.0's build command (spec 265, `cplat dispatch build-claim`) refuses to start
  without `GH_TOKEN`/`GITHUB_TOKEN` (`unattended.env_missing`), so `GH_TOKEN` is set in the build
  env to the item token minted at build start; refreshed tokens go only to the two files, so git
  pushes use the fresh token for the whole build, while `gh` calls that read the env value can fail
  after that token's 1-hour lifetime; such a build ends `unfinished` or without outcome and the next
  slot resumes from the last pushed checkpoint (AC-001.2). `GITHUB_TOKEN` is never set. The
  departure is lifted, and `GH_TOKEN` leaves the build env again, once sdlc-foundry lets a remote
  slot read the refreshed credential (AC-001.11).
- **Lease guard polls an injected clock.** The guard checks `clock.now() >= lease_expires_at - 5 min`
  at least once per second; tests advance a fake clock instead of waiting (AC-001.2).
- **Startup isolation guard.** Before anything else the worker checks uid != 0, no service-account
  token directory, and no forbidden credential variable; any violation is logged by name (never value)
  and the process exits 1 before any call to control. This gives each property of the AC-001.6 guard a
  process-level test that fails when the defence is removed (AC-001.10); the pod-level adversarial
  tests stay in castline-gitops. The image-level part of AC-001.6 (final `USER 10001`, no baked
  credentials) is checked on the Dockerfile text.
- **Wipe before claim and before every exit.** The worker wipes worktree and runtime dir after the
  isolation guard and before its first claim, and again on every exit path after that (success and
  each failure), through one `try/finally` around the life; SIGTERM wipes through lifespan shutdown
  (AC-001.10).
- **Consumer-side validation of the contract rules.** The worker validates its own checks body and
  the outcome document against the contract's consumer rules before sending; a violation is a worker
  bug (log, exit 1), like a 422 from control. The outcome is sent byte-for-byte as the build command
  printed it (re-serialising nothing), so usage, cost and run record pass unchanged (AC-001.9).
- **Pinned sdlc-foundry in the image.** The release tag lives in one file, `sdlc-foundry.version`,
  read by `docker/install-sdlc-foundry.sh` at image build and copied to `/app/sdlc-foundry.version`
  for the checks report (`sdlc_foundry_version`). The Dockerfile is a skeleton file; changing it is a
  deliberate deviation recorded in `docs/project-notes.md`, because the spec requires the pinned
  release, git, the Claude Code CLI and `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` in the image.
- **Spec 265 argv lives in one place.** `foundry.BUILD_ARGV` holds the pinned release's remote-slot
  build command (reads claim on stdin, prints outcome JSON on stdout, exit status ignored when a
  valid outcome was printed). The coder copies the exact command from the pinned release; nothing
  else in the worker knows its name.
- Departs from no note (the spec's notes for this repo are followed: pinned release, headless,
  credentials only from the environment, process-level tests only).

## Modules

| Module | Responsibility | New / changed |
|---|---|---|
| `config.py` | `Settings` (pydantic-settings) from env | new |
| `clock.py` | `Clock` protocol, `SystemClock` | new |
| `models.py` | `Claim`, `IssueText`, `ItemToken`, `Check`, `ChecksReport`, `OutcomeRules` | new |
| `isolation.py` | startup guard: uid, SA token, forbidden env (AC-001.10) | new |
| `control.py` | `ControlClient`: the four worker calls, status mapping, timeouts | new |
| `workspace.py` | wipe, checkout (fresh / resume), token files, build env | new |
| `foundry.py` | run the build command, lease guard, parse outcome | new |
| `checks.py` | pod-local checks through the proxy, credential expiry | new |
| `worker.py` | `Worker` life: guard, wipe, claim loop, token refresher, checks loop, report, wipe, exit | new |
| `main.py` | lifespan starts the worker thread; `/ready` reflects first claim answer | changed |

## Contract

### Consumed (provider castline-control)

Exactly the spec's "Worker calls" section; restated here only where the worker decides something.
Every call: `Authorization: Bearer <CASTLINE_WORKER_AUTH>`; claim calls (token, outcome) also
`X-Castline-Admission-Value: <claim.admission_value>`. `claim_id` is percent-encoded
(`quote(claim_id, safe="")`). Timeouts: connect 5 s; total 10 s, claim 60 s, outcome 120 s.

| Call | Answer | Worker action |
|---|---|---|
| `POST /v1/slots/claim {worker_id}` | 200 claim | set ready; build it |
| | 204 (`X-Castline-Reason`) | set ready; log reason; sleep 15 s; claim again; no build |
| | 401 `worker_auth` | log, wipe, exit 1 (config error) |
| | 5xx, other 4xx, connect/timeout error | "control unavailable": back off 15, 30, 60, 60 … s |
| | 422 | worker bug: log body, wipe, exit 1 |
| `POST /v1/claims/{id}/token {worker_id}` | 201 | write token files |
| | 403 `claim_not_held`, 401 | end build (as the lease guard does), wipe, exit 1 |
| | unavailable | retry every 30 s; the build goes on |
| `POST /v1/claims/{id}/outcome <raw outcome>` | 200 any `result` | wipe, exit 0 |
| | 409 `outcome_refused`, 422 | worker bug: log body, wipe, exit 1 |
| | 403, 401 | log, wipe, exit 1 |
| | unavailable | retry every 30 s until `lease_expires_at` passes, then wipe, exit 1 |
| `POST /v1/workers/{worker_id}/checks` | 204 | none |
| | anything else | log, retry at the next 10-minute tick |

The admission value and tokens are never logged; `structlog` gets `claim_id`, `item_id`, status codes
and the `detail.code` only. Logged response bodies (worker-bug case) pass through a redactor that
replaces the admission value and the token with `[redacted]`.

### Claim fields the worker reads (spec 265 claim document, `schema: 1`)

The worker keeps the raw bytes and parses a view with `extra="allow"`:

```python
class IssueText(BaseModel):
    text: str
    sha256: str                     # hex of sha256(text.encode("utf-8"))

class Claim(BaseModel, extra="allow"):
    schema_: Literal[1] = Field(alias="schema")
    claim_id: str
    item_id: str
    repo: str                       # owner/name
    branch: str
    admission_value: SecretStr      # max 4096
    lease_expires_at: datetime      # tz-aware
    resume: bool = False
    resume_commit: str | None = None
    issue: IssueText | None = None
```

A claim that fails this view, whose `resume` is true without `resume_commit`, whose issue hash does
not match, or whose lease ends within 5 minutes is not built: log the reason, wipe, exit 1, no
outcome (the lease expiry applies).

### Outcome rules checked before sending (consumer rules)

`schema == 1`; `outcome in {ready-to-land, done, escalated, unfinished, usage-limit}`;
`admission_value` length <= 4096 and equal to the claim's. Other fields (usage, cost in USD, run
record, last pushed head) are not inspected.

### Checks body

```json
{"sdlc_foundry_version": "<content of /app/sdlc-foundry.version>",
 "checks": [
   {"name": "claude_credential", "status": "ok|fail", "fix": null | "<= 200 chars"},
   {"name": "proxy_anthropic",   "status": "ok|fail", "fix": ...},
   {"name": "proxy_github",      "status": "ok|fail", "fix": ...}],
 "claude_credential_expires_at": "<RFC 3339 UTC>" | null}
```

- `claude_credential`: ok when the variable for `CASTLINE_CLAUDE_AUTH` is non-empty
  (`api-key` → `ANTHROPIC_API_KEY`, `subscription` → `CLAUDE_CODE_OAUTH_TOKEN`). Fix e.g.
  "set CLAUDE_CODE_OAUTH_TOKEN in the castline-claude secret (CASTLINE_CLAUDE_AUTH=subscription)".
- `proxy_anthropic` / `proxy_github`: `HEAD https://api.anthropic.com/` and `https://github.com/`
  through `HTTPS_PROXY` explicitly (`httpx.Client(proxy=...)`, 10 s). Any HTTP response is ok; an
  unset `HTTPS_PROXY`, proxy refusal, TLS or connect error is fail with a fix naming the proxy/host.
  The check never connects direct.
- `claude_credential_expires_at`: `CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT` when set and parseable,
  else `null` (an opaque token's expiry cannot be read).

Sent at start (before the first claim) and every 10 minutes for the container's life.

### Worker's own HTTP surface (port 8080)

- `GET /health` → `200 {"status": "ok"}` always.
- `GET /ready` → `200 {"status": "ready"}` once a claim call was answered 200 or 204, before that
  `503 {"status": "waiting for control"}`.
- `GET /metrics`, `GET /ping` unchanged.

### Build command interface (`foundry.py`)

```python
BUILD_ARGV: tuple[str, ...]          # pinned release's remote-slot build command, claim on stdin

def run_build(claim_raw: bytes, claim: Claim, env: Mapping[str, str], cwd: Path,
              clock: Clock, argv: Sequence[str] = BUILD_ARGV,
              margin: timedelta = timedelta(minutes=5)) -> BuildResult
# BuildResult = Finished(outcome_raw: bytes) | LeaseGuardFired | NoOutcome(returncode, stderr_tail)
```

The build runs in its own process group (`start_new_session=True`). Lease guard: SIGTERM to the
group, 20 s grace, SIGKILL. `stdout` is read whole into memory; it must parse as one JSON object.

Build environment (allowlist, nothing else; AC-001.10): `PATH`, `LANG`, `HOME=$CASTLINE_RUNTIME_DIR/home`,
`HTTPS_PROXY`, `HTTP_PROXY` (= `HTTPS_PROXY`), `NO_PROXY`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`,
the one Claude credential variable of the auth mode, `GH_CONFIG_DIR`, `GIT_CONFIG_GLOBAL`,
`GIT_TERMINAL_PROMPT=0`, `DEVBOX_USE_VERSION` (the image's, so devbox never replaces itself), `GH_TOKEN` (= the item token minted at build start, never updated during
the build; AC-001.11). Never `GITHUB_TOKEN`, `CASTLINE_WORKER_AUTH` or the admission value.

### Workspace (`workspace.py`)

```python
class Workspace:
    def __init__(self, worktree: Path, runtime: Path): ...
    def wipe(self) -> None                  # remove all contents of both; idempotent; never follows a symlink out
    def write_token(self, token: ItemToken) -> None
    def checkout(self, claim: Claim) -> Path
    def build_env(self, settings: Settings) -> dict[str, str]
```

`checkout`: `git clone --no-tags https://github.com/<repo>.git` into the worktree (credential helper
supplies the token); fresh claim: check out `branch` when it exists on the remote, else the default
branch (the build command creates the unit branch). Resume claim: `git fetch origin <branch>`,
`git checkout -B <branch> <resume_commit>`, then assert `git rev-parse HEAD == resume_commit`, else
not built (as above). The worker never calls the GitHub API (no issue reads); its only GitHub traffic
is git over HTTPS (AC-001.4, AC-001.5).

### Isolation guard (`isolation.py`)

```python
def violations(env: Mapping[str, str], uid: int, sa_token_dir: Path) -> list[str]
```

Violations: `uid == 0`; `sa_token_dir` exists (default `/var/run/secrets/kubernetes.io/serviceaccount`);
any env name in `KUBECONFIG`, `GH_TOKEN`, `GITHUB_TOKEN`, `GITHUB_APP_PRIVATE_KEY`,
`CASTLINE_GITHUB_APP_KEY`, or matching `*RUN_STORE*`, `*NOTIFY*`, `*NOTIFICATION*`, `*WEBHOOK*`,
`SLACK_*`, `SMTP_*`, `AWS_*`, `KUBE_TOKEN`. Each violation is a one-line name, never a value; every
violation is listed in one call (AC-001.10).

## Data

No persistent data. In memory: raw claim, admission value, current item token, raw outcome.
On disk (wiped before the first claim and before every exit, including SIGTERM via lifespan
shutdown; AC-001.10): `$CASTLINE_WORKTREE_DIR` (default `/tmp/castline/worktree`) and
`$CASTLINE_RUNTIME_DIR` (default `/tmp/castline/runtime`: token files, gitconfig, build `HOME`).

## Configuration (docs/env-vars.md)

| Variable | Default | Use |
|---|---|---|
| `CASTLINE_CONTROL_URL` | required | control base URL (system provides `http://castline-control`) |
| `CASTLINE_WORKER_AUTH` | required | bearer for worker calls; never passed to the build |
| `HOSTNAME` | required | `worker_id` (<= 253) |
| `HTTPS_PROXY`, `NO_PROXY` | required / `""` | egress proxy (system provides) |
| `CASTLINE_CLAUDE_AUTH` | `subscription` | `subscription` or `api-key` |
| `CLAUDE_CODE_OAUTH_TOKEN` / `ANTHROPIC_API_KEY` | none | Claude credential of the mode |
| `CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT` | unset | optional RFC 3339 expiry for the checks report |
| `CASTLINE_WORKTREE_DIR`, `CASTLINE_RUNTIME_DIR` | `/tmp/castline/...` | wiped dirs |
| `CASTLINE_SDLC_FOUNDRY_VERSION_FILE` | `/app/sdlc-foundry.version` | pinned release tag |

## Test seams for the acceptance tests

- `ControlClient(base_url, auth, worker_id, transport: httpx.BaseTransport | None = None)`:
  `httpx.MockTransport` stands in for control.
- `Worker(settings, control, workspace, clock, sleep, exit, build_argv)`: a fake build command
  (a script printing a fixed outcome, or sleeping) replaces `BUILD_ARGV`; `exit` records the code
  instead of ending pytest; `sleep` and `clock` make the 15 s / 30 s / 10 min cadences instant.
- `isolation.violations(...)` and the `Dockerfile` text are testable without a cluster.

### Test seams (names used by the acceptance tests)

The acceptance tests under `tests/acceptance/` rely on these names; the coder keeps them.

- `control.ControlClient.claim() -> Claimed | NoClaim`; `Claimed.raw: bytes` (the 200 body unchanged),
  `Claimed.claim: Claim`; `NoClaim.reason: str` (the `X-Castline-Reason` header).
- `ControlClient.mint_token(claim) -> ItemToken`; `report_outcome(claim, raw: bytes) -> str`;
  `post_checks(report: ChecksReport) -> None` (any non-204 raises `ControlUnavailable`).
- Exceptions in `control`: `ControlUnavailable`, `WorkerAuthRefused` (401), `ClaimNotHeld` (403),
  `WorkerBug` (422, 409 `outcome_refused`).
- `models.Claim` (`Claim.model_validate(dict)`, `.issue_ok() -> bool`, `admission_value` a `SecretStr`
  that stays out of `repr` and `model_dump()`), `models.ItemToken(token, expires_at, repos, permissions)`
  with `.token` and `.permissions`, `models.Check(name, status, fix)`,
  `models.ChecksReport(sdlc_foundry_version, checks, claude_credential_expires_at)`,
  `models.check_outcome_rules(raw: bytes, claim) -> list[str]` (empty when valid).
- `checks.run_checks(settings, transport=None) -> ChecksReport` with check names `claude_credential`,
  `proxy_anthropic`, `proxy_github`.
- `foundry.run_build(...)` returns `foundry.Finished` (`.outcome_raw`), `foundry.LeaseGuardFired` or
  `foundry.NoOutcome`; `foundry.BUILD_ARGV` is a non-empty tuple of strings.
- `worker.Worker(settings=, control=, workspace=, clock=, sleep=, exit=, build_argv=).run()`; it calls
  `exit(code)` and returns when `exit` returns; the tests' `exit` raises, so nothing may follow it
  (the wipe therefore runs before `exit`, not after).
- `workspace.Workspace(worktree, runtime)` with `wipe()`, `write_token(token)`,
  `checkout(claim) -> Path`, `build_env(settings) -> dict`; token files `gh-token` and `gh/hosts.yml`
  in the runtime dir; `GIT_CONFIG_GLOBAL` points to a file in the runtime dir.
- `config.Settings()` reads the environment names of "Configuration" (no constructor arguments).
- `main.app`: `/ready` is 503 `{"status": "waiting for control"}` until the first claim answer when
  the lifespan runs (`with TestClient(app)`).
- The sleeps the tests look for: 15 s after a 204, 15/30/60/60 s backoff after "control unavailable",
  30 s between outcome retries, 600 s between checks reports, all through the injected `sleep`.
- Files: `sdlc-foundry.version` and `docker/install-sdlc-foundry.sh` at the repo root.
