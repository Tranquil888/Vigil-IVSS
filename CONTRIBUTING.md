# Contributing to Vigil

Thanks for helping improve Vigil. The project is a local desktop and headless
surveillance application built with Python, PySide6, OpenCV, dlib, and SQLite.

## Before you start

- Search existing issues and pull requests before opening a new one.
- For security-sensitive bugs or data exposure, follow [SECURITY.md](SECURITY.md)
  instead of opening a public issue.
- For larger changes, open a feature request or draft pull request first so the
  direction is clear.
- Never include real camera footage, credentials, biometric samples, or
  personal data in an issue or commit.

## Development setup

See [docs/development.md](docs/development.md) for the full developer runbook
(architecture invariants, clean Python 3.12-3.14 venvs, provider/Docker/CI
commands, release/packaging steps and the remaining T1-T4/hardware gates).

On Windows:

```powershell
.\scripts\setup_env.ps1
.\.venv\Scripts\python.exe -m pytest -q
```

For a clean supported-version environment (no pre-existing dlib/CUDA):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[gui,dev]" -c constraints\recommended.txt
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
```

Install `dlib` in the same environment if you need face detection or
recognition. The test suite runs without `dlib` and without model files by
using fakes; model-backed tests are optional:

```powershell
.\.venv\Scripts\python.exe -m pip install dlib
.\.venv\Scripts\python.exe -m pytest tests\analysis\test_models.py -q -m models
```

Linux server development uses the headless base install only. Do not add Qt
imports to the CLI or server packages; the GUI extra is optional. See
[docs/linux-server.md](docs/linux-server.md).

## Checks

Run the relevant checks before opening a pull request:

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
.\.venv\Scripts\python.exe scripts\license_check.py
.\.venv\Scripts\python.exe scripts\generate_sbom.py --output dist\vigil.sbom.cdx.json
node --check src\vigil\web\static\app.js
```

Before tagging or publishing a release, see the packaging/release section of
[docs/development.md](docs/development.md) and confirm all CI jobs are green.

GUI tests use `QT_QPA_PLATFORM=offscreen` when no display is available. The
full suite includes real-thread end-to-end tests and a display latency
invariant. Keep the hot path free of blocking calls: capture publishes into a
one-slot `LatestFrame`, inference uses a bounded drop-oldest queue, and only
the database writer thread writes events.

## Change guidelines

- Keep changes focused and explain behavior changes in the pull request.
- Add or update tests for bug fixes, settings changes, and new UI behavior.
- Keep settings wired to runtime behavior. If a setting only takes effect on
  the next launch, say so in the UI or documentation.
- Preserve the palette and high-contrast structural rules in
  [docs/DESIGN.md](docs/DESIGN.md).
- Update docs under `docs/` or the README when user-facing behavior changes.
- Do not commit downloaded models, build output, databases, secrets, or camera
  media.

## Pull requests

The pull request template lists the checks and notes maintainers look for.
Small, reviewable pull requests with tests and a short rationale are easiest
to merge.

## License

By contributing, you agree that your contributions are licensed under the MIT
License in [LICENSE](LICENSE).
