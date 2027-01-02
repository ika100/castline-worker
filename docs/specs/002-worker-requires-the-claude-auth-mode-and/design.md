# Design — 002 Worker requires the Claude auth mode and returns plan readings

A follow-up to spec 001: the worker stops assuming `subscription`, reports the auth mode as a fifth
check, holds without claiming while the mode is missing or wrong, and runs the sdlc-foundry release
whose outcome carries plan readings. The outcome path, the build environment and the one-unit life
stay as spec 001 built them; AC-002.2 and AC-002.3 are guards on that behaviour.

## Decisions

- **An invalid auth mode is a state, not a start failure.** `CASTLINE_CLAUDE_AUTH` is read as a raw
  optional string, so a missing or other value no longer makes `Settings()` raise. The worker starts,
  serves `/health`, reports its checks (with `claude_auth_mode` failing) at start and every 10
  minutes, never sends `POST /v1/slots/claim`, and stays not ready (`/ready` 503). Exiting instead
  would crash-loop the pod and send no checks report, which AC-002.1 requires (AC-002.1).
- **The hold sits at the start of the life, before the claim loop.** It reuses the claim loop's idle
  nap (`CLAIM_IDLE_SECONDS`, 15 s) through the injected `sleep` seam, so a test stops it the way it
  stops a 204 loop (`harness.sleep_stop_after`), and it ends on `terminate()` like any other wait.
  The setting is read once per container life: a changed value takes a pod restart, which is how
  the gitops entry delivers it anyway (AC-002.1).
- **The fix never echoes the value.** A wrong value may be a credential pasted into the wrong
  variable, so the fix says "missing" or "not subscription or api-key", never the value itself
  (AC-002.1, system AC-001.6).
- **No mode, no Claude credential.** `Settings.claude_credential()` returns `None` when the mode is
  invalid, so `claude_credential` fails with a fix that points at the mode, and the build env (never
  built in that state) could carry neither credential. On a valid mode the build env stays the
  spec 001 allowlist: exactly one of `CLAUDE_CODE_OAUTH_TOKEN` (subscription) or `ANTHROPIC_API_KEY`
  (api-key), never the other, whatever the worker's own environment holds (AC-002.3).
- **The outcome stays opaque.** The worker already posts the build command's outcome bytes
  unchanged and exits after one build; `readings`, `reset_at` and `head_commit` need no code, only
  tests (AC-002.2). No limit, pace or estimate logic enters the worker (non-goal).
- **Pinned release v6.3.0** (spec A1) in `sdlc-foundry.version`. The coder checks the release's
  `cplat dispatch build-claim` interface (`/dev/stdin`, `--out`, `--workdir`, `--keep`, `GH_TOKEN`)
  against `foundry.BUILD_ARGV` and adapts `foundry.py` only where the release changed it. A new
  HIGH or CRITICAL finding of the image scan is never added to `.trivyignore.yaml`: the task stops and
  reports it (spec A3) (AC-002.4).
- **Spec 001's AC-001.8 test names a closed set of check names.** `test_ac_001_8_all_ok_report`
  asserts exactly `{claude_credential, proxy_anthropic, proxy_github}`; AC-001.8's text names no
  closed set, so the tester of AC-002.5 adds `claude_auth_mode` to that expected set (a stricter
  test, not a weaker one). Every other spec 001 acceptance test already sets
  `CASTLINE_CLAUDE_AUTH=subscription` in the harness (AC-002.5).
- **Gitops:** the worker entry must carry `CASTLINE_CLAUDE_AUTH` from the install's auth mode, since
  the default is gone; the Secret `castline-claude` already carries it in every environment and the
  worker lists it in `secretRefs`, so no gitops task is needed.
- Departs from no note ("Files that change: config.py, checks.py, the start of worker.py,
  sdlc-foundry.version" is followed; `foundry.py` is touched only if v6.3.0 changed the build
  command's interface).

## Modules

| Module | Responsibility | New / changed |
|---|---|---|
| `config.py` | raw `CASTLINE_CLAUDE_AUTH`, validated mode property, credential per mode | changed |
| `checks.py` | `claude_auth_mode` check first; `claude_credential` fix when the mode is invalid | changed |
| `worker.py` | hold before the claim loop while the mode is invalid | changed |
| `sdlc-foundry.version` | `v6.3.0` | changed |
| `foundry.py` | build-claim argv, only if v6.3.0 changed it | changed if needed |
| `docs/env-vars.md` | `CASTLINE_CLAUDE_AUTH` required, no default | changed |

## Contract

### Settings (test seam)

```python
class Settings(BaseSettings):
    claude_auth: str | None = Field(default=None, validation_alias="CASTLINE_CLAUDE_AUTH")

    @property
    def claude_auth_mode(self) -> Literal["subscription", "api-key"] | None:
        """The value when it is exactly `subscription` or `api-key` (after strip), else None."""

    def claude_credential(self) -> SecretStr | None:
        """api-key -> ANTHROPIC_API_KEY; subscription -> CLAUDE_CODE_OAUTH_TOKEN; None -> None."""
```

`Settings()` succeeds with `CASTLINE_CLAUDE_AUTH` unset, empty, or any other value. Matching is
case-sensitive: `Subscription` is invalid.

### Checks report (`POST /v1/workers/{worker_id}/checks`, spec 001 body unchanged)

`checks` lists four entries in this order:

| name | ok when | fix on fail (one line, at most 200 chars) |
|---|---|---|
| `claude_auth_mode` | mode is `subscription` or `api-key` | unset or empty: `set CASTLINE_CLAUDE_AUTH to subscription or api-key (it is missing)`; any other value: `set CASTLINE_CLAUDE_AUTH to subscription or api-key (its value is neither)` |
| `claude_credential` | the mode's variable is non-empty | valid mode: spec 001 text (`set <VAR> in the castline-claude secret (CASTLINE_CLAUDE_AUTH=<mode>)`); invalid mode: `set CASTLINE_CLAUDE_AUTH first: it decides which Claude credential is used` |
| `proxy_anthropic` | spec 001 | spec 001 |
| `proxy_github` | spec 001 | spec 001 |

No fix ever contains the value of `CASTLINE_CLAUDE_AUTH`, `CLAUDE_CODE_OAUTH_TOKEN` or
`ANTHROPIC_API_KEY`. `sdlc_foundry_version` is the content of `/app/sdlc-foundry.version`, `v6.3.0`
in the image (AC-002.4).

### Worker life with an invalid mode

```
run():
    isolation guard, wipe, nix seed, start checks loop        # unchanged
    _life():
        if settings.claude_auth_mode is None:
            log.error("claude_auth_mode_invalid", reason="missing" | "not subscription or api-key")
            loop: if abort set -> end(1); nap(CLAIM_IDLE_SECONDS)   # no claim call, ready stays unset
        ... spec 001 claim loop
```

- No request to `/v1/slots/claim`, `/token` or `/outcome` is made; checks are posted as in spec 001
  (at start, every `CHECKS_SECONDS` = 600 s, retry after 10 s on failure).
- `worker.ready` is never set; `GET /ready` answers 503 `{"status": "waiting for control"}`.
- `terminate()` ends the hold; the worker wipes and returns without calling `exit`.

### Build environment (AC-002.3, unchanged allowlist of spec 001)

| Mode | Claude variable in the build env | Never in the build env |
|---|---|---|
| `subscription` | `CLAUDE_CODE_OAUTH_TOKEN` | `ANTHROPIC_API_KEY` (even when set in the worker's env) |
| `api-key` | `ANTHROPIC_API_KEY` | `CLAUDE_CODE_OAUTH_TOKEN` (even when set in the worker's env) |

### Outcome (AC-002.2, unchanged)

`POST /v1/claims/{claim_id}/outcome` body = the bytes of the build command's outcome file, including
`readings` (object with points for the 5-hour and weekly windows, or `null`) and, for
`usage-limit`, `reset_at` (string or null) and `head_commit`. After a `usage-limit` outcome the
worker posts it at once (no delay before the first attempt), runs no second build command, and
exits 0 once control answers 200.

## Data

None.
