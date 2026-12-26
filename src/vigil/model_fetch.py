"""Download verified InsightFace ONNX model packs for Vigil.

    python scripts/fetch_insightface.py --dest models --pack buffalo_s --accept-license
    python scripts/fetch_insightface.py --show-license

Only the detector and recognition files are extracted from the official
InsightFace v0.7 release archive. The archive SHA256 and each extracted file
size are pinned before anything is installed. A model license notice is written
beside the files and downloading requires explicit acceptance of the
non-commercial research terms. Vigil never downloads models at run time.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import urllib.parse
import zipfile
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

CHUNK_SIZE = 1 << 20
USER_AGENT = "Vigil-insightface-fetch/3.3.2"
MODEL_LICENSE_FILE = "MODEL.LICENSE.txt"
MODEL_LICENSE_HOMEPAGE = "https://github.com/deepinsight/insightface/tree/master/model_zoo"
MODEL_LICENSE_NOTICE = (
    "InsightFace pretrained model weights are provided for non-commercial "
    "research purposes only. They are not covered by Vigil's MIT license. "
    "Review the terms before downloading or using the files; commercial use "
    "requires permission from the InsightFace model publisher."
)
BASE_URL = (
    "https://github.com/deepinsight/insightface/releases/download/v0.7"
)


def license_text(pack: "Pack") -> str:
    return (
        "Vigil InsightFace model pack license notice\n"
        "===========================================\n\n"
        "Pack: %s\n"
        "Source archive: %s\n"
        "Archive SHA256: %s\n"
        "Model homepage: %s\n\n"
        "%s\n\n"
        "Individual model files in this directory are downloaded data files. "
        "Vigil's application source code is licensed under the MIT License; "
        "the InsightFace pretrained weights carry their own terms and are not "
        "redistributed by Vigil.\n" % (
            pack.name,
            pack.url,
            pack.archive_sha256,
            MODEL_LICENSE_HOMEPAGE,
            MODEL_LICENSE_NOTICE,
        )
    )


class Pack(NamedTuple):
    name: str
    url: str
    archive_bytes: int
    archive_sha256: str
    members: Tuple[Tuple[str, int], ...]


# SHA256 and byte counts were measured from the official v0.7 release zips.
# The extracted members are exact; extra landmark/attribute models in the
# archive are deliberately ignored because Vigil does not load them.
PACKS: Dict[str, Pack] = {
    "buffalo_s": Pack(
        "buffalo_s",
        BASE_URL + "/buffalo_s.zip",
        127_607_557,
        "d85a87f503f691807cd8bb97128bdf7a0660326cd9cd02657127fa978bab8b5e",
        (("det_500m.onnx", 2_524_817), ("w600k_mbf.onnx", 13_616_099)),
    ),
    "buffalo_sc": Pack(
        "buffalo_sc",
        BASE_URL + "/buffalo_sc.zip",
        14_969_382,
        "57d31b56b6ffa911c8a73cfc1707c73cab76efe7f13b675a05223bf42de47c72",
        (("det_500m.onnx", 2_524_817), ("w600k_mbf.onnx", 13_616_099)),
    ),
    "buffalo_l": Pack(
        "buffalo_l",
        BASE_URL + "/buffalo_l.zip",
        288_621_354,
        "80ffe37d8a5940d59a7384c201a2a38d4741f2f3c51eef46ebb28218a7b0ca2f",
        (("det_10g.onnx", 16_923_827), ("w600k_r50.onnx", 174_383_860)),
    ),
}


def human_size(count: int) -> str:
    size = float(count)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return "%.1f %s" % (size, unit)
        size /= 1024.0
    return "%.1f GB" % size


def pack_dir(dest: Path, pack: Pack) -> Path:
    return Path(dest) / "insightface" / pack.name


def existing_files(dest: Path, pack: Pack) -> List[Path]:
    directory = pack_dir(dest, pack)
    return [directory / name for name, _size in pack.members if (directory / name).is_file()]


def existing_archives(dest: Path, pack: Pack) -> List[Path]:
    archive = Path(dest) / "insightface" / (pack.name + ".zip")
    return [archive] if archive.is_file() else []


class _HttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).scheme.lower() != "https":
            raise OSError("refusing a redirect to a non-HTTPS URL")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path, max_bytes: int) -> None:
    if not str(url).lower().startswith("https://"):
        raise OSError("refusing a non-HTTPS download URL")
    try:
        _download_urllib(url, target, max_bytes)
    except Exception:
        if not _download_curl(url, target, max_bytes):
            raise


def _download_urllib(url: str, target: Path, max_bytes: int) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    opener = urllib.request.build_opener(_HttpsRedirectHandler())
    with opener.open(request, timeout=120) as response:
        final_url = response.geturl() if hasattr(response, "geturl") else url
        if urllib.parse.urlparse(final_url).scheme.lower() != "https":
            raise OSError("refusing a non-HTTPS response URL")
        expected = response.headers.get("Content-Length")
        total = int(expected) if expected and expected.isdigit() else 0
        if total > max_bytes:
            raise OSError("the archive is larger than the allowed maximum")
        written = 0
        with target.open("wb") as handle:
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise OSError("the archive is larger than the allowed maximum")
                handle.write(chunk)
        if written == 0:
            raise OSError("the server returned an empty file")


def _download_curl(url: str, target: Path, max_bytes: int) -> bool:
    curl = shutil.which("curl")
    if not curl:
        return False
    result = subprocess.run(
        [
            curl,
            "-L",
            "--fail",
            "--retry",
            "3",
            "--proto",
            "=https",
            "--proto-redir",
            "=https",
            "--tlsv1.2",
            "--max-filesize",
            str(max_bytes),
            "-o",
            str(target),
            url,
        ],
        stdout=subprocess.DEVNULL,
    )
    return (
        result.returncode == 0
        and target.is_file()
        and 0 < target.stat().st_size <= max_bytes
    )


def verify_archive(archive: Path, pack: Pack) -> None:
    archive = Path(archive)
    if not archive.is_file():
        raise OSError("archive not found: %s" % archive)
    if archive.stat().st_size != pack.archive_bytes:
        raise OSError(
            "%s archive is %s, expected %s"
            % (
                pack.name,
                human_size(archive.stat().st_size),
                human_size(pack.archive_bytes),
            )
        )
    digest = sha256_file(archive)
    if digest.lower() != pack.archive_sha256.lower():
        raise OSError(
            "%s archive failed SHA256 verification (got %s)" % (pack.name, digest)
        )


def extract_pack(
    archive: Path, target: Path, pack: Pack, force: bool = False
) -> Path:
    verify_archive(archive, pack)
    target = Path(target)
    expected: List[Tuple[str, int]] = list(pack.members)
    if not force:
        existing = [target / name for name, _size in expected if (target / name).is_file()]
        if existing:
            raise OSError(
                "%s already exists (pass --force to replace it)" % existing[0]
            )

    with zipfile.ZipFile(str(archive)) as bundle:
        names = set(bundle.namelist())
        missing = [name for name, _size in expected if name not in names]
        if missing:
            raise OSError("archive is missing %s" % ", ".join(missing))
        for name, expected_size in expected:
            info = bundle.getinfo(name)
            if info.file_size != expected_size:
                raise OSError(
                    "%s in archive has size %d, expected %d"
                    % (name, info.file_size, expected_size)
                )

        target.mkdir(parents=True, exist_ok=True)
        temporary: List[Tuple[Path, Path]] = []
        backups: List[Tuple[Path, Path]] = []
        replaced: List[Path] = []
        try:
            for name, expected_size in expected:
                handle, temp_name = tempfile.mkstemp(
                    prefix=name + ".", suffix=".part", dir=str(target)
                )
                temp_path = Path(temp_name)
                temporary.append((temp_path, target / name))
                written = 0
                with os.fdopen(handle, "wb") as output, bundle.open(name) as source:
                    while True:
                        chunk = source.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > expected_size:
                            raise OSError(
                                "%s extracted larger than expected %d bytes"
                                % (name, expected_size)
                            )
                        output.write(chunk)
                if written != expected_size:
                    raise OSError(
                        "%s extracted %d bytes, expected %d"
                        % (name, written, expected_size)
                    )
            # Stage both files before replacing, and keep backups so a failure
            # during the backup/replace phase cannot leave mixed model files.
            try:
                for _temp_path, final_path in temporary:
                    if final_path.exists():
                        backup_handle, backup_name = tempfile.mkstemp(
                            prefix=final_path.name + ".",
                            suffix=".bak",
                            dir=str(target),
                        )
                        os.close(backup_handle)
                        backup_path = Path(backup_name)
                        os.replace(str(final_path), str(backup_path))
                        backups.append((backup_path, final_path))
                for temp_path, final_path in temporary:
                    os.replace(str(temp_path), str(final_path))
                    replaced.append(final_path)
            except Exception:
                for final_path in replaced:
                    try:
                        final_path.unlink()
                    except OSError:
                        pass
                for backup_path, final_path in reversed(backups):
                    if backup_path.exists():
                        try:
                            os.replace(str(backup_path), str(final_path))
                        except OSError:
                            pass
                backups = []
                raise
            for backup_path, _final in backups:
                try:
                    if backup_path.exists():
                        backup_path.unlink()
                except OSError:
                    pass
            backups = []
            temporary = []
        finally:
            for temp_path, _final in temporary:
                try:
                    if temp_path.exists():
                        temp_path.unlink()
                except OSError:
                    pass
            for backup_path, _final in backups:
                try:
                    if backup_path.exists():
                        backup_path.unlink()
                except OSError:
                    pass
            license_fd, license_temp_name = tempfile.mkstemp(
                prefix=MODEL_LICENSE_FILE + ".",
                suffix=".part",
                dir=str(target),
            )
            license_temp = Path(license_temp_name)
            try:
                with os.fdopen(
                    license_fd, "w", encoding="utf-8", newline="\n"
                ) as handle:
                    handle.write(license_text(pack))
                os.replace(
                    str(license_temp), str(target / MODEL_LICENSE_FILE)
                )
            finally:
                if license_temp.exists():
                    try:
                        license_temp.unlink()
                    except OSError:
                        pass
    return target


def fetch_pack(
    pack: Pack,
    dest: Path,
    force: bool = False,
    keep_archive: bool = False,
    download_fn: Optional[Callable[[str, Path], None]] = None,
    quiet: bool = False,
) -> Path:
    dest = Path(dest).expanduser()
    target = pack_dir(dest, pack)
    existing = existing_files(dest, pack)
    if existing and not force:
        raise OSError(
            "refusing to overwrite %d existing file(s): %s"
            % (len(existing), ", ".join(str(path) for path in existing))
        )

    archive_dir = dest / "insightface"
    archive_dir.mkdir(parents=True, exist_ok=True)
    archive = archive_dir / (pack.name + ".zip")
    if keep_archive and archive.exists() and not force:
        raise OSError(
            "refusing to overwrite existing archive: %s" % archive
        )
    handle, temp_name = tempfile.mkstemp(
        prefix=pack.name + ".", suffix=".zip.part", dir=str(archive_dir)
    )
    os.close(handle)
    temporary_archive = Path(temp_name)
    try:
        if not quiet:
            print("%s (%s download)" % (pack.name, human_size(pack.archive_bytes)))
            print("  from %s" % pack.url)
        if download_fn is not None:
            download_fn(pack.url, temporary_archive)
        else:
            download(pack.url, temporary_archive, pack.archive_bytes)
        verify_archive(temporary_archive, pack)
        extract_pack(temporary_archive, target, pack, force=force)
        if keep_archive:
            os.replace(str(temporary_archive), str(archive))
        if not quiet:
            print("  wrote %s" % target)
        return target
    finally:
        if temporary_archive.exists():
            try:
                temporary_archive.unlink()
            except OSError:
                pass


def verify_pack(dest: Path, pack: Pack) -> Dict[str, object]:
    """Verify an installed pack's declared members and license notice."""
    target = pack_dir(Path(dest), pack)
    for name, expected_size in pack.members:
        candidate = target / name
        if not candidate.is_file():
            return {
                "ok": False,
                "reason": "missing %s" % name,
                "path": str(candidate),
            }
        if candidate.stat().st_size != expected_size:
            return {
                "ok": False,
                "reason": "size mismatch for %s" % name,
                "path": str(candidate),
            }
    notice = target / MODEL_LICENSE_FILE
    if not notice.is_file():
        return {
            "ok": False,
            "reason": "%s is missing" % MODEL_LICENSE_FILE,
            "path": str(target),
        }
    text = notice.read_text(encoding="utf-8", errors="replace").lower()
    if "non-commercial" not in text:
        return {
            "ok": False,
            "reason": "license notice is incomplete",
            "path": str(notice),
        }
    return {"ok": True, "reason": "verified", "path": str(target)}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest",
        default="models",
        help="directory that receives insightface/<pack> (default: models)",
    )
    parser.add_argument(
        "--pack",
        default="buffalo_s",
        choices=sorted(PACKS) + ["all"],
        help="model pack to fetch (default: buffalo_s)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="replace model files that already exist",
    )
    parser.add_argument(
        "--keep-archive",
        action="store_true",
        help="keep the downloaded .zip in the models directory",
    )
    parser.add_argument(
        "--accept-license",
        action="store_true",
        help="accept the InsightFace non-commercial research model terms",
    )
    parser.add_argument(
        "--show-license",
        action="store_true",
        help="print the model license notice and exit without downloading",
    )
    args = parser.parse_args(argv)

    dest = Path(args.dest).expanduser()
    packs = (
        [PACKS[name] for name in ("buffalo_s", "buffalo_sc", "buffalo_l")]
        if args.pack == "all"
        else [PACKS[args.pack]]
    )
    if args.show_license:
        for pack in packs:
            print(license_text(pack))
        return 0
    if not args.accept_license:
        print(MODEL_LICENSE_NOTICE, file=sys.stderr)
        print(
            "Pass --accept-license to confirm you have read and accept "
            "these terms, or --show-license to print the full notice.",
            file=sys.stderr,
        )
        return 2
    if not args.force:
        blocked = []
        for pack in packs:
            blocked.extend(existing_files(dest, pack))
            if args.keep_archive:
                blocked.extend(existing_archives(dest, pack))
        if blocked:
            print("Refusing to overwrite %d existing file(s):" % len(blocked))
            for path in blocked:
                print("  %s" % path)
            print("Pass --force to replace them.")
            return 2

    for pack in packs:
        try:
            fetch_pack(pack, dest, force=args.force, keep_archive=args.keep_archive)
        except (urllib.error.URLError, OSError, EOFError, zipfile.BadZipFile) as err:
            print(
                "Cannot install %s: %s" % (pack.name, err),
                file=sys.stderr,
            )
            return 1

    print()
    print("InsightFace models are ready in %s" % dest.resolve())
    print('Set face.detector = "insightface" and face.models_dir to this directory.')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
