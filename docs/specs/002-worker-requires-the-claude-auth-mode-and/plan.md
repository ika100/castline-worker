---
spec_id: 002-worker-requires-the-claude-auth-mode-and
shape: service-python
spec_hash: d43eb71137ac
summary: Require CASTLINE_CLAUDE_AUTH (claude_auth_mode check, no claim without it) and pin sdlc-foundry v6.3.0 whose outcome carries plan readings
tasks:
  - id: t1
    title: Require the Claude auth mode - no default, claude_auth_mode check, hold before the claim loop
    files: [src/castline_worker/config.py, src/castline_worker/checks.py, src/castline_worker/worker.py, tests/unit/test_config.py, tests/unit/test_checks.py, tests/unit/test_worker.py, docs/env-vars.md]
    covers: [AC-002.1, AC-002.3, AC-002.5]
    parallel_safe: true
    depends_on: []
    done: true
  - id: t2
    title: Pin sdlc-foundry v6.3.0 and keep the build command and outcome pass-through working with it
    files: [sdlc-foundry.version, src/castline_worker/foundry.py, tests/unit/test_foundry.py]
    covers: [AC-002.2, AC-002.4, AC-002.5]
    parallel_safe: true
    depends_on: []
    done: true
  - id: g1
    title: Set CASTLINE_CLAUDE_AUTH on the castline-worker entry from the install's auth mode
    repo: ika100/castline-gitops
    order: before-merge
    files: [system.yaml]
    apps: [castline-worker-dev]
    covers: [AC-002.1]
    parallel_safe: true
    depends_on: []
    done: true
human_steps:
  - Confirm sdlc-foundry v6.3.0 is published and contains the fix of ika100/sdlc-foundry#1795, and that castline-control pins the same tag (spec A1)
---

# Plan — 002 Worker requires the Claude auth mode and returns plan readings

Two independent code tasks (one level) and one gitops task. Contract and seams: `design.md`.

## t1 — Require the Claude auth mode - no default, claude_auth_mode check, hold before the claim loop

**Files:** src/castline_worker/config.py, src/castline_worker/checks.py, src/castline_worker/worker.py, tests/unit/test_config.py, tests/unit/test_checks.py, tests/unit/test_worker.py, docs/env-vars.md
**Covers:** AC-002.1, AC-002.3, AC-002.5
**Goal:** a worker without a valid `CASTLINE_CLAUDE_AUTH` starts, reports four checks with `claude_auth_mode` failing, never claims and stays not ready; with a valid mode it behaves exactly as spec 001 built it, and the build env carries only the mode's credential.

**Implementation notes:**
- `config.py`: replace the `Literal` field with `claude_auth: str | None` (alias `CASTLINE_CLAUDE_AUTH`, default `None`) and a `claude_auth_mode` property returning `"subscription"`, `"api-key"` or `None` (strip, case-sensitive). `claude_credential()` returns `None` for `None`. Callers that compare `claude_auth_mode == "api-key"` (`checks.py`, `workspace.py`) keep working; `workspace.py` needs no change.
- `checks.py`: `_auth_mode_check(settings)` first in `run_checks`, fix texts exactly as design.md; `_credential_check` returns the "set CASTLINE_CLAUDE_AUTH first" fix when the mode is `None`. Never put the variable's value into a fix.
- `worker.py`: at the start of `_life()`, before `_claim()`, when `settings.claude_auth_mode is None`: log `claude_auth_mode_invalid` with the reason (never the value) once, then loop `if self._abort.is_set(): raise _End(1)` / `self._nap(CLAIM_IDLE_SECONDS)`. `ready` is never set. The checks loop already runs (started in `run()`).
- Unit tests: replace `test_defaults`' `subscription` assertion with "unset is None"; `test_bad_auth_mode_fails` becomes "other value loads and is None"; add checks-order, fix-text and no-value-echo tests; a worker test that the hold sends no claim and ends on `terminate()`.
- `docs/env-vars.md`: `CASTLINE_CLAUDE_AUTH` default `_(required)_`, with what happens when it is missing.
- Keep spec 001's build env allowlist as is (AC-002.3 is a guard): the subscription env never gets `ANTHROPIC_API_KEY`, the api-key env never gets `CLAUDE_CODE_OAUTH_TOKEN`.

**Done when:** the AC-002.1 and AC-002.3 acceptance tests pass, spec 001's acceptance tests pass (AC-002.5, with `test_ac_001_8_all_ok_report` expecting the fourth check as design.md states), and `devbox run ci` passes.

## t2 — Pin sdlc-foundry v6.3.0 and keep the build command and outcome pass-through working with it

**Files:** sdlc-foundry.version, src/castline_worker/foundry.py, tests/unit/test_foundry.py
**Covers:** AC-002.2, AC-002.4, AC-002.5
**Goal:** the image installs and reports sdlc-foundry `v6.3.0`, the first release with the fix of ika100/sdlc-foundry#1795, and the worker still posts the build command's outcome byte for byte, readings included.

**Implementation notes:**
- `sdlc-foundry.version`: `v6.3.0`. `docker/install-sdlc-foundry.sh` already refuses any other tag; do not change it.
- Compare v6.3.0's `cplat dispatch build-claim` (claim path, `--out`, `--workdir`, `--keep`, session log location, `GH_TOKEN` requirement) with `foundry.BUILD_ARGV`, `SESSION_LOG_DIR` and `run_build`; change `foundry.py` and its unit tests only where the release differs. If nothing differs, `foundry.py` stays untouched.
- The outcome stays opaque: no parsing, re-serialising or field checks beyond spec 001's consumer rules (`check_outcome_rules`); `readings`, `reset_at` and `head_commit` pass through (AC-002.2 is a guard).
- Run `devbox run image-build` and `devbox run image-scan`. A new HIGH or CRITICAL finding from the new release's tools is not accepted in `.trivyignore.yaml`: stop and report it (spec A3).
- If v6.3.0 is not published or lacks the #1795 fix, stop and report; do not pin another tag.

**Done when:** the AC-002.2 and AC-002.4 acceptance tests pass, spec 001's acceptance tests pass (AC-002.5), `devbox run ci` passes, and the image builds and scans without a new accepted finding.

## g1 — Set CASTLINE_CLAUDE_AUTH on the castline-worker entry from the install's auth mode

**Repo:** ika100/castline-gitops (`order: before-merge`)
**Files:** system.yaml
**Covers:** AC-002.1
**Goal:** the worker's default `subscription` is gone, so every worker pod must get `CASTLINE_CLAUDE_AUTH` (`subscription` or `api-key`) from the same install setting control reads; without it both slots stay not ready after this release.

**Implementation notes:**
- env `CASTLINE_CLAUDE_AUTH` on the castline-worker entry, from the source the install writes the Claude auth mode to (the Claude secret or the install's config), the same value control gets.
- Skip it when the system plan's gitops part already wires it; nothing else in the entry changes.

**Done when:** castline-worker-dev is Synced/Healthy and both slots report `claude_auth_mode` ok and become ready after control answers their first claim.
