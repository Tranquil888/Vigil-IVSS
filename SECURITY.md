# Security Policy

## Supported versions

| Version | Supported |
|---|---|
| 2.3.x | Yes |
| 2.2.x and earlier | No |

Security fixes are applied to the latest release branch and documented in the
release notes.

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
