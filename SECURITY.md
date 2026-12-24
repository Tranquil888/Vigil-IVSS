# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 2.3.x | Yes |
| 2.2.x and earlier | No |

Security fixes are applied to the latest release branch and documented in the
release notes.

## Threat model (local web/API and new subsystems)

- **Default exposure:** the web server is disabled by default in model
  defaults and enabled by `vigil setup`; it binds `127.0.0.1:8080`. Binding a
  non-loopback address without TLS is reported as a Diagnostics warning. Use
  TLS (`api.tls_cert`/`api.tls_key`) or a hardened reverse proxy for LAN
  access; `api.trust_proxy` only trusts `X-Forwarded-For` when explicitly set.
- **Authentication:** first-run setup is limited to loopback unless
  `api.setup_token` is configured; admin passwords use salted scrypt; login
  attempts are rate-limited/locked out; sessions are random HttpOnly,
  SameSite=Lax cookies with server-side hashed tokens; password changes and
  disabling a user invalidate sessions; API keys are hashed, scoped and
  revocable.
- **Authorization and CSRF:** RBAC (admin/operator/viewer) and API-key scopes
  are enforced in the web service layer before handlers run. Session-based
  mutations require a CSRF token matching the session; bearer-token API calls
  are exempt from CSRF but still subject to scopes. Admin actions (config,
  users, keys, backups, deletion/export) are audited.
- **Input and media safety:** request bodies have a configurable size limit;
  paths are validated and media is served only by indexed DB row through a
  root-resolution check; byte ranges are parsed strictly (no multipart ranges);
  response headers include CSP, nosniff, frame denial and no-referrer.
- **Secrets and privacy:** camera credentials use the existing DPAPI/Fernet
  vault; config GET/TOML output masks camera URLs and notification secrets;
  embeddings and thresholds never appear in notification payloads; logs are
  redacted. Optional embedding encryption at rest uses Fernet with the key in
  the vault. Face recognition is off for new installs unless explicitly opted
  in.
- **Notifications:** outbound URLs are validated to reject credentials,
  non-HTTP schemes, metadata hosts and link-local/unspecified addresses;
  disabled channels make no network call; payloads contain no embeddings or
  model internals. MQTT requires an optional dependency.
- **Recording/web isolation:** recording and web threads only read
  `LatestFrame`, indexed files and DB reader connections; model calls remain
  in the inference worker; display latency invariants remain tested.
- **Model/runtime supply chain:** model weights are never bundled; fetches
  require HTTPS, pinned SHA256 and explicit license acceptance; InsightFace
  weights remain non-commercial research only; NVIDIA CUDA/cuDNN DLLs are not
  bundled by default; FFmpeg stream copy is preferred and GPL x264 builds are
  not required.
- **Known limits:** no built-in multi-factor authentication yet (P1), no
  built-in TLS certificate management, no web upload malware scanner, no
  enterprise SSO/2FA, no multi-site failover. Report suspected issues via the
  process below.

## Reporting a vulnerability

Please do not open a public issue for a security problem. Use GitHub's private
vulnerability reporting on the repository Security tab:

https://github.com/Tranquil888/Vigil-IVSS/security/advisories/new

Include:

- the affected version or commit and operating system
- the component involved, such as capture, storage, secrets, CLI, packaging, or
  the Linux installer
- reproduction steps or a minimal proof of concept
- impact and any mitigation you have tested

Do not include real credentials, camera URLs with passwords, personal photos,
or biometric data. Use synthetic data or redacted samples.

## Security model and operational notes

Vigil is a local application with no account system and no cloud service. It
makes no network calls after model files are downloaded. Camera passwords are
kept out of `config.toml` in a local encrypted secret store: DPAPI on Windows
and Fernet with a private key file on POSIX. The database, snapshots, logs,
photos, and config are written with private file permissions where the
platform supports them.

The Linux installer runs as root and starts a restricted `vigil` systemd
service. Run CLI management commands as the `vigil` service user so files are
not created as root. Keep the configured data directory and model directory
private to that account. Optional InsightFace model packs are downloaded only
after explicit acceptance and carry a non-commercial research license notice
in their model directory; Vigil's MIT license does not cover those weights.

See [docs/linux-server.md](docs/linux-server.md) for deployment details and
[docs/architecture.md](docs/architecture.md) for the process and data model.
