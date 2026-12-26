# Security review - Vigil 3.1.0-3.3.2 (26 December 2026)

Scope: local web/API server, auth/RBAC/CSRF/session code, secret vault and
config handling, notifications/SSRF/redirects, ONVIF client, recording/clip
export/restream, backup/restore, model downloads, CLI config/export paths,
and the documented threat model in [SECURITY.md](../SECURITY.md).

This is an engineering review, not a penetration test or legal advice. The
baseline threat model is a local-first application: loopback-bound web server
by default, LAN/reverse-proxy exposure only with TLS/`setup_token`, admin/API
callers may configure outbound channels/cameras, and secrets must never leak
through config/API/logs to lower-privileged roles or arbitrary destinations.

## Findings and fixes

| Severity | Finding | Fix in this pass |
|---|---|---|
| Medium | A notification channel could use arbitrary `vault:` references (e.g. `vault:front` or `vault:embeddings.key`) and exfiltrate camera credentials or the embedding key through a webhook header/field. | Channel vault references are accepted only for the exact channel-scoped key generated for that channel/field (`channel:<id>:<field>` / `channel:<id>:header:<name>`); profile-scoped equivalents use `profile:<name>:channel:...`. Out-of-scope references remain unresolved and fail config validation. |
| Medium | `GET /api/config` leaked notification `Cookie` headers and profile-scoped channel secrets; URL credentials were not masked. | Masking now uses the same sensitive-header hints as vaulting (including `cookie`), recursively masks profile notification channels, and redacts URL credentials/query secrets. Profile channel secrets are vaulted on save and resolved only via profile-scoped keys. |
| Medium | Re-using a masked channel secret after changing a channel's destination could send the stored secret to the new host. | `_restore_config_secrets` only restores a masked secret when the channel destination (`type`, `url`/`ntfy_url`, SMTP/MQTT host) is unchanged; otherwise the operator must re-enter it. |
| Medium | Login limiter globally cleared failure counters above 2048 usernames (allowing lockout bypass), and scrypt could be invoked on a huge password from `max_body_bytes`. | Limiter prunes only entries older than the lockout window and drops oldest entries only above 100k; an additional per-IP limiter (threshold `max(20, 10*threshold)`) slows username spraying. Password input is capped at 1024 UTF-8 bytes in `verify`/`verify_password`; `hash_password` already capped at 1024. |
| Medium | HTTP/1.1 server ignored `Transfer-Encoding: chunked`, parsed full bodies before auth with no connection timeout, allowed unbounded request threads, and let TLS handshakes block accept. | Rejects unsupported `Transfer-Encoding`, closes connections on body/framing errors (including 413), adds a 30 s handler timeout, caps concurrent request threads at 256 with bounded backlog, hides the Python `Server` version suffix, and sets `Strict-Transport-Security` when TLS is configured. TLS handshake timeout remains an operational/reverse-proxy hardening note. |
| Medium | Notification redirects forwarded `Authorization`/`Cookie`/`X-Vigil-Signature` across origins and allowed HTTPS→HTTP downgrade. | `OutboundRedirectHandler` rejects HTTPS→HTTP downgrades and cross-origin redirects; each redirect target is re-validated for metadata/link-local/private address rules. Model downloads use an HTTPS-only redirect handler. |
| Medium | Loopback-only first-run setup could be reached through a local reverse proxy (`X-Forwarded-For: 127.0.0.1` or `trust_proxy=true`). | Loopback setup now uses the raw TCP peer, is refused when proxy headers are present or `api.trust_proxy` is enabled, and requires `api.setup_token` in those deployments. Documented in SECURITY.md. |
| Low–Medium | `protected_config` during config GET/settings rendering wrote/deleted vault entries; SecretStore had no lock; concurrent config saves could race. | Added read-only `protected_config(..., persist=False)` used by config GET/TOML/diff views; SecretStore operations use an RLock around load/save; vault namespacing prevents GET side effects from being needed. |
| Low–Medium | Backup validation checked only two tables; retention unlinked snapshot paths from the DB without containment (crafted restore could delete arbitrary files). | Backup validation requires `schema_meta`, `person`, `event`, `snapshot`, `embedding`, valid schema version and integrity check. Retention and `SnapshotStore.remove` resolve paths strictly under the snapshots root; outside files are left alone. |
| Low–Medium | Web threads ran clip export/redaction synchronously against the live face backend, violating the isolation model and allowing thread/resource exhaustion. | ClipService limits concurrent exports (2), lazily creates a separate offline redaction backend when not injected, releases captures/writers on error, uses fast mosaic redaction, and returns an explicit busy error instead of unbounded queueing. |
| Low | Last-admin guard was checked outside the mutation transaction; scoped API keys could create keys/admins or disable auth via config. | `AuthStore.set_role/set_enabled/delete_user` enforce the last-enabled-admin invariant inside the transaction. Scoped API keys cannot create API keys, administer admins, or change `auth`/`api` config sections. |
| Low | `verify_model` returned OK for missing hash/size; model fetch reported generic "must be audited" entry. | Registry entries without a pinned SHA256/size fail verification; HTTP fetch tests still require an explicit URL+hash for audit-required entries. `fetch_objects.py` defaults to the audited NanoDet entry and makes URL/hash optional for pinned entries. |
| Low | CLI `config set/unset` wrote raw TOML without vaulting secrets; setup backup/export files could be briefly permissive; JSON-quoted secrets were not redacted. | CLI set/unset validate then `save_config` with a SecretStore (and `save_config` always vaults channel/camera secrets); setup backup and person export use private temp files+replace; redaction handles JSON `"password": "..."` forms. |
| Informational | `/api/health` returns version unauthenticated; TLS-behind-proxy cookies lacked `Secure`; audit gaps on ONVIF/camera-test/backup download; sensitive local config/avatar paths in API. | Kept health minimal for container probes; `Secure` cookies derive from `X-Forwarded-Proto: https` when `trust_proxy` is enabled and HSTS is sent with TLS; ONVIF discover/profiles, camera test and backup download now audit; local path exposure remains a documented low-risk tradeoff for operator views. |

## 3.3.0-3.3.2 additions reviewed

- **TOTP/2FA:** RFC 6238 SHA1/30 s/6-digit codes with +/-1 step window,
  monotonic per-user `totp_last_step` replay prevention, encrypted secret at
  rest (vault or FERNET key file), hashed single-use recovery codes, login
  second-factor prompt under the existing account/IP limiters, enrollment/
  confirm/disable/recovery APIs with CSRF/RBAC (`users.manage` to manage
  another user) and audit rows. Schema v7 migration creates a private
  pre-migration backup.
- **Host-header hardening:** non-loopback listeners validate `Host` against
  loopback names, literal IPs, the configured listen host and `api.allowed_hosts`
  (validated bare hostnames/IPs only); unknown DNS names are refused.
- **Restream proxy:** only same-origin requests pass; upstream is fixed to
  `127.0.0.1:<restream.api_port>`; paths are decoded/checked twice for
  traversal/backslash/NUL/absolute URLs; blocked config/restart/exec/logs/
  discovery prefixes are refused; request/response headers are allowlisted,
  cookies/hop headers/`Set-Cookie` are stripped; WebSocket upgrades are
  tunneled only after the same authentication/same-origin/path checks and
  upstream cookies are not relayed; upstream 5xx becomes `502`.
- **Zone/rule CRUD:** validates polygons (normalized coordinates, at least 3
  points, non-zero area, no self-intersection, unique names) and rules via
  `VigilConfig` before writing; preserves includes/profiles/schedules/secrets;
  requires CSRF plus `cameras.edit`/`settings.edit`; audits every mutation.
- **Liveness honesty:** `validated: false` and optical-spoofing caveat are
  surfaced; no liveness model is registered or bundled.
- **Dependency audit caveat:** full face-capable developer environment
  (optional InsightFace/scikit-image chain) reports Pillow 13.0.0
  `CVE-2026-137940` with no fixed release available; no other advisories were
  reported. The shipped PyInstaller bundle excludes `PIL` (`release_check.ps1`
  enforces its absence), so release artifacts do not carry Pillow. Core/default
  installs do not require Pillow.

## Verified safe controls (unchanged)

- Scrypt password hashes with per-user salt and dummy work for unknown/disabled
  users; hashed server-side session tokens; random CSRF token per session;
  password change/disable deletes sessions; roles read fresh from DB.
- RBAC and API scopes enforced in the web service layer; session mutations
  require CSRF; bearer API calls are CSRF-exempt but scope-checked.
- Path traversal defenses: request path rejects NUL/backslash/`..` segments;
  static files use an exact allowlist; media snapshots/recordings/backups use
  root-containment resolution; range parsing accepts a single strict range.
- HTML escaping and CSP; JSON/TOML parsing only; SQLAlchemy Core bound
  parameters; no `pickle`/`eval`/unsafe YAML; XML parsing does not resolve
  external entities; subprocess argv lists with `shell=False`.
- Disabled channels make no network call; outbound validation blocks metadata,
  link-local, multicast and unspecified addresses (plus private when
  configured); payloads exclude embeddings/thresholds; SMTP verifies
  certificates and hostnames; header CRLF sanitized.
- Secret vault uses DPAPI on Windows/Fernet on POSIX with private modes;
  redaction is applied to logs and error responses; face recognition is off in
  the example/`vigil setup` new-install path unless explicitly opted in.
- Model weights are never bundled; downloads require HTTPS + explicit license
  acceptance + pinned SHA256/size where registered; InsightFace extraction is
  allowlisted with size caps; no runtime downloads.

## Residual notes / operational hardening

- `api.setup_token` is mandatory when running behind a reverse proxy
  (`api.trust_proxy = true` or proxy headers present); keep the web server on
  loopback or behind TLS.
- DNS rebinding remains theoretically possible between outbound validation
  and urllib's connection resolution; metadata/link-local/private checks are
  best-effort in the stdlib transport. Pin/reflect addresses in a custom
  transport if your threat model requires a hard boundary.
- ONVIF/camera-test endpoints intentionally accept admin-supplied hosts/sources
  for setup; restrict admin/API-key access accordingly.
- Camera credentials passed to FFmpeg argv are visible to local processes on
  the same host; use OS process isolation/service accounts where required.
- TOTP/2FA is implemented per user (RFC 6238, ±1 window, replay prevention,
  encrypted secret, single-use recovery codes) with an optional second login
  factor. SSO/OIDC and organization-wide enforced 2FA policy remain future
  work. Session TTL/lockout and API-key revocation cover the baseline.
  `pip-audit --strict` for the v3.3.2 developer full environment reports only
  Pillow 13.0.0 `CVE-2026-137940` (no fixed release; optional
  InsightFace/scikit-image chain); the shipped Windows bundle excludes `PIL`
  and core/default dependency installs do not require Pillow.
- The 3.3.2 release is UI/branding/docs-only: neutral graphite styling,
  emblem/wordmark assets and static screenshot/package updates; no auth,
  session, CSRF, RBAC, secret-vault, download-verification or network-boundary
  code was relaxed.
- Non-loopback listeners validate the Host header against loopback names,
  literal IPs and `api.allowed_hosts` to blunt DNS rebinding; configure
  `allowed_hosts` for every reverse-proxy hostname.
- The loopback go2rtc API/RTSP are reached only through Vigil's authenticated
  same-origin `/restream/<camera>/...` proxy; cookies and hop headers are
  stripped and the raw WebSocket relay is established only after the same
  checks. When `restream.public_host` is configured, only the WebRTC media
  listener is external (UDP/TCP `webrtc_port`); keep that port firewalled to
  trusted networks and MJPEG remains the fallback.

## Verification

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe scripts\license_check.py
.\.venv\Scripts\python.exe scripts\generate_sbom.py --output dist\vigil.sbom.cdx.json
node --check src\vigil\web\static\app.js
node --check src\vigil\web\static\models.js
node --check src\vigil\web\static\settings.js
node --check src\vigil\web\static\zones.js
node --check src\vigil\web\static\sw.js
```
