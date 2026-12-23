# Security review for Vigil 2.1.0

Date: 2026-12-23
Release: `v2.1.0`
Scope: the full application, scripts, Linux deployment assets, and packaging.

This review combined a full-codebase audit of the `v2.0.0` release baseline with
targeted verification of the new Linux/headless features. Every actionable
finding was fixed and covered by regression tests. The review focused on local
privilege boundaries, credential handling, downloaded data integrity, untrusted
media and archives, biometric data lifecycle, and service hardening.

## Findings and resolution

| # | Severity | Finding | Resolution |
|---:|---|---|---|
| 1 | Important | Data, database, WAL, logs, snapshots, photos, and config could be world-readable on POSIX. | Added `vigil.permissions` and applied private `0700`/`0600` modes to app data, SQLite database and sidecars, logs, snapshots, people photos/avatars, config writes, and the Fernet secret store. Config saves are atomic and temp files are created with private permissions. Legacy `0644` configs are tightened while preserving the deliberate `root:vigil 0640` system config. Secret files fail closed if private permissions cannot be verified. |
| 2 | Important | The root Linux installer built and ran code directly from a checkout that could be group/world-writable, non-root-owned, or contain symlinks. | The installer now rejects non-root-owned, symlinked, or group/world-writable checkout paths and source entries, copies an allowlisted source snapshot to a root-owned staging directory, builds from the snapshot, runs model download as the unprivileged `vigil` user, and keeps `/opt/vigil` root-owned and read-only to the service. Only the state directory belongs to `vigil`. |
| 3 | Important | Model downloads had no cryptographic integrity check, unbounded downloads, and unbounded bzip2 extraction. | `scripts/fetch_models.py` now requires HTTPS, forbids non-HTTPS URLs, caps compressed archive size, caps decompressed output at each model's exact pinned size, verifies SHA-256 before installation, and restricts curl fallback with `--proto =https`, `--tlsv1.2`, and `--max-filesize`. The detector minimum-size bug was corrected. |
| 4 | Important | Remote dataset paths were trusted when constructing local destinations and URLs. | `scripts/fetch_dataset.py` pins immutable repository revisions, requires HTTPS, validates every path segment against an ASCII allowlist, rejects absolute paths, backslashes, drive prefixes, NULs, `.`/`..`, and URL metacharacters, verifies the resolved destination remains under the download root, caps each file and API response, and verifies file size plus LFS SHA-256 or Git blob hash before atomically installing a file. |
| 5 | Moderate | Credential detection missed username-only URLs, query-string credentials, and passwords containing `@`. | `has_credentials` now uses URL parsing, treats any userinfo as protected, detects credential-like query keys, and is covered by tests for query tokens, session keys, and unescaped `@` passwords. |
| 6 | Moderate | Log/error redaction missed non-HTTP schemes, non-Bearer Authorization, query credentials, and `@` in passwords. | Redaction now covers any URL scheme with userinfo, Basic/Digest/Bearer/Token/Negotiate Authorization values, credential-like query parameters, and credentials containing `@`. User-facing startup and CLI config failures pass through redaction. |
| 7 | Moderate | `build_chokepoint.py` could receive unsafe member names on Windows and decompression-bomb image members. | Member names are validated with strict part and filename allowlists, archives are streamed with a member-count cap, each member has a byte cap, and decoded images are rejected when they exceed side/pixel limits. Pillow/OpenCV decode limits are set through `OPENCV_IO_MAX_IMAGE_PIXELS`. |
| 8 | Moderate | Deleting a person removed database rows but left biometric photos and avatars on disk. | `AppContext.delete_person` resolves and validates stored paths inside the people directory, removes photo/avatar files first, and aborts before deleting rows if removal fails. GUI and CLI deletion use this path. |
| 9 | Moderate | Photo imports and camera frames could be decompression bombs or extremely large. | Photo import reads the file once, caps size at 32 MiB, dimensions at 12,000 px/side and 50 MP, normalizes suffixes to an allowlist, hashes the exact bytes decoded, and writes avatar temp files with `mkstemp`. Capture downscales frames over 3,840 px/side or 8 MP before queueing. OpenCV's decode pixel limit is set before image decoding. |
| 10 | Moderate | CSV exports allowed spreadsheet formula injection through person/zone fields. | Shared `vigil.export.csv_cell` neutralizes leading `=`, `+`, `-`, `@`, tab, and carriage return in both CLI and GUI event exports. |
| 11 | Moderate | `secrets set --url` exposed secrets in process arguments and shell history. | Removed the `--url` argument. `secrets set` now requires `--stdin` and rejects attempts to pass a source on the command line. |
| 12 | Minor | Person photo import re-read files (TOCTOU), copied arbitrary suffixes, and used predictable avatar temp names. | Photos are read once, decoded and hashed from the same bytes, suffixes are normalized, and avatar temp files use `mkstemp` plus atomic replace. |
| 13 | Minor | `SecretStore` cached failed loads and crashed on non-object JSON. | The store marks itself loaded only after successful validation, rejects non-object JSON and malformed versions/entries as `SecretError`, and re-raises on repeated reads. Temp files use `mkstemp`, `fsync`, and atomic replace. |
| 14 | Minor | Systemd unit and installer ownership were less restrictive than intended. | The unit adds `UMask=0077`, empty `CapabilityBoundingSet`/`AmbientCapabilities`, kernel/control-group/clock/hostname protections, `RestrictSUIDSGID`, `RestrictNamespaces`, and `LockPersonality`. The installer keeps `/opt/vigil` root-owned. |
| 15 | Minor | Windows packaging trusted CUDA DLLs from environment/prefix paths without signature/hash checks. | `packaging/vigil.spec` and `scripts/build_cuda.ps1` reject symlinks and require a valid NVIDIA Authenticode signature before bundling a CUDA DLL, and write SHA-256 hashes to `cuda-dlls.sha256` in the bundle. |

## Additional verification

- Windows non-e2e suite and e2e suite pass, including the dedicated security
  regression tests for permissions, scripts, secrets, redaction, CSV
  neutralization, photo/frame limits, and person-file deletion.
- The five-distro Linux non-GUI matrix passes on Ubuntu 22.04/24.04/26.04 and
  Debian 12/13, including real POSIX mode tests, SQLite sidecar mode tests, and
  script security tests.
- A privileged Ubuntu 24.04 systemd container verified the hardened installer
  end to end: mutable checkout rejection, root-owned `/opt/vigil`, service-user
  read-only access to the installation, `systemd-analyze verify`, startup,
  motion event ingestion, SIGHUP reload, secret storage, private runtime modes,
  biometric photo creation/deletion, stop, and disable.
- GPU hardware, physical USB/V4L2 cameras, and remote CI execution of the
  newly pushed commit remain qualification boundaries; see
  `docs/linux-certification.md`.

## Residual risks and operational guidance

- OpenCV/FFmpeg still decode a camera frame before Vigil can downscale it.
  Untrusted streams should be isolated with OS-level memory/CPU limits
  (container/cgroup limits) in addition to Vigil's frame and queue bounds.
- The installer verifies the checkout before copying, but Python package
  resolution still fetches dependencies from the configured package index.
  High-assurance deployments should use a pinned internal index or prebuilt
  signed artifacts rather than resolving public dependencies at install time.
- Model downloads are SHA-256 and exact-size pinned. Dataset downloads pin the
  immutable repository revision and verify the repository/LFS object digest,
  but the dataset repositories themselves remain third-party inputs; run
  dataset build/evaluation tooling in an isolated account or container.
- Windows code signing, clean-VM release testing, and CUDA hardware testing
  remain release-process controls rather than properties enforced by the
  application.
