import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_fetch_dataset_rejects_path_traversal_and_escaping_names(monkeypatch):
    module = load("fetch_dataset.py")
    entries = [
        {
            "type": "file",
            "path": "dataset/alice/ok.jpg",
            "size": 10,
            "oid": "a" * 40,
        },
        {
            "type": "file",
            "path": "dataset/bob/../../evil.jpg",
            "size": 10,
            "oid": "b" * 40,
        },
        {
            "type": "file",
            "path": "dataset/bob/..\\evil.jpg",
            "size": 10,
            "oid": "c" * 40,
        },
        {
            "type": "file",
            "path": "dataset//absolute.jpg",
            "size": 10,
            "oid": "d" * 40,
        },
        {
            "type": "file",
            "path": "dataset/bob/sub/../x.jpg",
            "size": 10,
            "oid": "e" * 40,
        },
        {
            "type": "file",
            "path": "other/alice/ok.jpg",
            "size": 10,
            "oid": "f" * 40,
        },
        {
            "type": "file",
            "path": "dataset/../dataset/alice/ok.jpg",
            "size": 10,
            "oid": "1" * 40,
        },
        {
            "type": "file",
            "path": "dataset/alice/ok.jpg?x=1",
            "size": 10,
            "oid": "2" * 40,
        },
        {
            "type": "file",
            "path": "dataset/alice/ok.jpg#frag",
            "size": 10,
            "oid": "3" * 40,
        },
    ]
    monkeypatch.setattr(module, "fetch_json", lambda url: entries)

    remotes = module.list_tree(module.PRESETS["faces-52"])

    assert [remote.local.as_posix() for remote in remotes] == [
        "faces-52/alice/ok.jpg"
    ]
    assert remotes[0].git_oid == "a" * 40
    assert remotes[0].sha256 is None


def test_fetch_dataset_lfs_entry_uses_content_sha256_only(monkeypatch):
    module = load("fetch_dataset.py")
    sha256 = "4" * 64
    entries = [
        {
            "type": "file",
            "path": "dataset/alice/ok.jpg",
            "size": 10,
            "oid": "a" * 40,
            "lfs": {"oid": sha256, "size": 10},
        }
    ]
    monkeypatch.setattr(module, "fetch_json", lambda url: entries)

    remotes = module.list_tree(module.PRESETS["faces-52"])

    assert len(remotes) == 1
    assert remotes[0].sha256 == sha256
    assert remotes[0].git_oid is None


def test_fetch_dataset_pins_revisions_and_verifies_content():
    module = load("fetch_dataset.py")
    for preset in module.PRESETS.values():
        assert len(preset.revision) == 40
        int(preset.revision, 16)

    seen = []
    module.fetch_json = lambda url: seen.append(url) or []
    module.list_tree(module.PRESETS["faces-52"])
    assert "/tree/%s/" % module.PRESETS["faces-52"].revision in seen[0]


def test_fetch_dataset_verifies_size_and_hashes(monkeypatch, tmp_path):
    import hashlib

    module = load("fetch_dataset.py")
    payload = b"dataset"
    target = tmp_path / "file.part"
    target.write_bytes(payload)
    good = module.Remote(
        "dataset/alice/ok.jpg",
        Path("faces-52/alice/ok.jpg"),
        len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        git_oid=None,
    )
    module._verify_file(target, good)

    bad = good._replace(sha256="0" * 64)
    with pytest.raises(OSError, match="SHA256"):
        module._verify_file(target, bad)

    git_ok = module.Remote(
        "dataset/alice/ok.jpg",
        Path("faces-52/alice/ok.jpg"),
        len(payload),
        sha256=None,
        git_oid=hashlib.sha1(b"blob %d\0" % len(payload) + payload).hexdigest(),
    )
    module._verify_file(target, git_ok)
    with pytest.raises(OSError, match="git object"):
        module._verify_file(target, git_ok._replace(git_oid="0" * 40))


def test_fetch_dataset_rejects_corrupt_existing_file_with_matching_size(
    monkeypatch, tmp_path
):
    import hashlib

    module = load("fetch_dataset.py")
    dest = tmp_path / "data"
    target = dest / "faces-52" / "alice" / "ok.jpg"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"x" * 10)
    good = module.Remote(
        "dataset/alice/ok.jpg",
        Path("faces-52/alice/ok.jpg"),
        10,
        sha256=hashlib.sha256(b"otherbytes").hexdigest(),
        git_oid=None,
    )
    monkeypatch.setattr(module, "list_tree", lambda preset: [good])
    got = {}

    def fake_download(url, path, attempts=3, verify=None):
        got["verify"] = verify
        raise OSError("stop after planning")

    monkeypatch.setattr(module, "download", fake_download)
    status = module.sync_preset(
        module.PRESETS["faces-52"], dest, force=False, dry_run=False
    )
    assert status == 1
    assert got["verify"] is not None


def test_fetch_dataset_curl_restricts_protocols_and_https(monkeypatch, tmp_path):
    from types import SimpleNamespace

    module = load("fetch_dataset.py")
    calls = {}

    def fake_run(args, **kwargs):
        calls["args"] = list(args)
        target = Path(args[args.index("-o") + 1])
        target.write_bytes(b"dataset")
        return SimpleNamespace(returncode=0, stderr=b"")

    monkeypatch.setattr(module, "curl_path", lambda: "/usr/bin/curl")
    monkeypatch.setattr(module.subprocess, "run", fake_run)

    target = tmp_path / "file.part"
    module._download_curl("https://huggingface.co/datasets/x/y/resolve/main/f", target, 3)

    args = calls["args"]
    assert "--proto" in args
    assert "=https" in args
    assert "--tlsv1.2" in args
    assert "--max-filesize" in args


def test_fetch_dataset_rejects_malformed_digest_metadata(monkeypatch):
    module = load("fetch_dataset.py")
    entries = [
        {
            "type": "file",
            "path": "dataset/alice/ok.jpg",
            "size": 10,
            "lfs": {"oid": "not-a-sha256"},
        }
    ]
    monkeypatch.setattr(module, "fetch_json", lambda url: entries)
    assert module.list_tree(module.PRESETS["faces-52"]) == []


def test_parse_member_rejects_path_like_parts():
    builder = load("build_chokepoint.py")

    assert builder.parse_member("P1E_S1_C1/0003/00001930.pgm") == (
        "P1E_S1_C1",
        "0003",
        1930,
    )
    assert builder.parse_member("../0003/00001930.pgm") is None
    assert builder.parse_member("P1E_S1_C1/../00001930.pgm") is None
    assert builder.parse_member("P1E_S1_C1/0003\\..\\x/00000001.pgm") is None
    assert builder.parse_member("P1E_S1_C1/0003/..0001.pgm") is None
    assert builder.parse_member("P1E_S1_C1/0003/00001930.pgm ") is None
