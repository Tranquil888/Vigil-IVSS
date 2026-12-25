"""Download the three dlib model files Vigil needs.

    python scripts/fetch_models.py --dest models

Nothing is downloaded by the application at run time. Fetch the files once,
point ``face.models_dir`` at them if they do not live in the default models
directory, and Vigil will report a degraded backend until they are present.
"""

from __future__ import annotations

import argparse
import bz2
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import List, NamedTuple, Optional

CHUNK_SIZE = 1 << 20
USER_AGENT = "Vigil-model-fetch/3.3.0"
MAX_ARCHIVE_BYTES = 80 * 1024 * 1024
LEGACY_SHAPE_MODEL = "shape_predictor_68_face_landmarks.dat"


class Model(NamedTuple):
    filename: str
    url: str
    min_bytes: int
    purpose: str
    sha256: str
    max_bytes: int


# The SHA256 hashes and exact decompressed sizes pin the three canonical
# dlib.net model files; a redirect, mirror change, or corrupted archive fails
# before the file is installed.
MODELS = (
    Model(
        "mmod_human_face_detector.dat",
        "https://dlib.net/files/mmod_human_face_detector.dat.bz2",
        700_000,
        "CNN face detector",
        "4cb19393e2fbaf2b1609a9319ad5386618c886a6234ec1b971f3e87c85d87fe6",
        729_940,
    ),
    Model(
        "shape_predictor_5_face_landmarks.dat",
        "https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2",
        9_000_000,
        "5 point landmark predictor (CC0, preferred)",
        "c4b1e9804792707d3a405c2c16a80a20269e6675021f64a41d30fffafbc41888",
        9_150_489,
    ),
    Model(
        "dlib_face_recognition_resnet_model_v1.dat",
        "https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2",
        20_000_000,
        "ResNet face embedding model",
        "55533b28a95800a551ba546ba62fe69625c7e95a7061c338adffead08719da30",
        22_466_066,
    ),
)


def human_size(count: int) -> str:
    size = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return "%.1f %s" % (size, unit)
        size /= 1024.0
    return "%.1f GB" % size


def existing_files(dest: Path) -> List[Path]:
    files = [
        dest / model.filename
        for model in MODELS
        if (dest / model.filename).is_file()
    ]
    legacy = dest / LEGACY_SHAPE_MODEL
    if legacy.is_file():
        files.append(legacy)
    return files


def download(url: str, target: Path) -> None:
    if not str(url).lower().startswith("https://"):
        raise OSError("refusing a non-HTTPS download URL")
    try:
        _download_urllib(url, target)
    except Exception:
        if not _download_curl(url, target):
            raise


def _download_curl(url: str, target: Path) -> bool:
    """Fallback for Python builds whose TLS stack cannot reach the mirror."""
    curl = shutil.which("curl")
    if not curl:
        return False
    print("  urllib failed, retrying with %s" % curl)
    result = subprocess.run(
        [
            curl,
            "-L",
            "--fail",
            "--retry",
            "3",
            "--proto",
            "=https",
            "--tlsv1.2",
            "--max-filesize",
            str(MAX_ARCHIVE_BYTES),
            "-o",
            str(target),
            url,
        ],
        stdout=subprocess.DEVNULL,
    )
    return (
        result.returncode == 0
        and target.is_file()
        and 0 < target.stat().st_size <= MAX_ARCHIVE_BYTES
    )


class _HttpsOnlyRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if not str(target).lower().startswith("https://"):
            raise OSError("refusing a non-HTTPS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download_urllib(url: str, target: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    opener = urllib.request.build_opener(_HttpsOnlyRedirectHandler())
    with opener.open(request, timeout=60) as response:
        expected = response.headers.get("Content-Length")
        total = int(expected) if expected and expected.isdigit() else 0
        if total > MAX_ARCHIVE_BYTES:
            raise OSError("the archive is larger than the allowed maximum")
        written = 0
        with target.open("wb") as handle:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                written += len(chunk)
                if written > MAX_ARCHIVE_BYTES:
                    raise OSError("the archive is larger than the allowed maximum")
                handle.write(chunk)
                if total:
                    print(
                        "\r  %5.1f%%  %s of %s"
                        % (100.0 * written / total, human_size(written), human_size(total)),
                        end="",
                        flush=True,
                    )
        if total:
            print()
        if written == 0:
            raise OSError("the server returned an empty file")


def extract(archive: Path, target: Path, max_bytes: int = 0) -> tuple:
    written = 0
    digest = hashlib.sha256()
    with bz2.open(archive, "rb") as source, target.open("wb") as handle:
        while True:
            chunk = source.read(CHUNK_SIZE)
            if not chunk:
                break
            written += len(chunk)
            if max_bytes and written > max_bytes:
                raise OSError(
                    "archive exceeds %s bytes after decompression"
                    % human_size(max_bytes)
                )
            digest.update(chunk)
            handle.write(chunk)
    return written, digest.hexdigest()


def fetch_one(model: Model, dest: Path, keep_archive: bool) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    final_path = dest / model.filename
    archive = dest / (model.filename + ".bz2")

    print("%s (%s)" % (model.filename, model.purpose))
    print("  from %s" % model.url)
    download(model.url, archive)
    if archive.stat().st_size > MAX_ARCHIVE_BYTES:
        raise OSError("%s archive is too large" % model.filename)

    handle, partial_name = tempfile.mkstemp(
        prefix=model.filename + ".", suffix=".part", dir=str(dest)
    )
    os.close(handle)
    partial = Path(partial_name)
    try:
        size, digest = extract(archive, partial, max_bytes=model.max_bytes)
        if size < model.min_bytes:
            raise OSError(
                "%s is %s after extraction, expected at least %s"
                % (model.filename, human_size(size), human_size(model.min_bytes))
            )
        if digest.lower() != model.sha256.lower():
            raise OSError(
                "%s failed SHA256 verification (got %s)" % (model.filename, digest)
            )
        os.replace(str(partial), str(final_path))
    finally:
        if partial.exists():
            partial.unlink()
        if not keep_archive and archive.exists():
            archive.unlink()

    print("  wrote %s (%s)" % (final_path, human_size(final_path.stat().st_size)))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest",
        default="models",
        help="directory that receives the three .dat files (default: models)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite model files that already exist",
    )
    parser.add_argument(
        "--keep-archive",
        action="store_true",
        help="keep the .bz2 downloads next to the extracted files",
    )
    args = parser.parse_args(argv)

    dest = Path(args.dest).expanduser()
    present = existing_files(dest)
    if present and not args.force:
        print("Refusing to overwrite %d existing file(s):" % len(present))
        for path in present:
            print("  %s" % path)
        print("Pass --force to replace them.")
        return 2

    for model in MODELS:
        try:
            fetch_one(model, dest, args.keep_archive)
        except urllib.error.URLError as err:
            print("Download failed for %s: %s" % (model.filename, err), file=sys.stderr)
            return 1
        except (OSError, EOFError) as err:
            print("Cannot install %s: %s" % (model.filename, err), file=sys.stderr)
            return 1

    print()
    print("Models are ready in %s" % dest.resolve())
    print("Set face.models_dir in config.toml if this is not the default location.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
