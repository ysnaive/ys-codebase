# `gcp-support` (YS-Codebase 2.0)

Zero-dependency Tier 0 Google OAuth 2.0 User authentication, incremental scope aggregation (`Contributes 2.0`), and stateless streaming transport module for YS-Codebase 2.0.

## CLI Commands (alias: `gcp`)

- `yscb gcp auth login [--client-secret <workspace_path>] [--rm-source] [--no-browser]`
  - Interactive `COLD_ONLY` login with single-thread `127.0.0.1` S256 PKCE Loopback callback (or `--no-browser` manual code entry).
  - Supports pasting Desktop OAuth JSON directly, configuring `gcp-support.client_id`/`client_secret` via `yscb config set gcp-support <key> <value> --local`, or importing a workspace-managed file via `--client-secret`.
- `yscb gcp auth status [--json]`
  - Lock-free read-only diagnostic displaying tiered setup guidance, credential readiness, granted/missing scopes, and quota project (never prints secret values; also backs the local `yscb doctor` health probe).
- `yscb gcp auth revoke [--json]`
  - Best-effort remote token revocation and removal of `config.local://gcp-support/credentials.json` (preserving `client_secret.json`).

## Configuration (`GcpSupportConfig`)

| Field | Default | Layer | Description |
| :--- | :--- | :--- | :--- |
| `project_id` | `""` | `config.project.json` | Default GCP Project ID |
| `quota_project_id` | `""` | `config.project.json` | Billing/quota project override (falls back to `project_id`) |
| `http_timeout_sec` | `30.0` | `config.project.json` | Single HTTP request/chunk timeout (`1.0 ~ 600.0`) |
| `client_id` | `""` (`secret_field`) | `config.local.json` | Optional machine-local OAuth Client ID |
| `client_secret` | `""` (`secret_field`) | `config.local.json` | Optional machine-local OAuth Client Secret |

## Public SDK (`yscb.gcp_support.sdk`)

- **Extension Point**: Downstream modules contribute required Google OAuth scopes in `contributes/gcp-support.json`:
  ```json
  { "oauth_scopes": ["https://www.googleapis.com/auth/drive"] }
  ```
- **TaskRefs**: `GCP_ENSURE_TOKEN_REF`, `GCP_REST_CALL_REF`, `GCP_POLL_OPERATION_REF`.
- **Stateless Transport**: `GcpTransport` (`request_json`, `upload_stream`, `download_to_vfs`, `poll_operation`) executes inside the caller's `TaskContext` and `ScopedVfs` with `ScopedVfs.write_stream` zero-copy downloads and `GcpResumableSessionExpiredError` handling.
