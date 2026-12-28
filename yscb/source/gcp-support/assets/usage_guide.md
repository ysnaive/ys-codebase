### GCP Auth & Cloud Transport (`gcp-support`, alias `gcp`)

- **Role**: Sandboxed OAuth 2.0 User credentials (`config.local://gcp-support/`), incremental scope aggregation (`contributes/gcp-support.json`), and stateless streaming transport `yscb.gcp_support.sdk.GcpTransport`.
- **Commands**:
  - `@{task}("gcp-support.auth.login")`: Interactive sign-in (paste Desktop OAuth JSON, `--client-secret <workspace_path> [--rm-source]`, or `--no-browser`).
  - `@{task}("gcp-support.auth.status")`: Check credential readiness, granted/missing scopes, and quota project (`--json`, zero plaintext secrets).
  - `@{task}("gcp-support.auth.revoke")`: Revoke remote tokens and delete local `credentials.json` (keeps `client_secret.json`).
