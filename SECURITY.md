# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 3.3.x | Yes |
| 3.2.x and earlier | No |

Security fixes are applied to the latest release branch and documented in the
release notes.

## Threat model (local web/API and new subsystems)

- **Default exposure:** the web server is disabled by default in model
  defaults and enabled by `vigil setup`; it binds `127.0.0.1:8080`. Binding a
  non-loopback address without TLS is reported as a Diagnostics warning. Use
  TLS (`api.tls_cert`/`api.tls_key`) or a hardened reverse proxy for LAN
  access; `api.trust_proxy` only trusts `X-Forwarded-For` when explicitly set.
  Behind a reverse proxy (`api.trust_proxy = true` or proxy headers present)
  loopback-only setup is refused and `api.setup_token` is required.
- **Authentication:** first-run setup is limited to the raw loopback peer when
  no proxy headers are present, or requires `api.setup_token`; admin passwords
  use salted scrypt with a 1024-byte input cap; login attempts are rate-limited
  per account/IP with lockout and an additional per-IP budget; sessions are
  random HttpOnly, SameSite=Lax cookies (Secure behind TLS or
  `X-Forwarded-Proto: https` when `trust_proxy` is enabled) with server-side
  hashed tokens; password changes and disabling a user invalidate sessions;
  the last enabled administrator cannot be removed or demoted, enforced in the
  database transaction; API keys are hashed, scoped and revocable and scoped
  keys cannot create keys, manage admins or change auth/API exposure config.
- **2FA, Host headers and sidecars:** per-user TOTP/2FA uses RFC 6238 ±1
  window, replay prevention, encrypted secrets and hashed single-use recovery
  codes; non-loopback listeners validate Host against `api.allowed_hosts` and
  literal IPs/loopback names; go2rtc stays loopback-only behind an authenticated
  same-origin proxy (WebSocket upgrades are relayed only after the same checks; MJPEG fallback remains).
- **Authorization and CSRF:** RBAC (admin/operator/viewer) and API-key scopes
  are enforced in the web service layer before handlers run. Session-based
  mutations require a CSRF token matching the session; bearer-token API calls
  are exempt from CSRF but still subject to scopes. Admin actions (config,
  users, keys, backups, download/restore, deletions/exports, ONVIF discovery/
  profiles, camera tests) are audited.
- **Input and media safety:** request bodies have a configurable size limit;
  unsupported `Transfer-Encoding` is rejected and connections close on
  framing/body errors; request handlers have a 30 s timeout and at most 256
  concurrent worker threads; paths are validated and media is served only by
  indexed DB row through a root-resolution check; byte ranges are parsed
  strictly (no multipart ranges); response headers include CSP, nosniff, frame
  denial, no-referrer, and HSTS when TLS is configured; the Python server
  version suffix is hidden.
- **Secrets and privacy:** camera credentials use the existing DPAPI/Fernet
  vault; notification secrets (including Cookie headers and profile-scoped
  channel overrides) are vaulted with channel-scoped `vault:` references that
  can only resolve that exact channel/field; config GET/TOML output masks
  camera URLs, notification secrets and URL credentials without mutating the
  vault; reusing a masked secret after changing a channel destination requires
  re-entry. Embeddings and thresholds never appear in notification payloads;
  logs are redacted (including JSON-quoted secrets). Optional embedding
  encryption at rest uses Fernet with the key in the vault. Face recognition is
  off in the example/`vigil setup` new-install path unless explicitly opted in.
- **Notifications:** outbound URLs are validated to reject credentials,
  non-HTTP schemes, metadata hosts and link-local/unspecified addresses;
  redirects must stay same-origin and cannot downgrade HTTPS to HTTP; disabled
  channels make no network call; payloads contain no embeddings or model
  internals. MQTT requires an optional dependency.
- **Recording/web isolation:** recording and web threads serve indexed
  files/DB reads and never run live face/object models; clip redaction uses a
  lazily created separate offline backend with a fast mosaic fallback and
  bounded concurrency; display latency invariants remain tested. Backup
  validation requires core tables/schema version and snapshot retention only
  unlinks files contained under the snapshots root.
- **Model/runtime supply chain:** model weights are never bundled; fetches
  require HTTPS (including redirects), pinned SHA256/size where registered and
  explicit license acceptance; verification refuses unpinned registry entries;
  InsightFace weights remain non-commercial research only; NVIDIA CUDA/cuDNN
  DLLs are not bundled by default; FFmpeg stream copy is preferred and GPL
  x264 builds are not required.
- **Known limits:** no built-in multi-factor authentication yet (P1), no
  built-in TLS certificate management, no web upload malware scanner, no
  enterprise SSO/2FA, no multi-site failover. Outbound DNS resolution checks
  are best-effort against DNS rebinding; ONVIF/camera-test endpoints accept
  admin-supplied hosts by design; camera credentials passed to a local FFmpeg
  process are visible to local processes. Report suspected issues via the
  process below. See [docs/security-review.md](docs/security-review.md) for the
  full 25 December 2026 review.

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

Vigil is a local-first application with no cloud service or telemetry. Local
web/API access uses first-run administrator accounts, scrypt password hashes,
sessions, API keys and RBAC. Outbound network calls happen only for explicit
model downloads and enabled notification channels (SMTP, webhook, MQTT, ntfy,
Telegram); disabled channels make no network call. Camera passwords are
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
