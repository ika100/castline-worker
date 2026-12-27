---
spec_id: 001-worker-is-one-remote-dispatcher-slot
title: Worker is one remote dispatcher slot that builds one claimed unit per container life, isolated, and reports back
status: approved
priority: P1
shape: service-python
parent: ika100/castline-gitops:001-m1-one-owner-s-server
---

# 001 — Worker is one remote dispatcher slot that builds one claimed unit per container life, isolated, and reports back

## Problem

sdlc-foundry already turns an approved spec into shipped software, but only while a developer's laptop runs its dispatcher: nights and weekends pass unused, and work stops when the laptop closes. An owner who wants the backlog worked through around the clock has no safe way to do it today: no install, no isolation for workers that read text written by strangers, no stated list of what leaves the server, and no view of the server's own health. M1 is the thinnest line that changes this: one owner's server, a control service running the dispatcher, two worker slots, installed with one command, with the threat model written and tested, ending with a measured journey. It builds on sdlc-foundry specs 262 (unattended dispatcher), 263 (versioned public `cplat` JSON outputs), 264 (caller-raised holds) and 265 (remote slots), and talks to sdlc-foundry only through `cplat … --json` outputs and the plugins.

## System context

Slice of the system plan `001-m1-one-owner-s-server` in `ika100/castline-gitops` for `castline-worker` (service-python). The system criteria and the contract below are binding: every criterion of this spec implements one of them and names it: `(system AC-<NNN>.<n>)`.

### System criteria

- **AC-001.1** Given a fresh Linux machine with no Kubernetes, when the owner runs the one install command with the required settings, then k3s, Argo CD and Castline are installed, control and exactly 2 worker slots report ready, and a CI job runs this same command on a fresh machine on every pull request that changes install files and nightly on main, and fails when the install does not reach ready.
- **AC-001.2** Given an install where one or more required pieces are missing or wrong (Claude credential, GitHub App key or its installation on a repo, branch protection on main, secret scanning and push protection, the daily budget setting, the private sdlc-foundry run store setting or access to that store, outbound access to an allowlisted host), when the owner runs the install check, then it lists every missing piece in one run, each with a one-line fix, and exits non-zero; with every piece present it reports all checks passed and exits zero.
- **AC-001.3** Given an issue or spec in a repo on the line, when control decides whether to create a unit, then a unit is created only from an owner action that control verifies in GitHub (a spec approved on main, or a triage label applied by someone with write access), a label applied by someone without write access creates no unit, the unit's claim carries the issue text frozen at triage with its SHA-256, an edit of the issue after triage holds the unit and asks the owner (AC-001.12), and no worker ever reads the live issue.
- **AC-001.4** Given two units ready for the line, when the server runs unattended, then the sdlc-foundry dispatcher in control hands one unit to each of the 2 worker slots as its remote slots, each slot builds it with its pinned sdlc-foundry release in a fresh container used for that one unit only, and each unit ends as a pull request merged on green CI, escalated or held; a slot never holds two units at once, and no scheduler other than the dispatcher decides which unit runs on which slot.
- **AC-001.5** Given a slot building a unit, when its worker is killed or stops working, then the dispatcher notices the loss when the unit's lease runs out, 180 minutes after the hand-off with no renewal, so the loss is noticed at most 180 minutes late, and the unit is handed out once more; a slot whose unit is still building 5 minutes before its lease runs out ends that build itself and exits, so no unit is ever built by two slots at once, and the next slot resumes from the last checkpoint pushed to the unit's branch, losing at most the work since that checkpoint; reaching the lease limit counts as a loss; when that second attempt is also lost, the unit becomes the dispatcher's need of kind `stuck` with the reason "slot lost twice" and is not handed out again; an item that control's admission step declines before a hand-off does not count as an attempt; and when control itself is killed and restarts, the dispatcher rebuilds its state from GitHub and the run store, so that no started unit is lost or built twice.
- **AC-001.6** Given a running worker slot, when its pod is inspected and attacked, then it is one pod running as non-root, with no service-account token, no shared volume, no cluster or prod credentials, a worktree wiped after every unit, and default-deny egress that reaches only the allowlisted hosts (Anthropic, GitHub, package registries); each of these defences has an adversarial test that tries to break it and fails the build when the defence is removed.
- **AC-001.7** Given the threat model in the system repo, when the threat-model tests run in CI, then the model names what a hostile issue text and a stolen worker token could do, and tests show that a unit's token is refused for any repo outside that unit, for workflow file changes and for a push to main; that a slot's request to act on, or get a token for, an item it was not given (presenting another item's opaque admission value, or none) is refused by control; that a slot building a unit gets a fresh token from control before its current one expires; and that a change to a CI file cannot merge without the owner's CODEOWNERS review.
- **AC-001.8** Given a running server, when the owner asks control for status, then one view shows each slot (idle, or the unit it builds and since when), every held, stuck or escalated unit with its reason, the `budget` need while it is raised, the budget used today (from the dispatcher's ledger, including the cost each slot reported back) against the daily budget, and every credential that expires within 14 days with its expiry date (or "expiry unknown" when it cannot be read), both as readable text and as JSON.
- **AC-001.9** Given slots building units, when the owner pauses the line, then the dispatcher hands out no new unit, the running units run to their end, and no notification is sent (AC-001.12); status shows the line state at every moment: "running", "paused" while units still run, and "paused, drained" once nothing runs; when the owner resumes, ready units are handed out again and status shows "running".
- **AC-001.10** Given a daily budget in USD, when the cost of today's units, each reported back by its slot into the dispatcher's ledger, reaches it, then the dispatcher raises its need of kind `budget`, hands out no new unit, the running units run to their end, so the day's cost exceeds the budget by at most the cost of the units already running on the 2 slots, status shows the budget need (AC-001.8), the owner is notified of it once (AC-001.12), and the line resumes by itself at 00:00 UTC or when the owner raises the budget.
- **AC-001.11** Given the privacy list in the README, when the end-to-end test records every outbound connection of control and workers during a full unit, then each destination is on the list (model calls to Anthropic, GitHub traffic, package registries) and none sends telemetry to the Castline project.
- **AC-001.12** Given a unit that sdlc-foundry holds, escalates or marks `stuck` (such as "slot lost twice"), a reached daily budget (the dispatcher's `budget` need), or a unit that Castline itself holds without the owner causing it (an issue edited after triage, raised as spec 264's need of kind `hold`), when the need is raised, then the owner receives one sdlc-foundry notification per item and reason through the configured channels, delivered from the server and naming the item and the reason, and a reached budget is notified once; a repeat of the same need for the same item and reason sends nothing more; the owner's pause of the line, a unit that starts and a unit that merges send no notification; and Castline sends no notification kind of its own.
- **AC-001.16** Given a unit that was escalated or held waiting for the owner's answer, or a unit waiting for a hand-off while the line is paused or the `budget` need is raised (no unit is ever stopped mid-build by a pause or the budget), when its wait ends (the owner runs `castline answer <item> <text>` on the host, which passes the answer to the dispatcher in control, the line resumes, or the budget resets or is raised), then the unit continues on a new container from its branch on GitHub at the exact commit that the hand-off to the slot names, the slot gets everything it needs from the hand-off and reads nothing from the run store, the answer reaches the unit, and no step it had finished runs again; an answer for an item that waits for no answer is refused with a message naming the item's state, and nothing changes.

### Contract

Base URL inside the namespace: `http://castline-control` (Service port 80). JSON bodies in UTF-8; times in RFC 3339 UTC. `item_id` is the dispatcher's item id as `cplat needs --json` shows it, percent-encoded in paths. The claim and outcome documents are spec 265's (`"schema": 1`). Castline passes them unchanged and does not restate their fields.

**Worker authentication:**
- Every worker call carries `Authorization: Bearer <CASTLINE_WORKER_AUTH>`. A missing or wrong value gets 401 with code `worker_auth`.
- Claim calls (token, outcome) also carry `X-Castline-Admission-Value: <value>`, the claim's `admission_value`. A missing or wrong value, a claim the caller was not handed, or a claim no longer open gets 403 with code `claim_not_held`. The value is checked first, so a caller without it learns nothing about the claim.
- `worker_id` (the pod's `HOSTNAME`) is a display label for status, not an identity.

**Owner authentication:** owner calls carry `Authorization: Bearer <GitHub token>`.
- No token: 401, code `github_signin_missing`.
- A token whose user lacks admin on the system repo: 403, code `admin_required`.
- Both leave the line state and every unit unchanged.

### Worker calls (provider castline-control, consumer castline-worker)

`POST /v1/slots/claim`
- Request: `{worker_id: str}`.
- `200`: the claim document as the claim command printed it, with `lease_expires_at` 180 minutes after the hand-off.
- `204`: no claim, with header `X-Castline-Reason` set to the dispatcher's `reason` (none ready, slots full, paused, budget, declined by admission).

`POST /v1/claims/{claim_id}/outcome`
- Request: the outcome document as the build command wrote it.
- `200` `{result: "reported"|"already reported"|"stale"}`, mapping the report command's exit 0, its `already reported` line, and exit 3.
- `409` code `outcome_refused`, with the report command's one-line problem; nothing is booked.
- `403` code `claim_not_held`.

`POST /v1/claims/{claim_id}/token`
- Request: `{worker_id: str}`.
- `201` `{token: str, expires_at: str, repos: [str], permissions: {contents: "write", pull_requests: "write", actions: "write", checks: "read", statuses: "read", metadata: "read"}}`. Valid at most 1 hour. `actions: write` lets `cplat pr wait` rerun stuck or flaky CI runs. Never `workflows` or `administration`, and never the run store or the system repo.
- `403` code `claim_not_held`.

`POST /v1/workers/{worker_id}/checks`
- Request: `{sdlc_foundry_version: str, checks: [{name: str, status: "ok"|"fail", fix: str|null}], claude_credential_expires_at: str|null}`.
- `204`: recorded.

### Owner calls (provider castline-control; caller `castline-ctl` in the control pod, reached through the `castline` host command of castline-gitops)

`GET /v1/status`
- `200` `{schema: 1, line_state: "running"|"paused"|"paused, drained", slots: [{worker_id: str|null, state: "idle"|"building", claim_id: str|null, item_id: str|null, since: str|null, lease_expires_at: str|null}], needs: [{item_id: str|null, kind: "hold"|"escalation"|"stuck"|"answer"|"budget", reason: str, since: str, waits_for_answer: bool}], budget: {daily_usd: number, used_usd: number, usage_unknown: bool, resets_at: str, reached: bool}, credentials: [{name: str, expires_at: str|null, expiry_unknown: bool}]}`.
- `credentials` lists only those expiring within 14 days or with unknown expiry.
- `castline-ctl status` prints the same as text; `--json` prints this document.

`POST /v1/line/pause`, `POST /v1/line/resume`
- No body. `200` `{line_state: str}`.

`POST /v1/items/{item_id}/answer`
- Request: `{text: str}`.
- `200` `{item_id: str, state: "answered"}`.
- `409` code `not_waiting`, whose message names the item's current state (for example "item owner/repo#12 is building, it waits for no answer"). Nothing changes.
- `404` code `unknown_item`.

`GET /v1/check`
- `200` `{passed: bool, checks: [{name: str, status: "ok"|"fail", fix: str|null}]}`.
- `castline-ctl check` exits 0 when `passed`, else 1. It is guarded like the other owner calls.

Reasons Castline relies on, in sdlc-foundry's wording (A25): `slot lost twice` (`stuck` need), the `budget` need, and `issue edited after triage` (spec 264 `hold`, raised by control). Other reasons pass through unchanged.

### Rules

```yaml
rules:
  - id: claim-worker-id-required
    endpoint: POST /v1/slots/claim
    field: worker_id
    kind: required
    value: true
    code: missing
    provider: castline-control
    consumers: [castline-worker]
  - id: claim-worker-id-max
    endpoint: POST /v1/slots/claim
    field: worker_id
    kind: max_length
    value: 253
    code: string_too_long
    provider: castline-control
    consumers: [castline-worker]
  - id: outcome-schema
    endpoint: POST /v1/claims/{claim_id}/outcome
    field: schema
    kind: allowed
    value: [1]
    code: literal_error
    provider: castline-control
    consumers: [castline-worker]
  - id: outcome-values
    endpoint: POST /v1/claims/{claim_id}/outcome
    field: outcome
    kind: allowed
    value: [ready-to-land, done, escalated, unfinished, usage-limit]
    code: literal_error
    provider: castline-control
    consumers: [castline-worker]
  - id: outcome-admission-value-max
    endpoint: POST /v1/claims/{claim_id}/outcome
    field: admission_value
    kind: max_length
    value: 4096
    code: string_too_long
    provider: castline-control
    consumers: [castline-worker]
  - id: checks-version-required
    endpoint: POST /v1/workers/{worker_id}/checks
    field: sdlc_foundry_version
    kind: required
    value: true
    code: missing
    provider: castline-control
    consumers: [castline-worker]
  - id: checks-status
    endpoint: POST /v1/workers/{worker_id}/checks
    field: checks[].status
    kind: allowed
    value: [ok, fail]
    code: literal_error
    provider: castline-control
    consumers: [castline-worker]
  - id: checks-fix-max
    endpoint: POST /v1/workers/{worker_id}/checks
    field: checks[].fix
    kind: max_length
    value: 200
    code: string_too_long
    provider: castline-control
    consumers: [castline-worker]
  - id: answer-text-required
    endpoint: POST /v1/items/{item_id}/answer
    field: text
    kind: required
    value: true
    code: missing
    provider: castline-control
    consumers: [castline-gitops]
  - id: answer-text-min
    endpoint: POST /v1/items/{item_id}/answer
    field: text
    kind: min_length
    value: 1
    code: string_too_short
    provider: castline-control
    consumers: [castline-gitops]
  - id: answer-text-max
    endpoint: POST /v1/items/{item_id}/answer
    field: text
    kind: max_length
    value: 4000
    code: string_too_long
    provider: castline-control
    consumers: [castline-gitops]
```

Rules no tool checks:
- One claim per container life (worker). One unit per slot is enforced by the dispatcher.
- An item has at most two lost leases in a row before it is `stuck` (spec 265).
- The admission value is checked before the claim state, so a call with a wrong or missing value always gets 403 `claim_not_held`, never 404 or 409. The worker never logs the value.
- The outcome's `admission_value` must equal the header's; the report command checks it against the claim again.
- An answer is accepted only while `cplat needs --json` shows the item waiting for the owner.

### Errors

`service-python` provider (FastAPI):

```yaml
errors:
  status: 422
  body: {list: detail, field: loc, rule: type, message: msg}
  unlisted: {message: "control answered unexpectedly; retrying"}
```

401, 403, 404 and 409 answers carry `{"detail": {"code": "<code>", "message": "<one line naming what is missing or the item's state>"}}` with the codes listed above.

How the worker treats responses the contract does not list:
- A 5xx, an unlisted 4xx or a connection error counts as "control unavailable" and follows the timeouts below.
- A 422 or 409 `outcome_refused` is a bug in the worker: it logs the body and exits. The dispatcher's lease expiry then applies.

How `castline-ctl` and the host command treat them:
- 401, 403, 404 and 409: print the `message` as is and exit 2.
- Anything unlisted: print the `unlisted` message and exit 3.

### Timeouts

- Every worker call to control: connect 5 s, total 10 s, except the claim call (60 s total, since it runs the claim command and the admission step) and the outcome call (120 s total, since it runs the report command).
- Claim: every 15 s while the answer is 204. On failure, back off to at most 60 s. The worker is not ready until a claim call has been answered.
- Token: the worker asks when fewer than 10 minutes are left. A failure is retried every 30 s. If the token expires before a fresh one arrives, the build goes on without pushes, and its outcome reports the last pushed head.
- Lease: 180 minutes per claim, no renewal. A build still running 5 minutes before `lease_expires_at` is ended by the worker, which sends no outcome and exits. The lease then runs out with no slot building, it counts as a loss (`usage unknown` for that unit in the ledger), and the next claim resumes from the last pushed checkpoint. A second loss in a row makes the unit `stuck` "slot lost twice".
- Outcome: retried every 30 s until accepted or until the claim's `lease_expires_at` passes; then the worker exits and the dispatcher's lease expiry applies.
- Control restart: the dispatcher rebuilds from its own state, GitHub and the run store, control reads the App's freeze comments from GitHub, and admission values are recomputed from the key. A worker whose call fails during the restart retries as above.
- Admission step to GitHub (permission check, freeze comment): 30 s per call, retried twice. A failure declines the item for now: it stays ready and is asked again at the next claim. While the run store is unreachable, status shows that and `castline check` fails that check.
- Control to GitHub and to `cplat`: 30 s per call (claim and report as above). When GitHub is down, control approves nothing new and mints no token.
- `castline-ctl` to control: 10 s, then exit 3 with "control did not answer within 10 s".

### Contract rules

Copy: `contract/001-m1-one-owner-s-server.json`, from plan `001-m1-one-owner-s-server` at `ika100/castline-gitops@6fa5f87`. The repo's contract check reads it.

| Rule | Endpoint | Field | Kind | Value | Status | Code | Role |
|---|---|---|---|---|---|---|---|
| checks-fix-max | POST /v1/workers/{worker_id}/checks | checks[].fix | max_length | 200 | 422 | string_too_long | consumer |
| checks-status | POST /v1/workers/{worker_id}/checks | checks[].status | allowed | ["ok", "fail"] | 422 | literal_error | consumer |
| checks-version-required | POST /v1/workers/{worker_id}/checks | sdlc_foundry_version | required | True | 422 | missing | consumer |
| claim-worker-id-max | POST /v1/slots/claim | worker_id | max_length | 253 | 422 | string_too_long | consumer |
| claim-worker-id-required | POST /v1/slots/claim | worker_id | required | True | 422 | missing | consumer |
| outcome-admission-value-max | POST /v1/claims/{claim_id}/outcome | admission_value | max_length | 4096 | 422 | string_too_long | consumer |
| outcome-schema | POST /v1/claims/{claim_id}/outcome | schema | allowed | [1] | 422 | literal_error | consumer |
| outcome-values | POST /v1/claims/{claim_id}/outcome | outcome | allowed | ["ready-to-land", "done", "escalated", "unfinished", "usage-limit"] | 422 | literal_error | consumer |

Errors: status 422; body `detail[]` of objects with `loc`, `type`, `msg`; the message shown: the provider's message at the field; responses the contract does not list: show "control answered unexpectedly; retrying".

### Provided by the system

The gitops part of this plan wires these for this repo; rely on them, do not ask for them again:

- replicas `2` in `dev`
- env `CASTLINE_CONTROL_URL=http://castline-control`
- env `HTTPS_PROXY=http://castline-egress:3128`
- env `NO_PROXY=castline-control,localhost,127.0.0.1`

### Notes for this repo

Builds only after the sdlc-foundry release with specs 262, 263, 264 and 265; pin that release in the image and run
its build command headless (credentials only from the environment). The pod manifest, NetworkPolicy and the
adversarial cluster tests are castline-gitops's; this repo's tests cover what the process does.

## Stories

<!-- As a <persona>, I want <goal>, so that <benefit>. -->

## Acceptance criteria

- **AC-001.1** Given a started worker container, when control has answered its first POST /v1/slots/claim, then the worker reports ready, builds at most one claimed unit per container life with the build command of the sdlc-foundry release pinned in its image, and exits after its outcome is reported so that the next unit gets a fresh container (system AC-001.1, AC-001.4)
- **AC-001.2** Given a claim being built, when its build is still running 5 minutes before the claim's `lease_expires_at`, then the worker ends the build command, sends no outcome and exits, so the lease runs out with no slot building and the next slot resumes from the last pushed checkpoint; a test with a fake claim whose lease ends 6 minutes after the hand-off shows the build ended and the worker gone before the lease ends (system AC-001.5)
- **AC-001.3** Given the line paused or the dispatcher's `budget` need raised while a unit builds, when its build ends, then the worker sends its outcome unchanged to POST /v1/claims/{claim_id}/outcome, retrying every 30 s until control accepts it or the claim's `lease_expires_at` passes, then exits; a pause or the budget never stops a running build, and a claim answered 204 starts no build (system AC-001.9, AC-001.10)
- **AC-001.4** Given a claim with `resume` true, when the worker builds it, then it checks out exactly the claim's `resume_commit` on the claim's branch from GitHub, where the checkpoint and the owner's answers are, reads nothing from the run store, and no step the checkpoint marks done runs again (system AC-001.16)
- ~~**AC-001.5**~~ withdrawn 2026-12-27: replaced by AC-001.11, because sdlc-foundry 6.0.0's build command refuses to start without GH_TOKEN or GITHUB_TOKEN in its environment. Old text: Given an item token that expires in less than 10 minutes, when the build still runs, then the worker gets a fresh one from POST /v1/claims/{claim_id}/token and the build continues with it; every Castline call carries the claim's admission value, which the worker keeps only in memory; an issue unit is built only from the claim's `issue` text with its `sha256` checked, and the worker never calls GitHub for the live issue (system AC-001.3, AC-001.7)
- **AC-001.6** Given a worker container, when it is inspected, then it runs as uid 10001 and never as root, finds no service-account token under /var/run/secrets/kubernetes.io/serviceaccount, and holds no cluster, prod, run store or notification credential (system AC-001.6) (guard)
- **AC-001.7** Given the worker's outbound calls, when it reaches Anthropic, GitHub or a package registry, then every call goes through HTTPS_PROXY, the image sets CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1, and no call goes to the Castline project (system AC-001.6, AC-001.11)
- **AC-001.8** Given a started worker, when it calls POST /v1/workers/{worker_id}/checks at start and every 10 minutes, then it reports its pod-local checks (Claude credential present for the auth mode setting, an HTTPS request through the proxy to api.anthropic.com and to github.com) each as ok or fail with a one-line fix, and the Claude credential's expiry date or null when it cannot read one (system AC-001.2, AC-001.8)
- **AC-001.9** Given a build that ends ready to land, done, escalated, unfinished or at a usage limit, when the worker reports it, then the outcome carries the run's usage with its cost in USD and the run record, which the dispatcher in control books into its ledger and run store and on which it raises any notification, and the worker sends no notification of its own (system AC-001.8, AC-001.10, AC-001.12)
- **AC-001.10** Given a worker container with a worktree, when it finishes a unit and when it starts, then it wipes its worktree before it exits and again before it claims, so no file of one unit is left for the next; a test fails for each of these defences (the wipe before exit, the wipe before claim, and each property of AC-001.6) when the defence is removed (system AC-001.6)
- **AC-001.11** Given a claim the worker holds, when it starts the build command, then the build environment carries GH_TOKEN set to the item token the worker minted for this claim from POST /v1/claims/{claim_id}/token, and carries no GITHUB_TOKEN, no CASTLINE_WORKER_AUTH and no admission value; when the item token expires in less than 10 minutes while the build runs, the worker gets a fresh one from POST /v1/claims/{claim_id}/token and writes it to the token files that gh and git read, so a git push made after the first token's 1-hour lifetime succeeds with the fresh token; a build whose gh calls fail after that lifetime and that ends `unfinished` or without an outcome is handled as any such build (an outcome is sent unchanged, no outcome means none is sent and the lease runs out), so the next slot resumes from the last pushed checkpoint (AC-001.2); every Castline call carries the claim's admission value, which the worker keeps only in memory; an issue unit is built only from the claim's `issue` text with its `sha256` checked, and the worker never calls GitHub for the live issue (system AC-001.3, AC-001.7)

## Non-goals

- Changing GH_TOKEN inside a running build: a running process cannot get a new environment value, so a refreshed token reaches the build only through the token files (AC-001.11).

## Assumptions

<!-- Spec 149: decisions taken by default, approved with the spec. One bullet each: - **A1** <the decision> (other option: <…>; affects AC-…). A revised one is struck through (~~…~~), never deleted. -->

- **A1** The build environment carries GH_TOKEN, set to the item token minted at build start, which departs from the design's rule "GH_TOKEN is never set in the build env"; the departure is lifted, and GH_TOKEN leaves the build environment again, once sdlc-foundry lets a remote slot read the refreshed credential from the token files (other option: none while sdlc-foundry 6.0.0 refuses to build without it; affects AC-001.11) (decided by the owner 2026-12-27)
- **A2** GITHUB_TOKEN stays out of the build environment, since sdlc-foundry accepts either variable and one is enough (other option: set both to the same token; affects AC-001.11)
- **A3** A build that loses gh access after the first token's 1-hour lifetime is accepted as a lost or unfinished attempt that resumes from the last pushed checkpoint, rather than restarted by the worker with a fresh GH_TOKEN (other option: the worker ends and restarts the build command with the fresh token; affects AC-001.11, AC-001.2) (decided by the owner 2026-12-27)

## Open questions

<!-- Only what may not be decided by default (spec 149): security or access, money, destroying or migrating data, or a request too ambiguous to build. Approval is refused while any is open. Strike answered ones (~~…~~) and fold the answer into the criteria. -->

<!-- Priority levels (spec 196) for the product-manager's PRIORITY line: P0 an outage, data loss, a security problem, or something that blocks all other work; P1 a normal bug or feature; the fallback when nothing signals urgency; P2 cosmetic, a convenience, or something with an easy workaround. A reason is "P<n>: <phrase>", one of: P0: outage, data loss, security problem, blocks all other work; P1: normal bug or feature; P2: cosmetic, convenience, easy workaround. -->

## Changelog

- 2026-12-24 created from the system plan, with its criteria (spec 147)
- 2026-12-24 approved
- 2026-12-24 building
- 2026-12-25 draft: amend: split AC-001.6 into guard (image properties) and isolation behaviour
- 2026-12-25 approved; the old plan is plan.v1.md
- 2026-12-25 building
- 2026-12-25 done
- 2026-12-27 draft: amend: pass the item token as GH_TOKEN, sdlc-foundry 6.0.0 build-claim needs it
- 2026-12-27 amend: AC-001.5 withdrawn, replaced by AC-001.11 (GH_TOKEN set to the item token minted at build start; refreshed tokens go to the token files only; GITHUB_TOKEN, CASTLINE_WORKER_AUTH and the admission value stay out of the build env); A1 to A3 added
- 2026-12-27 approved; the old plan is plan.v2.md
