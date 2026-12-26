"""Packaging assets: model fetch, spec, and build scripts."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MODEL_URLS = (
    "https://dlib.net/files/mmod_human_face_detector.dat.bz2",
    "https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2",
    "https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2",
)
CUDA_DLLS = ("cudnn64_9.dll", "cudart64_12.dll", "cublasLt64_12.dll")


def test_fetch_models_lists_the_three_canonical_urls():
    text = (ROOT / "scripts" / "fetch_models.py").read_text(encoding="utf-8")

    for url in MODEL_URLS:
        assert url in text


def test_fetch_models_refuses_to_overwrite_without_force(tmp_path):
    existing = tmp_path / "shape_predictor_68_face_landmarks.dat"
    existing.write_bytes(b"keep me")

    result = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "fetch_models.py"),
            "--dest",
            str(tmp_path),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode != 0
    assert "--force" in (result.stdout + result.stderr)
    assert existing.read_bytes() == b"keep me"


def test_brand_assets_and_readme_logo_exist():
    root = ROOT
    for relative in (
        "src/vigil/web/static/emblem.png",
        "src/vigil/web/static/wordmark.png",
        "src/vigil/web/static/icon-192.png",
        "src/vigil/web/static/icon-512.png",
        "src/vigil/web/static/icon.svg",
        "src/vigil/gui/resources/vigil_emblem.png",
        "src/vigil/gui/resources/vigil_wordmark.png",
        "src/vigil/gui/resources/vigil.ico",
        "docs/images/vigil-emblem.png",
        "docs/images/vigil-wordmark.png",
    ):
        path = root / relative
        assert path.is_file() and path.stat().st_size > 0, relative
    readme = (root / "README.MD").read_text(encoding="utf-8")
    assert "docs/images/vigil-emblem.png" in readme
    assert "docs/images/vigil-wordmark.png" in readme
    spec = (root / "packaging" / "vigil.spec").read_text(encoding="utf-8")
    assert "vigil.ico" in spec
    iss = (root / "packaging" / "vigil.iss").read_text(encoding="utf-8")
    assert "SetupIconFile" in iss and "vigil.ico" in iss
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "gui/resources/*.ico" in pyproject


def test_spec_builds_a_onedir_bundle():
    text = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")

    assert "COLLECT(" in text
    assert "entry.py" in text
    assert "dlib" in text
    assert '"PIL"' in text


def test_release_check_excludes_bundled_pillow():
    text = (ROOT / "scripts" / "release_check.ps1").read_text(encoding="utf-8")
    assert "no bundled Pillow" in text
    assert "_internal" in text


def test_spec_and_cuda_script_list_the_cuda_dlls():
    spec = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")
    script = (ROOT / "scripts" / "build_cuda.ps1").read_text(encoding="utf-8")

    for dll in CUDA_DLLS:
        assert dll in spec
        assert dll in script
    assert "Get-AuthenticodeSignature" in spec
    assert "NVIDIA" in spec
    assert "cuda-dlls.sha256" in spec
    assert "Get-AuthenticodeSignature" in script
    assert "NVIDIA" in script
    assert "cuda-dlls.sha256" in script


def test_app_entry_enables_frozen_multiprocessing():
    text = (ROOT / "src" / "vigil" / "app.py").read_text(encoding="utf-8")

    assert "multiprocessing.freeze_support()" in text


def test_build_scripts_exist():
    for name in ("build_cpu.ps1", "build_cuda.ps1", "setup_env.ps1"):
        assert (ROOT / "scripts" / name).is_file()


def test_portable_zip_script_wraps_the_onedir_bundle():
    text = (ROOT / "scripts" / "build_portable.ps1").read_text(encoding="utf-8")

    assert "Vigil.exe" in text
    assert "ZipFile" in text
    assert "Vigil-portable-" in text
    assert "Get-FileHash" in text


def test_installer_script_uses_inno_setup_without_downloading_it():
    script = (ROOT / "scripts" / "build_installer.ps1").read_text(encoding="utf-8")
    iss = (ROOT / "packaging" / "vigil.iss").read_text(encoding="utf-8")

    assert "iscc" in script.lower()
    assert "Inno Setup 6" in script
    assert "Invoke-WebRequest" not in script
    assert "dist\\Vigil\\*" in iss
    assert "Vigil.exe" in iss
    assert "--web" in iss


def test_spec_collects_cryptography_for_the_secret_store():
    spec = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")

    assert "cryptography" in spec


def test_release_check_script_guards_the_frozen_startup():
    text = (ROOT / "scripts" / "release_check.ps1").read_text(encoding="utf-8")

    for item in ("Vigil.exe", "Start-Process", "app.unhandled", "face.backend"):
        assert item in text
    assert 'onnxruntime*.pyd' in text and "-Recurse" in text


def test_pyproject_keeps_qt_out_of_base_dependencies():
    import tomlkit

    data = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = list(data["project"]["dependencies"])
    assert not any(dep.lower().startswith("pyside6") for dep in deps)
    extras = data["project"]["optional-dependencies"]
    assert any(dep.lower().startswith("pyside6") for dep in extras["gui"])
    assert not any(dep.lower().startswith("pyside6") for dep in extras["dev"])


def test_console_scripts_split_cli_and_gui():
    import tomlkit

    data = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert data["project"]["scripts"]["vigil"] == "vigil.cli:main"
    assert data["project"]["gui-scripts"]["vigil-gui"] == "vigil.app:main"


def test_pyproject_exposes_optional_insightface_extra():
    import tomlkit

    data = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    deps = list(data["project"]["dependencies"])
    assert not any("insightface" in dep.lower() for dep in deps)
    assert not any("onnxruntime" in dep.lower() for dep in deps)
    extra = data["project"]["optional-dependencies"]["insightface"]
    assert any("insightface" in dep.lower() for dep in extra)
    assert any("onnxruntime" in dep.lower() for dep in extra)


def test_fetch_insightface_script_exists_with_verified_release_url():
    script = ROOT / "scripts" / "fetch_insightface.py"
    assert script.is_file()
    text = script.read_text(encoding="utf-8")
    assert "insightface/releases/download/v0.7" in text
    assert "buffalo_s.zip" in text


def test_setup_env_requires_license_switch_for_insightface():
    text = (ROOT / "scripts" / "setup_env.ps1").read_text(encoding="utf-8")
    assert "AcceptInsightFaceLicense" in text
    assert "--accept-license" in text
    assert "non-commercial" in text.lower()


def test_linux_installer_supports_opt_in_insightface_with_license():
    text = (ROOT / "deploy" / "install_linux.sh").read_text(encoding="utf-8")
    assert "--insightface" in text
    assert "--accept-insightface-license" in text
    assert "fetch_insightface.py" in text
    assert "--accept-license" in text
    assert "non-commercial" in text.lower()


def test_default_artifacts_ship_a_browser_playable_media_stack():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "ffmpeg" in dockerfile
    assert "[record,onnx,mqtt]" in dockerfile
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "[record,onnx,mqtt]" in compose

    installer = (ROOT / "deploy" / "install_linux.sh").read_text(encoding="utf-8")
    assert "ffmpeg" in installer
    assert "[record,onnx,mqtt]" in installer

    spec = (ROOT / "packaging" / "vigil.spec").read_text(encoding="utf-8")
    assert '"av"' in spec or "'av'" in spec
    assert "cli_entry.py" in spec
    assert "vigil-cli" in spec


def test_setup_and_build_scripts_include_record_onnx_mqtt_extras():
    setup = (ROOT / "scripts" / "setup_env.ps1").read_text(encoding="utf-8")
    assert "record" in setup and "onnx" in setup and "mqtt" in setup
    build = (ROOT / "scripts" / "build_cpu.ps1").read_text(encoding="utf-8")
    assert "record" in build and "onnx" in build and "mqtt" in build
