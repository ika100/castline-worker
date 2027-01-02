# Verification — 002 Worker requires the Claude auth mode and returns plan readings

**Result:** pass
**Commit:** 3e9fee4 · **Base:** 684f652 · **Trace:** 5/5 criteria named by tests

| Criterion | Verdict | Tests | Implementation | Notes |
|---|---|---|---|---|
| AC-002.1 | met | `tests/acceptance/test_ac_002_1_claude_auth_mode.py::test_ac_002_1_invalid_mode_fails_with_a_one_line_fix`, `::test_ac_002_1_invalid_mode_worker_holds_and_claims_nothing`, `::test_ac_002_1_invalid_mode_checks_repeat_every_ten_minutes`, `::test_ac_002_1_invalid_mode_is_never_ready_in_the_service`, `::test_ac_002_1_no_default_mode`, `::test_ac_002_1_valid_mode_reports_ok_first` | `src/castline_worker/config.py:25` (no default), `config.py:53` (mode property), `src/castline_worker/checks.py:19` (`_auth_mode_check`), `checks.py:95` (first in report), `src/castline_worker/worker.py:157` (`_hold`), `worker.py:167` (hold before `_claim`) | Tests assert exact fix texts, one line and at most 200 chars, no echo of the value, four checks in order, no claim/token/outcome call, `/ready` 503, checks posted at start and the 600 s cadence, exit on `terminate()` |
| AC-002.2 | met | `tests/acceptance/test_ac_002_2_outcome_bytes.py::test_ac_002_2_body_is_the_document_byte_for_byte` (readings with both windows, readings null, usage-limit with `reset_at` and `head_commit`, `reset_at` null), `::test_ac_002_2_usage_limit_posts_at_once_and_exits`, `::test_ac_002_2_readings_keep_both_windows` | `src/castline_worker/worker.py:215` (posts `result.outcome_raw` unchanged), `worker.py:291` (`_report`) | Guard: `request.content == doc` byte for byte with odd whitespace and UTF-8; one session, one claim, no 30 s delay, exit 0 |
| AC-002.3 | met | `tests/acceptance/test_ac_002_3_build_environment.py::test_ac_002_3_subscription_env_has_no_api_key`, `::test_ac_002_3_api_key_env_has_only_the_api_key`, `::test_ac_002_3_build_env_via_workspace` | `src/castline_worker/workspace.py:251` (only `claude_credential()` of the mode), `src/castline_worker/config.py:63` | Guard: the build subprocess's real environment is captured; `ANTHROPIC_API_KEY` set in the worker env is absent on subscription, the OAuth token absent on api-key |
| AC-002.4 | met | `tests/acceptance/test_ac_002_4_pinned_release.py::test_ac_002_4_pin_file_holds_v6_3_0_and_is_the_only_source`, `::test_ac_002_4_worker_reports_the_pinned_release` | `sdlc-foundry.version:1` (`v6.3.0`), `src/castline_worker/checks.py` `_version` | "First release with the #1795 fix" and "same as control's" rest on assumption A1 and the plan's human step; the test pins v6.3.0 (> v6.2.0) and that no other place names a release |
| AC-002.5 | met | `tests/acceptance/test_ac_002_5_spec_001_still_passes.py::test_ac_002_5_the_harness_sets_the_auth_mode_for_every_spec_001_test`, `::test_ac_002_5_one_unit_life_with_the_mode_set`; all `tests/acceptance/test_ac_001_*.py` green in `devbox run ci` | `tests/acceptance/conftest.py:202` (harness sets `CASTLINE_CLAUDE_AUTH=subscription`), `src/castline_worker/worker.py:167` | No spec 001 test removes the variable; the one change to `test_ac_001_8_checks_report.py` adds `claude_auth_mode` to the expected set (stricter, as design.md decides) |

## Non-goals

No limit, pace or estimate logic was added to the worker; the outcome stays opaque (no parsing beyond spec 001's `check_outcome_rules`). No template-owned layout changed. ✔

## Deviations from the plan

- `tests/unit/test_workspace.py` changed but is in no task's `files` (fixture now sets `CASTLINE_CLAUDE_AUTH`, needed since the default is gone); acceptable.
- `.secrets.baseline.json` changed, in no task's `files` (three test fixture strings in new tests); acceptable, test values only.
- `tests/acceptance/test_ac_001_8_checks_report.py` changed (expected check set gains `claude_auth_mode`); acceptable, stricter and decided in design.md. The phase 3 note "no acceptance test changed" refers to the spec 002 tests.
- `src/castline_worker/foundry.py` untouched, as the plan allows when v6.3.0's build command is unchanged.
- g1 (gitops) was removed from the plan: the Secret `castline-claude` already carries `CASTLINE_CLAUDE_AUTH` in every environment and the worker lists it in `secretRefs`, so castline-gitops needs no change.

## Contract

Matches `design.md`: `Settings.claude_auth` raw optional string, `claude_auth_mode` property (strip, case-sensitive), `claude_credential()` None for an invalid mode, four checks in the stated order with the stated fix texts, hold before the claim loop. ✔

## Mutation check (report only)

19 of 20 mutants of the changed code were caught by the acceptance tests (95 %; spec 152, report only).

Survived (a test that names the criterion would fail if it checked this):
- `src/castline_worker/checks.py:41 Eq → NotEq`
