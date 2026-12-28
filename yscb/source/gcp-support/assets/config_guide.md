### `gcp-support` Configuration Checklist

- **Config Files**: `config://gcp-support/config.project.json` (shared) and `config.local://gcp-support/config.local.json` (local secrets).
- **Core Fields**:
  - `project_id` / `quota_project_id`: Default GCP and billing/quota project (Workspace APIs omit `X-Goog-User-Project` by default).
  - `http_timeout_sec`: Single HTTP connect/read-write timeout in seconds (default `30.0`, range `1.0`–`600.0`).
  - `client_id` / `client_secret` (`secret_field`, local only): Alternative to `config.local://gcp-support/client_secret.json`; set via `yscb config set gcp-support client_id <id> --local`.
- **Verify**: Run `@{task}("gcp-support.auth.status")` to confirm 0 missing `oauth_scopes` and ready credentials.
