#!/usr/bin/env python3
"""Fetch a pinned go2rtc release binary for the optional loopback sidecar.

go2rtc is MIT-licensed by AlexxIT. This script is explicit and user-run; Vigil
never downloads it at runtime. Set restream.binary or put go2rtc on PATH.

    python scripts/fetch_go2rtc.py --dest bin --platform windows --accept-license
    python scripts/fetch_go2rtc.py --dest bin --platform linux --accept-license
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Dict, Optional

VERSION = "v1.11.0"
BASE_URL = "https://github.com/AlexxIT/go2rtc/releases/download/%s" % VERSION
LICENSE_NOTICE = (
    "go2rtc is MIT-licensed software by AlexxIT. Source and license: "
    "https://github.com/AlexxIT/go2rtc (release %s). This binary is fetched "
    "by the user and is not bundled by default." % VERSION
)
ASSETS: Dict[str, Dict[str, object]] = {
    "windows": {
        "url": BASE_URL + "/go2rtc_win64.zip",
        "archive": "go2rtc_win64.zip",
        "size": 8_295_611,
        "sha256": "581e7d4974df534c6412bde40b60feca5ac26f38a0491b5be879e8b680626668",
        "member": "go2rtc_windows_amd64.exe",
        "binary": "go2rtc.exe",
    },
    "linux": {
        "url": BASE_URL + "/go2rtc_linux_amd64",
        "archive": "go2rtc_linux_amd64",
        "size": 6_224_924,
        "sha256": "1929e3f41bbb9dae76e0180a25271f019c66e291aef316e225fd044fbb51686c",
        "binary": "go2rtc",
    },
}


class _HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlparse(newurl).scheme.lower() != "https":
            raise OSError("refusing a non-HTTPS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path, max_bytes: int) -> None:
    if not str(url).lower().startswith("https://"):
        raise OSError("refusing a non-HTTPS download")
    request = urllib.request.Request(url, headers={"User-Agent": "Vigil-go2rtc-fetch"})
    opener = urllib.request.build_opener(_HttpsOnly())
    with opener.open(request, timeout=120) as response:
        if urllib.parse.urlparse(response.geturl()).scheme.lower() != "https":
            raise OSError("refusing a non-HTTPS response")
        expected = response.headers.get("Content-Length")
        if expected and expected.isdigit() and int(expected) > max_bytes:
            raise OSError("download is larger than the pinned size")
        written = 0
        with target.open("wb") as handle:
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise OSError("download exceeded the pinned size")
                handle.write(chunk)


def fetch(
    dest: Path,
    *,
    platform_name: str,
    accept_license: bool = False,
    force: bool = False,
    downloader=None,
) -> Path:
    if not accept_license:
        raise OSError(
            "license acceptance is required: %s\nPass --accept-license to continue."
            % LICENSE_NOTICE
        )
    asset = ASSETS.get(str(platform_name).lower())
    if asset is None:
        raise OSError("unsupported platform for pinned go2rtc binary: %s" % platform_name)
    root = Path(dest).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    final = root / str(asset["binary"])
    if final.exists() and not force:
        raise OSError("refusing to overwrite %s (pass --force)" % final)
    handle, temp_name = tempfile.mkstemp(prefix="go2rtc.", suffix=".part", dir=str(root))
    os.close(handle)
    temp = Path(temp_name)
    try:
        if downloader is not None:
            try:
                downloader(str(asset["url"]), temp, int(asset["size"]))
            except TypeError:
                downloader(str(asset["url"]), temp)
        else:
            download(str(asset["url"]), temp, int(asset["size"]))
        if not temp.is_file() or temp.stat().st_size != int(asset["size"]):
            raise OSError("downloaded archive size does not match the pinned size")
        actual = sha256_file(temp)
        if actual.lower() != str(asset["sha256"]).lower():
            raise OSError("go2rtc archive SHA256 mismatch")
        if str(asset["binary"]).endswith(".exe"):
            with zipfile.ZipFile(str(temp)) as bundle:
                names = {
                    Path(name).name: name
                    for name in bundle.namelist()
                    if not name.endswith("/")
                }
                wanted_member = str(asset.get("member") or asset["binary"])
                member = names.get(wanted_member) or names.get(str(asset["binary"]))
                if member is None:
                    raise OSError(
                        "go2rtc archive is missing %s" % wanted_member
                    )
                info = bundle.getinfo(member)
                if info.file_size > 128 * 1024 * 1024:
                    raise OSError("go2rtc binary is unexpectedly large")
                staged = root / (str(asset["binary"]) + ".extract")
                with bundle.open(member) as source, staged.open("wb") as output:
                    shutil.copyfileobj(source, output)
                os.replace(str(staged), str(final))
        else:
            os.replace(str(temp), str(final))
        if not str(asset["binary"]).endswith(".exe"):
            try:
                final.chmod(final.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            except OSError:
                pass
        (root / "GO2RTC.LICENSE.txt").write_text(LICENSE_NOTICE + "\n", encoding="utf-8")
        return final
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", default="bin")
    parser.add_argument("--platform", choices=sorted(ASSETS), default="windows" if os.name == "nt" else "linux")
    parser.add_argument("--accept-license", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)
    try:
        target = fetch(
            Path(args.dest),
            platform_name=args.platform,
            accept_license=args.accept_license,
            force=args.force,
        )
    except (OSError, urllib.error.URLError, zipfile.BadZipFile) as err:
        print("Vigil: %s" % err, file=sys.stderr)
        return 2
    print("Installed go2rtc at %s" % target)
    print("Set [restream] enabled = true and binary = \"%s\" (loopback-only)." % target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
