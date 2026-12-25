"""Audited model registry, verification and license-gated downloads."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import __version__
from .config.models import DetectionConfig, FaceConfig, VigilConfig

USER_AGENT = "Vigil-model-manager/%s" % __version__
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024


class ModelError(RuntimeError):
    pass


class ModelLicenseError(ModelError):
    pass


MODEL_REGISTRY: Dict[str, Dict[str, Any]] = {
    "mmod_human_face_detector": {
        "kind": "dlib",
        "filename": "mmod_human_face_detector.dat",
        "url": "https://dlib.net/files/mmod_human_face_detector.dat.bz2",
        "sha256": "4cb19393e2fbaf2b1609a9319ad5386618c886a6234ec1b971f3e87c85d87fe6",
        "size_bytes": 729_940,
        "license": "CC0-1.0",
        "notice": "dlib CNN face detector model (CC0/public domain).",
        "audit_required": False,
        "fetch_command": "scripts/fetch_models.py",
    },
    "shape_predictor_5_face_landmarks": {
        "kind": "dlib",
        "filename": "shape_predictor_5_face_landmarks.dat",
        "url": "https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2",
        "sha256": "c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888",
        "size_bytes": 9_150_489,
        "license": "CC0-1.0",
        "notice": "Preferred CC0 5-point landmark model; replaces legacy 68-point model.",
        "audit_required": False,
        "fetch_command": "scripts/fetch_models.py",
    },
    "dlib_face_recognition_resnet_model_v1": {
        "kind": "dlib",
        "filename": "dlib_face_recognition_resnet_model_v1.dat",
        "url": "https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2",
        "sha256": "55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30",
        "size_bytes": 22_466_066,
        "license": "CC0-1.0",
        "notice": "dlib 128-d face recognition model (CC0/public domain).",
        "audit_required": False,
        "fetch_command": "scripts/fetch_models.py",
    },
    "insightface_buffalo_s": {
        "kind": "insightface",
        "pack": "buffalo_s",
        "filename": "insightface/buffalo_s/det_500m.onnx",
        "license": "Non-commercial research use only",
        "notice": "InsightFace buffalo_s weights: non-commercial research use only.",
        "audit_required": False,
        "url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_s.zip",
        "sha256": "d85a87f503f691807cd8bb97128bdf7a0660326cd9cd02657127fa978bab8b5e",
        "size_bytes": 127_607_557,
        "fetch_command": "scripts/fetch_insightface.py --pack buffalo_s --accept-license",
    },
    "insightface_buffalo_sc": {
        "kind": "insightface",
        "pack": "buffalo_sc",
        "filename": "insightface/buffalo_sc/det_500m.onnx",
        "license": "Non-commercial research use only",
        "notice": "InsightFace buffalo_sc weights: non-commercial research use only.",
        "audit_required": False,
        "url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_sc.zip",
        "sha256": "57d31b56b6ffa911c8a73cfc1707c73cab76efe7f13b675a05223bf42de47c72",
        "size_bytes": 14_969_382,
        "fetch_command": "scripts/fetch_insightface.py --pack buffalo_sc --accept-license",
    },
    "insightface_buffalo_l": {
        "kind": "insightface",
        "pack": "buffalo_l",
        "filename": "insightface/buffalo_l/det_10g.onnx",
        "license": "Non-commercial research use only",
        "notice": "InsightFace buffalo_l weights: non-commercial research use only.",
        "audit_required": False,
        "url": "https://github.com/deepinsight/insightface/releases/download/v0.7/buffalo_l.zip",
        "sha256": "80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f",
        "size_bytes": 288_621_354,
        "fetch_command": "scripts/fetch_insightface.py --pack buffalo_l --accept-license",
    },
    "nanodet_plus_m_1_5x_416": {
        "kind": "object",
        "filename": "nanodet_plus_m_1_5x_416.onnx",
        "url": "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/object_detection_nanodet/object_detection_nanodet_2022nov.onnx",
        "sha256": "4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186",
        "size_bytes": 3_800_954,
        "input_size": 416,
        "license": "Apache-2.0 (OpenCV Zoo model directory; NanoDet)",
        "notice": (
            "OpenCV Zoo object_detection_nanodet directory is Apache-2.0; "
            "NanoDet weights/scripts are Apache-2.0 (RangiLyu/nanodet). "
            "Trained/evaluated on COCO 2017; review COCO dataset/image terms "
            "for your jurisdiction before commercial use. User-fetched only."
        ),
        "audit_required": False,
        "fetch_command": "scripts/fetch_objects.py --model nanodet_plus_m_1_5x_416 --accept-license",
    },
    "ssd_mobilenet_v2": {
        "kind": "object",
        "filename": "ssd_mobilenet_v2.onnx",
        "url": "",
        "sha256": "",
        "license": "License audit required before download",
        "notice": (
            "No object detector weights are bundled. Audit the model and "
            "training dataset licenses before supplying a pinned URL/SHA256."
        ),
        "audit_required": True,
        "fetch_command": "",
    },
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _safe_filename(models_dir: Path, filename: str) -> Path:
    root = Path(models_dir).resolve()
    candidate = (root / filename).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as err:
        raise ModelError("model path escapes models directory") from err
    return candidate


def list_models(models_dir: Path) -> List[Dict[str, Any]]:
    root = Path(models_dir)
    result = []
    for name, entry in MODEL_REGISTRY.items():
        path = _safe_filename(root, entry["filename"])
        if entry["kind"] == "insightface":
            pack_dir = path.parent
            recognizer = "w600k_r50.onnx" if entry["pack"] == "buffalo_l" else "w600k_mbf.onnx"
            installed = path.is_file() and (pack_dir / recognizer).is_file()
            fetched_path = str(pack_dir) if installed else ""
        else:
            installed = path.is_file()
            fetched_path = str(path) if installed else ""
        item = dict(entry)
        item["id"] = name
        item["name"] = name
        item["installed"] = bool(installed)
        item["path"] = str(path)
        item["fetched_path"] = fetched_path
        item["source"] = str(entry.get("url") or entry.get("fetch_command") or "")
        item["size_bytes"] = int(entry.get("size_bytes") or 0)
        item["verified"] = bool(installed and verify_model(name, root).get("ok"))
        result.append(item)
    return result


def verify_model(name: str, models_dir: Path) -> Dict[str, Any]:
    entry = MODEL_REGISTRY.get(str(name))
    if entry is None:
        return {"ok": False, "reason": "unknown model", "name": name}
    path = _safe_filename(Path(models_dir), entry["filename"])
    if entry["kind"] == "insightface":
        try:
            from . import model_fetch

            pack = model_fetch.PACKS.get(str(entry.get("pack") or ""))
            if pack is None:
                return {
                    "ok": False,
                    "reason": "unknown InsightFace model pack",
                    "path": str(path),
                }
            return model_fetch.verify_pack(Path(models_dir), pack)
        except Exception as err:
            return {"ok": False, "reason": str(err), "path": str(path)}
    if not path.is_file():
        return {"ok": False, "reason": "model file is missing", "path": str(path)}
    expected = str(entry.get("sha256") or "")
    if not expected or not int(entry.get("size_bytes") or 0):
        return {
            "ok": False,
            "reason": "model has no pinned SHA256/size; audit it before trusting",
            "path": str(path),
        }
    actual = _sha256(path)
    if actual.lower() != expected.lower():
        return {
            "ok": False,
            "reason": "SHA256 mismatch",
            "path": str(path),
            "expected_sha256": expected,
            "actual_sha256": actual,
        }
    size = int(entry.get("size_bytes") or 0)
    if size and path.stat().st_size != size:
        return {
            "ok": False,
            "reason": "size mismatch",
            "path": str(path),
            "expected_size": size,
            "actual_size": path.stat().st_size,
        }
    return {"ok": True, "reason": "verified", "path": str(path), "sha256": actual}


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not str(target).lower().startswith("https://"):
            raise urllib.error.URLError("refusing a non-HTTPS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _default_download(url: str, target: Path) -> None:
    if not str(url).lower().startswith("https://"):
        raise ModelError("refusing a non-HTTPS model download")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    try:
        with opener.open(request, timeout=60) as response:
            expected = response.headers.get("Content-Length")
            if expected and expected.isdigit() and int(expected) > MAX_DOWNLOAD_BYTES:
                raise ModelError("model download exceeds the size limit")
            written = 0
            with target.open("wb") as handle:
                while True:
                    chunk = response.read(1 << 20)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > MAX_DOWNLOAD_BYTES:
                        raise ModelError("model download exceeds the size limit")
                    handle.write(chunk)
    except ModelError:
        raise
    except Exception as err:
        raise ModelError("download failed: %s" % err) from err


def fetch_model(
    name: str,
    models_dir: Path,
    *,
    accept_license: bool = False,
    url: Optional[str] = None,
    sha256: Optional[str] = None,
    download_fn: Optional[Callable[[str, Path], None]] = None,
) -> Dict[str, Any]:
    entry = MODEL_REGISTRY.get(str(name))
    if entry is None:
        raise ModelError("unknown model: %s" % name)
    if not accept_license:
        raise ModelLicenseError(
            "license acceptance is required for %s: %s" % (name, entry["license"])
        )
    if entry["kind"] == "insightface":
        from . import model_fetch

        pack = model_fetch.PACKS.get(str(entry.get("pack") or ""))
        if pack is None:
            raise ModelError("unknown InsightFace model pack: %s" % entry.get("pack"))
        try:
            target = model_fetch.fetch_pack(
                pack,
                Path(models_dir),
                force=True,
                download_fn=download_fn,
                quiet=True,
            )
        except OSError as err:
            raise ModelError(str(err)) from err
        return {
            "ok": True,
            "name": str(name),
            "id": str(name),
            "path": str(target),
            "license": entry.get("license"),
            "notice_path": str(target / model_fetch.MODEL_LICENSE_FILE),
            "sha256": pack.archive_sha256,
            "size_bytes": pack.archive_bytes,
        }
    chosen_url = str(url or entry.get("url") or "")
    chosen_sha = str(sha256 or entry.get("sha256") or "").lower()
    if entry.get("audit_required") and (not url or not sha256):
        raise ModelError(
            "%s requires an audited URL and pinned SHA256 before download" % name
        )
    if not chosen_url:
        raise ModelError("no download URL is configured for %s" % name)
    if not chosen_url.lower().startswith("https://"):
        raise ModelError("refusing a non-HTTPS model download URL")
    if len(chosen_sha) != 64 or any(char not in "0123456789abcdef" for char in chosen_sha):
        raise ModelError("a pinned 64-character SHA256 is required")
    root = Path(models_dir)
    root.mkdir(parents=True, exist_ok=True)
    final_path = _safe_filename(root, entry["filename"])
    final_path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=final_path.name + ".", suffix=".part", dir=str(final_path.parent))
    os.close(handle)
    temp = Path(temp_name)
    downloader = download_fn or _default_download
    try:
        downloader(chosen_url, temp)
        if not temp.is_file() or temp.stat().st_size <= 0:
            raise ModelError("download produced no file")
        actual = _sha256(temp)
        if actual != chosen_sha:
            raise ModelError("SHA256 mismatch (got %s)" % actual)
        os.replace(str(temp), str(final_path))
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
    notice = final_path.with_name(final_path.name + ".LICENSE.txt")
    notice.write_text(
        "%s\n\nLicense: %s\nSource: %s\nSHA256: %s\n"
        % (name, entry.get("license"), chosen_url, chosen_sha),
        encoding="utf-8",
    )
    return {
        "ok": True,
        "name": name,
        "path": str(final_path),
        "sha256": chosen_sha,
        "license": entry.get("license"),
        "notice_path": str(notice),
    }


def remove_model(name: str, models_dir: Path) -> Dict[str, Any]:
    entry = MODEL_REGISTRY.get(str(name))
    if entry is None:
        raise ModelError("unknown model: %s" % name)
    root = Path(models_dir)
    path = _safe_filename(root, entry["filename"])
    removed = False
    if entry["kind"] == "insightface":
        pack_dir = path.parent
        if pack_dir.is_dir() and pack_dir.name == entry["pack"]:
            shutil.rmtree(str(pack_dir))
            removed = True
    elif path.is_file():
        path.unlink()
        removed = True
    notice = path.with_name(path.name + ".LICENSE.txt")
    if notice.is_file():
        try:
            notice.unlink()
        except OSError:
            pass
    return {"ok": removed, "name": name, "path": str(path)}


def resolve_object_model_path(
    config: VigilConfig, models_dir: Path
) -> Optional[Path]:
    if config.detection.model_path:
        candidate = Path(config.detection.model_path).expanduser()
        return candidate if candidate.is_file() else None
    candidate = Path(models_dir) / ("%s.onnx" % config.detection.model)
    return candidate if candidate.is_file() else None
