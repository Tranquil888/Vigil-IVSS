import hashlib
import importlib.util
import zipfile
from pathlib import Path

import pytest


def load_script():
    script = Path(__file__).resolve().parents[1] / "scripts" / "fetch_insightface.py"
    spec = importlib.util.spec_from_file_location("fetch_insightface", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def fetcher():
    return load_script()


import pytest  # noqa: E402


def test_packs_pin_zip_hashes_and_required_members(fetcher):
    assert set(fetcher.PACKS) >= {"buffalo_s", "buffalo_sc", "buffalo_l"}
    for pack in fetcher.PACKS.values():
        assert len(pack.archive_sha256) == 64
        int(pack.archive_sha256, 16)
        assert pack.archive_bytes > 0
        names = {name for name, _size in pack.members}
        assert any(name.startswith("det_") for name in names)
        assert any(name.startswith("w600k_") for name in names)
        assert pack.members
    assert fetcher.PACKS["buffalo_s"].archive_sha256 == (
        "d85a87f503f691807cd8bb97128bdf7a0660326cd9cd02657127fa978bab8b5e"
    )


def _make_zip(path, members):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return path


def _pack_for(fetcher, archive, members):
    return fetcher.Pack(
        name="testpack",
        url="https://example.test/testpack.zip",
        archive_bytes=archive.stat().st_size,
        archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
        members=tuple((name, len(payload)) for name, payload in members.items()),
    )


def test_extract_pack_writes_only_declared_members(fetcher, tmp_path):
    archive = _make_zip(
        tmp_path / "pack.zip",
        {
            "det_500m.onnx": b"detector",
            "w600k_mbf.onnx": b"recognizer",
            "large_unused.onnx": b"x" * 1000,
        },
    )
    members = {"det_500m.onnx": b"detector", "w600k_mbf.onnx": b"recognizer"}
    pack = _pack_for(fetcher, archive, members)
    target = tmp_path / "out"

    fetcher.extract_pack(archive, target, pack)

    assert (target / "det_500m.onnx").read_bytes() == b"detector"
    assert (target / "w600k_mbf.onnx").read_bytes() == b"recognizer"
    assert not (target / "large_unused.onnx").exists()


def test_extract_pack_rejects_checksum_mismatch_without_partial_files(fetcher, tmp_path):
    archive = _make_zip(tmp_path / "pack.zip", {"det_500m.onnx": b"payload"})
    pack = fetcher.Pack(
        "bad",
        "https://example.test/bad.zip",
        archive.stat().st_size,
        "0" * 64,
        (("det_500m.onnx", len(b"payload")),),
    )
    target = tmp_path / "out"
    with pytest.raises(OSError, match="SHA256"):
        fetcher.extract_pack(archive, target, pack)
    assert not target.exists() or not any(target.iterdir())


def test_extract_pack_rejects_wrong_member_size(fetcher, tmp_path):
    archive = _make_zip(tmp_path / "pack.zip", {"det_500m.onnx": b"short"})
    pack = fetcher.Pack(
        "bad",
        "https://example.test/bad.zip",
        archive.stat().st_size,
        hashlib.sha256(archive.read_bytes()).hexdigest(),
        (("det_500m.onnx", 999),),
    )
    with pytest.raises(OSError, match="size"):
        fetcher.extract_pack(archive, tmp_path / "out", pack)


def test_extract_pack_refuses_existing_files_unless_forced(fetcher, tmp_path):
    payload = b"new"
    archive = _make_zip(tmp_path / "pack.zip", {"det_500m.onnx": payload})
    pack = _pack_for(fetcher, archive, {"det_500m.onnx": payload})
    target = tmp_path / "out"
    target.mkdir()
    (target / "det_500m.onnx").write_bytes(b"old")

    with pytest.raises(OSError, match="exists"):
        fetcher.extract_pack(archive, target, pack)
    assert (target / "det_500m.onnx").read_bytes() == b"old"

    fetcher.extract_pack(archive, target, pack, force=True)
    assert (target / "det_500m.onnx").read_bytes() == payload


def test_https_redirect_handler_rejects_plain_http(fetcher):
    import urllib.request

    handler = fetcher._HttpsRedirectHandler()
    request = urllib.request.Request("https://example.test/a.zip")
    with pytest.raises(OSError, match="non-HTTPS"):
        handler.redirect_request(
            request, None, 302, "Found", {}, "http://example.test/a.zip"
        )


def test_existing_archives_reported_for_keep_archive(fetcher, tmp_path):
    pack = fetcher.PACKS["buffalo_s"]
    archive = tmp_path / "insightface" / (pack.name + ".zip")
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"existing")
    assert fetcher.existing_archives(tmp_path, pack) == [archive]


def test_extracted_pack_includes_model_license_notice(fetcher, tmp_path):
    archive = _make_zip(tmp_path / "pack.zip", {"det_500m.onnx": b"detector"})
    pack = _pack_for(fetcher, archive, {"det_500m.onnx": b"detector"})
    target = tmp_path / "out"
    fetcher.extract_pack(archive, target, pack)
    notice = (target / fetcher.MODEL_LICENSE_FILE).read_text(encoding="utf-8")
    assert "non-commercial research" in notice.lower()
    assert pack.url in notice
    assert "MIT" in notice


def test_main_requires_explicit_model_license_acceptance(fetcher, tmp_path, capsys):
    code = fetcher.main(
        ["--dest", str(tmp_path / "models"), "--pack", "buffalo_s"]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "--accept-license" in (captured.out + captured.err)
    assert "non-commercial" in (captured.out + captured.err).lower()


def test_main_can_show_model_license_without_downloading(
    fetcher, tmp_path, capsys
):
    code = fetcher.main(["--show-license"])
    captured = capsys.readouterr()
    assert code == 0
    assert "non-commercial research" in captured.out.lower()
    assert "MIT" in captured.out
