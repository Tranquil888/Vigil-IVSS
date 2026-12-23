import bz2
import hashlib
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "fetch_models.py"


def load_script():
    spec = importlib.util.spec_from_file_location("fetch_models", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


fetcher = load_script()


def test_models_pin_sha256_and_exact_size_limits():
    assert len(fetcher.MODELS) == 3
    names = {model.filename for model in fetcher.MODELS}
    assert names == {
        "mmod_human_face_detector.dat",
        "shape_predictor_68_face_landmarks.dat",
        "dlib_face_recognition_resnet_model_v1.dat",
    }
    for model in fetcher.MODELS:
        assert len(model.sha256) == 64
        int(model.sha256, 16)
        assert 0 < model.min_bytes <= model.max_bytes
    detector = next(
        model for model in fetcher.MODELS if model.filename.startswith("mmod_")
    )
    assert detector.max_bytes == 729940
    assert detector.min_bytes < 1_000_000


def _fake_download(payload):
    archive_bytes = bz2.compress(payload)

    def download(url, archive):
        archive.write_bytes(archive_bytes)

    return download


def test_fetch_one_rejects_sha256_mismatch_and_cleans_up(tmp_path, monkeypatch):
    model = fetcher.Model(
        "m.dat", "https://example.test/m.bz2", 1, "test", "0" * 64, 100
    )
    monkeypatch.setattr(fetcher, "download", _fake_download(b"payload"))

    with pytest.raises(OSError, match="SHA256"):
        fetcher.fetch_one(model, tmp_path, keep_archive=False)

    assert not (tmp_path / "m.dat").exists()
    assert not list(tmp_path.glob("*.part"))
    assert not list(tmp_path.glob("*.bz2"))


def test_fetch_one_accepts_matching_sha256(tmp_path, monkeypatch):
    payload = b"payload"
    digest = hashlib.sha256(payload).hexdigest()
    model = fetcher.Model(
        "m.dat", "https://example.test/m.bz2", 1, "test", digest, len(payload)
    )
    monkeypatch.setattr(fetcher, "download", _fake_download(payload))

    fetcher.fetch_one(model, tmp_path, keep_archive=True)

    assert (tmp_path / "m.dat").read_bytes() == payload
    assert (tmp_path / "m.dat.bz2").is_file()


def test_extract_enforces_maximum_decompressed_size(tmp_path):
    archive = tmp_path / "bomb.bz2"
    archive.write_bytes(bz2.compress(b"x" * 4096))
    target = tmp_path / "out.bin"

    with pytest.raises(OSError, match="exceeds"):
        fetcher.extract(archive, target, max_bytes=100)

    assert target.stat().st_size <= 100


def test_download_refuses_non_https_urls(tmp_path):
    with pytest.raises(OSError, match="non-HTTPS"):
        fetcher.download("http://example.test/m.bz2", tmp_path / "m.bz2")


def test_curl_fallback_restricts_protocols_and_https(monkeypatch, tmp_path):
    from types import SimpleNamespace

    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = list(args)
        target = Path(args[args.index("-o") + 1])
        target.write_bytes(b"archive")
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(fetcher.shutil, "which", lambda name: "/usr/bin/curl")
    monkeypatch.setattr(fetcher.subprocess, "run", fake_run)

    target = tmp_path / "model.bz2"
    assert fetcher._download_curl("https://dlib.net/files/m.bz2", target) is True

    args = calls["args"]
    assert "--proto" in args
    assert "=https" in args
    assert "--tlsv1.2" in args
    assert "--max-filesize" in args
