import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from vigil.analysis import backend as backend_module
from vigil.analysis.backend import (
    CNN_MODEL,
    FACE_MODEL,
    LEGACY_SHAPE_MODEL,
    SHAPE_MODEL,
    resolve_shape_model,
)
from vigil.cli import main

ROOT = Path(__file__).resolve().parents[1]


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    return code, out.getvalue(), err.getvalue()


def load_script(name):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_five_point_shape_model_is_preferred_with_legacy_fallback(tmp_path):
    assert SHAPE_MODEL == "shape_predictor_5_face_landmarks.dat"
    assert LEGACY_SHAPE_MODEL == "shape_predictor_68_face_landmarks.dat"
    assert resolve_shape_model(tmp_path) is None
    (tmp_path / LEGACY_SHAPE_MODEL).write_bytes(b"legacy")
    assert resolve_shape_model(tmp_path).name == LEGACY_SHAPE_MODEL
    (tmp_path / SHAPE_MODEL).write_bytes(b"five")
    assert resolve_shape_model(tmp_path).name == SHAPE_MODEL


@pytest.mark.models
def test_probe_accepts_five_point_and_legacy_shape_models(tmp_path):
    pytest.importorskip("dlib")
    (tmp_path / CNN_MODEL).write_bytes(b"stub")
    (tmp_path / FACE_MODEL).write_bytes(b"stub")
    (tmp_path / SHAPE_MODEL).write_bytes(b"stub")
    status = backend_module.probe_backend(
        backend_module.FaceConfig(detector="dlib_cnn"), tmp_path
    )
    assert "recognition is disabled" not in status.reason.lower()
    assert status.shape_model == SHAPE_MODEL
    (tmp_path / SHAPE_MODEL).unlink()
    (tmp_path / LEGACY_SHAPE_MODEL).write_bytes(b"legacy")
    status = backend_module.probe_backend(
        backend_module.FaceConfig(detector="dlib_cnn"), tmp_path
    )
    assert "recognition is disabled" not in status.reason.lower()
    assert status.shape_model == LEGACY_SHAPE_MODEL


def test_fetch_models_uses_five_point_model_and_legacy_refusal(tmp_path):
    fetcher = load_script("fetch_models.py")
    names = {model.filename for model in fetcher.MODELS}
    assert SHAPE_MODEL in names
    assert LEGACY_SHAPE_MODEL not in names
    shape = next(model for model in fetcher.MODELS if model.filename == SHAPE_MODEL)
    assert shape.url == "https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2"
    assert len(shape.sha256) == 64
    assert shape.sha256 == "c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888"
    assert shape.max_bytes == 9_150_489
    assert shape.min_bytes < shape.max_bytes
    legacy = tmp_path / LEGACY_SHAPE_MODEL
    legacy.write_bytes(b"keep")
    assert legacy in fetcher.existing_files(tmp_path)


def test_license_registry_and_sbom_are_complete():
    from vigil.licenses import component_names, license_report, model_notices, sbom

    report = license_report()
    names = component_names()
    for expected in (
        "vigil",
        "opencv-python-headless",
        "numpy",
        "pydantic",
        "SQLAlchemy",
        "PySide6-Essentials",
        "PyAV",
        "cryptography",
        "dlib",
        "InsightFace",
        "onnxruntime",
    ):
        assert expected in names
    assert report["vigil"]["license"] == "MIT"
    for component in report["components"]:
        assert component["name"]
        assert component["license"]
        assert component["source"]
    models = model_notices()
    assert any("shape_predictor_5" in item["file"] for item in models)
    assert any(item["license"] == "CC0-1.0" for item in models)
    assert any("non-commercial" in item["notice"].lower() for item in models)
    bom = sbom()
    assert bom["bomFormat"] == "CycloneDX"
    assert bom["specVersion"] == "1.5"
    assert any(item["name"] == "vigil" for item in bom["components"])
    assert any(item["name"] == "InsightFace" for item in bom["components"])
    assert bom["metadata"]["component"]["name"] == "vigil"


def test_license_bundle_and_scripts_exist():
    bundle = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    for expected in (
        "Vigil",
        "MIT",
        "PySide6",
        "LGPL",
        "FFmpeg",
        "InsightFace",
        "non-commercial",
        "shape_predictor_5",
        "CC0",
        "NOT LEGAL ADVICE",
    ):
        assert expected in bundle
    checker = load_script("license_check.py")
    assert checker.check()["ok"] is True
    generator = ROOT / "scripts" / "generate_sbom.py"
    assert generator.is_file()


def test_cli_licenses_and_sbom_json(tmp_path):
    code, out, err = run_cli(["licenses", "--json"])
    assert code == 0, err
    data = json.loads(out)
    assert data["vigil"]["license"] == "MIT"
    assert data["components"]
    output = tmp_path / "sbom.json"
    code, out, err = run_cli(["sbom", "--output", str(output)])
    assert code == 0, err
    bom = json.loads(output.read_text(encoding="utf-8"))
    assert bom["bomFormat"] == "CycloneDX"


def test_platform_policy_metadata_and_docs():
    import tomlkit

    data = tomlkit.parse((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project = data["project"]
    assert "3.12" in project["requires-python"]
    assert "3.9" not in project["requires-python"]
    extras = project["optional-dependencies"]
    for name in ("server", "record", "gui", "dlib", "insightface", "dev"):
        assert name in extras
    assert any("av" in dep.lower() for dep in extras["record"])
    assert any("dlib" in dep.lower() for dep in extras["dlib"])
    assert (ROOT / "docs" / "dependencies.md").is_file()
    assert (ROOT / "docs" / "platforms.md").is_file()
    assert (ROOT / "constraints" / "recommended.txt").is_file()
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for expected in ("3.12", "3.13", "3.14", "pip-audit", "sbom", "license"):
        assert expected in ci
    assert "3.9" not in ci
