# Environment variables

Configuration is read exclusively from environment variables. Defaults below are the application defaults. The deployed values are set per environment in the system's system repo (`system.yaml`: a component's `env`, and `replicas`, `resources` under `instances.<env>`).

## Core

| Variable | Default | Description |
|---|---|---|
| `PORT` | `8080` | HTTP port the service listens on. |
| `LOG_LEVEL` | `INFO` | Logging level. One of `DEBUG`, `INFO`, `WARNING`, `ERROR`. |

## Worker

Read by `castline_worker.config.Settings`, loaded lazily when the worker starts.

| Variable | Default | Description |
|---|---|---|
| `CASTLINE_CONTROL_URL` | _(required)_ | Base URL of castline-control (the system provides `http://castline-control`). |
| `CASTLINE_WORKER_AUTH` | _(required, secret)_ | Bearer for worker calls to control. Never passed to the build command. |
| `HOSTNAME` | _(required)_ | The `worker_id` (at most 253 characters); set by the container runtime. |
| `HTTPS_PROXY` | _(required)_ | Egress proxy; the system provides it. |
| `NO_PROXY` | `""` | Hosts that bypass the proxy. |
| `CASTLINE_CLAUDE_AUTH` | _(required)_ | `subscription` or `api-key` (exactly, case-sensitive): which Claude credential variable is used. Missing or any other value: the worker still starts and reports its checks (`claude_auth_mode` fails), but claims nothing and is not ready. |
| `CLAUDE_CODE_OAUTH_TOKEN` | _(unset, secret)_ | Claude credential in `subscription` mode. |
| `ANTHROPIC_API_KEY` | _(unset, secret)_ | Claude credential in `api-key` mode. |
| `CASTLINE_CLAUDE_CREDENTIAL_EXPIRES_AT` | _(unset)_ | Optional RFC 3339 expiry of the Claude credential, for the checks report. |
| `CASTLINE_WORKTREE_DIR` | `/tmp/castline/worktree` | Checkout directory; wiped before the first claim and before every exit. |
| `CASTLINE_RUNTIME_DIR` | `/tmp/castline/runtime` | Token files, gitconfig and build `HOME`; wiped like the worktree. |
| `CASTLINE_SDLC_FOUNDRY_VERSION_FILE` | `/app/sdlc-foundry.version` | File holding the pinned sdlc-foundry release tag. |

The startup isolation guard exits the worker when any of these is set: `KUBECONFIG`, `GH_TOKEN`, `GITHUB_TOKEN`, `GITHUB_APP_PRIVATE_KEY`, `CASTLINE_GITHUB_APP_KEY`, `KUBE_TOKEN`, or a name matching `*RUN_STORE*`, `*NOTIFY*`, `*NOTIFICATION*`, `*WEBHOOK*`, `SLACK_*`, `SMTP_*`, `AWS_*`.

## Observability

| Variable | Default | Description |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | _(unset — tracing disabled)_ | Standard OpenTelemetry endpoint, e.g. `http://otel-collector:4318`; injected by the platform's observability setting of the environment. When set, `configure_tracing()` runs at startup. |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http/protobuf` | `http/protobuf` or `grpc`. |
| `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES` | _(project name)_ | Resource attributes; set by the observability setting of the environment. |
| `OTLP_ENDPOINT` | _(unset)_ | Legacy gRPC endpoint (kept for compatibility); prefer the standard variables. |
| `METRICS_PORT` | `8080` | Port serving `/metrics` (same as the main HTTP port unless overridden). |
