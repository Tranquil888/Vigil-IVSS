"""License inventory, model notices and CycloneDX SBOM generation.

This module is the single source for the About/Licenses page, the
``vigil licenses`` CLI and release SBOM checks. It never downloads weights and
never claims legal clearance.
"""

from __future__ import annotations

import datetime
import importlib.metadata
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from . import __version__

MIT_TEXT = """MIT License

Copyright (c) Vigil contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

BSD3_TEXT = """BSD 3-Clause License

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice,
   this list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software
   without specific prior written permission.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES ARE DISCLAIMED.
"""


def _component(
    name: str,
    license: str,
    source: str,
    purpose: str,
    *,
    requirement: str = "",
    distribution: str = "",
    optional: bool = False,
    notice: str = "",
) -> Dict[str, Any]:
    return {
        "name": name,
        "license": license,
        "source": source,
        "purpose": purpose,
        "requirement": requirement,
        "distribution": distribution,
        "optional": bool(optional),
        "notice": notice or "",
    }


_COMPONENTS: List[Dict[str, Any]] = [
    _component(
        "vigil",
        "MIT",
        "local repository",
        "Local camera surveillance and face recognition application",
        requirement="MIT",
        distribution="bundled",
    ),
    _component(
        "opencv-python-headless",
        "Apache-2.0 (OpenCV) plus LGPL-2.1 FFmpeg in wheels",
        "https://github.com/opencv/opencv-python",
        "Capture, image processing and OpenCV fallback recording",
        requirement=">=4.9,<6",
        distribution="bundled wheel",
        notice=(
            "OpenCV wheels include an FFmpeg build under LGPL-2.1; keep the "
            "FFmpeg source offer and notices with binary releases."
        ),
    ),
    _component(
        "numpy",
        "BSD-3-Clause",
        "https://numpy.org/",
        "Numerical arrays and gallery scoring",
        requirement=">=1.26,<3",
        distribution="bundled wheel",
    ),
    _component(
        "pydantic",
        "MIT",
        "https://github.com/pydantic/pydantic",
        "Configuration validation",
        requirement=">=2.7",
        distribution="bundled wheel",
    ),
    _component(
        "SQLAlchemy",
        "MIT",
        "https://www.sqlalchemy.org/",
        "SQLite schema and queries",
        requirement=">=2.0",
        distribution="bundled wheel",
    ),
    _component(
        "tomlkit",
        "MIT",
        "https://github.com/toPython/tomlkit",
        "Comment-preserving TOML edits",
        requirement=">=0.12",
        distribution="bundled wheel",
    ),
    _component(
        "psutil",
        "BSD-3-Clause",
        "https://github.com/giampaolo/psutil",
        "Process and disk telemetry",
        requirement=">=5.9",
        distribution="bundled wheel",
    ),
    _component(
        "cryptography",
        "Apache-2.0 OR BSD-3-Clause",
        "https://github.com/pyca/cryptography",
        "Fernet camera secret vault on POSIX",
        requirement=">=50,<52",
        distribution="bundled wheel",
    ),
    _component(
        "PySide6-Essentials",
        "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only",
        "https://www.qt.io/qt-for-python",
        "Optional desktop GUI (Qt)",
        requirement=">=6.7,<6.13",
        distribution="optional gui extra",
        optional=True,
        notice=(
            "Qt/PySide6 is dynamically linked in wheels. Keep Qt DLLs "
            "replaceable in bundles, include LGPLv3 text and source links, "
            "and do not statically merge Qt."
        ),
    ),
    _component(
        "PyAV",
        "BSD-3-Clause (PyAV) plus LGPL-2.1 FFmpeg in wheels",
        "https://github.com/PyAV-Org/PyAV",
        "Optional stream-copy recording/remux on Python 3.12+",
        requirement=">=12; python_version>='3.12'",
        distribution="optional record extra",
        optional=True,
        notice=(
            "Audit PyAV wheel FFmpeg configure flags before shipping; never "
            "bundle a GPL-enabled FFmpeg or libx264 build."
        ),
    ),
    _component(
        "dlib",
        "Boost Software License 1.0",
        "https://github.com/davisking/dlib",
        "Optional dlib HOG/CNN face detection and ResNet embeddings",
        requirement=">=19.24",
        distribution="optional dlib extra / user-installed",
        optional=True,
    ),
    _component(
        "InsightFace",
        "MIT code; pretrained model packs are non-commercial research only",
        "https://github.com/deepinsight/insightface",
        "Optional SCRFD + ArcFace recognition backend (model packs user-fetched)",
        requirement=">=0.7.3,<3",
        distribution="optional insightface extra; no weights bundled",
        optional=True,
        notice=(
            "InsightFace pretrained weights (buffalo_s/buffalo_sc/buffalo_l) "
            "are for non-commercial research use only. Vigil does not "
            "redistribute them; users fetch and accept the notice explicitly."
        ),
    ),
    _component(
        "onnxruntime",
        "MIT",
        "https://github.com/microsoft/onnxruntime",
        "Optional ONNX inference provider (CPU/CUDA/OpenVINO/DirectML/CoreML)",
        requirement=">=1.16",
        distribution="optional insightface/onnx extra",
        optional=True,
    ),
    _component(
        "onnx",
        "Apache-2.0",
        "https://github.com/onnx/onnx",
        "Synthetic ONNX graph generation for provider smoke tests (development extra)",
        requirement=">=1.16",
        distribution="development extra only",
        optional=True,
    ),
    _component(
        "paho-mqtt",
        "EPL-2.0 OR Apache-2.0",
        "https://github.com/eclipse-paho/paho.mqtt.python",
        "Optional MQTT/Home Assistant notification channel",
        requirement=">=2.0",
        distribution="optional mqtt extra",
        optional=True,
    ),
    _component(
        "pywin32",
        "PSF-2.0",
        "https://github.com/mhammond/pywin32",
        "Optional Windows service, event and registry integration",
        requirement=">=306; sys_platform == 'win32'",
        distribution="optional winservice extra on Windows",
        optional=True,
    ),
    _component(
        "go2rtc",
        "MIT",
        "https://github.com/AlexxIT/go2rtc",
        "Optional loopback WebRTC/MSE restream sidecar (user-fetched binary)",
        requirement="v1.11.0 pinned in scripts/fetch_go2rtc.py",
        distribution="optional user-run fetch; binary not bundled by default",
        optional=True,
    ),
    _component(
        "playwright",
        "Apache-2.0",
        "https://github.com/microsoft/playwright-python",
        "Browser E2E and visual feedback screenshots (development extra only)",
        requirement=">=1.40",
        distribution="optional browsertest extra; never bundled at runtime",
        optional=True,
    ),
    _component(
        "alembic",
        "MIT",
        "https://alembic.sqlalchemy.org/",
        "Database migration tooling (development extra)",
        requirement=">=1.13",
        distribution="development extra",
        optional=True,
    ),
    _component(
        "pytest",
        "MIT",
        "https://pytest.org/",
        "Test runner (development extra)",
        requirement=">=8",
        distribution="development extra only",
        optional=True,
    ),
    _component(
        "PyInstaller",
        "GPL-2.0-or-later WITH bootloader-exception",
        "https://pyinstaller.org/",
        "Optional Windows bundle tooling (development extra)",
        requirement=">=6.10",
        distribution="development extra only",
        optional=True,
    ),
    _component(
        "Inno Setup",
        "Inno Setup License (freeware redistribution permitted)",
        "https://jrsoftware.org/isinfo.php",
        "Optional Windows installer builder (not redistributed)",
        distribution="build-time tool only",
        optional=True,
    ),
]


_MODELS: List[Dict[str, Any]] = [
    {
        "file": "mmod_human_face_detector.dat",
        "source": "https://dlib.net/files/mmod_human_face_detector.dat.bz2",
        "license": "CC0-1.0",
        "notice": "User-fetched dlib CNN face detector; not in the repository.",
        "redistributed": False,
    },
    {
        "file": "shape_predictor_5_face_landmarks.dat",
        "source": "https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2",
        "license": "CC0-1.0",
        "notice": (
            "Preferred 5-point landmark model. Replaces the 68-point ibug "
            "300-W model whose dataset terms exclude commercial use. Hash "
            "pinned by scripts/fetch_models.py; not redistributed."
        ),
        "redistributed": False,
    },
    {
        "file": "shape_predictor_68_face_landmarks.dat",
        "source": "legacy user file",
        "license": "Non-commercial only (ibug 300-W terms)",
        "notice": (
            "Legacy fallback accepted if already present, but no longer "
            "downloaded. Users needing commercial terms must switch to the "
            "5-point model."
        ),
        "redistributed": False,
    },
    {
        "file": "dlib_face_recognition_resnet_model_v1.dat",
        "source": "https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2",
        "license": "CC0-1.0",
        "notice": "User-fetched dlib 128-d face embedding model; not redistributed.",
        "redistributed": False,
    },
    {
        "file": "insightface/<pack>/*.onnx",
        "source": "https://github.com/deepinsight/insightface/releases/download/v0.7/",
        "license": "Non-commercial research use only",
        "notice": (
            "Optional buffalo_s/buffalo_sc/buffalo_l packs are non-commercial "
            "research use only. Not redistributed; scripts/fetch_insightface.py "
            "requires explicit license acceptance and writes "
            "MODEL.LICENSE.txt into the pack."
        ),
        "redistributed": False,
    },
    {
        "file": "nanodet_plus_m_1_5x_416.onnx",
        "source": "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/object_detection_nanodet/object_detection_nanodet_2022nov.onnx",
        "license": "Apache-2.0 (OpenCV Zoo model directory; NanoDet)",
        "notice": (
            "Audited permissive object detector (OpenCV Zoo object_detection_"
            "nanodet directory Apache-2.0; NanoDet weights/scripts Apache-2.0, "
            "RangiLyu/nanodet). Trained/evaluated on COCO 2017; review COCO "
            "dataset/image terms for your jurisdiction before commercial use. "
            "Pinned SHA256/size; user-fetched only, never bundled."
        ),
        "redistributed": False,
    },
    {
        "file": "object detector weights (other optional)",
        "source": "user-supplied / audited model manager entry",
        "license": "Must be audited per model and dataset before download",
        "notice": (
            "No other object detector weights are bundled. AGPL/GPL detectors "
            "are not acceptable as default downloads without a license audit."
        ),
        "redistributed": False,
    },
]


def component_names() -> List[str]:
    return [item["name"] for item in _COMPONENTS]


def model_notices() -> List[Dict[str, Any]]:
    return [dict(item) for item in _MODELS]


def license_report() -> Dict[str, Any]:
    return {
        "vigil": {
            "name": "Vigil",
            "version": __version__,
            "license": "MIT",
            "source": "local repository",
        },
        "components": [dict(item) for item in _COMPONENTS],
        "models": model_notices(),
        "notice": "Not legal advice; consult counsel before distribution.",
    }


def _installed_version(name: str) -> str:
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return ""


def sbom() -> Dict[str, Any]:
    """Return a CycloneDX 1.5 JSON-compatible SBOM."""
    components = []
    for item in _COMPONENTS:
        if item["name"] == "vigil":
            components.append(
                {
                    "type": "application",
                    "bom-ref": "pkg:vigil",
                    "name": "vigil",
                    "version": __version__,
                    "licenses": [{"license": {"id": "MIT"}}],
                    "externalReferences": [
                        {"type": "website", "url": "local repository"}
                    ],
                }
            )
            continue
        installed = _installed_version(item["name"])
        version = installed or (item.get("requirement") or "unresolved")
        license_value = item["license"]
        if " OR " in license_value:
            license_entry: Dict[str, Any] = {"expression": license_value}
        else:
            license_entry = {"name": license_value}
        component: Dict[str, Any] = {
            "type": "library",
            "bom-ref": "pkg:%s" % item["name"].lower().replace(" ", "-"),
            "name": item["name"],
            "version": version,
            "licenses": [license_entry],
            "externalReferences": [
                {"type": "website", "url": item["source"]}
            ],
            "properties": [
                {"name": "vigil:optional", "value": str(item["optional"]).lower()},
                {"name": "vigil:distribution", "value": item["distribution"]},
            ],
        }
        if item.get("notice"):
            component["properties"].append(
                {"name": "vigil:notice", "value": item["notice"]}
            )
        components.append(component)
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "timestamp": datetime.datetime.now(datetime.timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z"),
            "tools": [{"vendor": "Vigil", "name": "vigil", "version": __version__}],
            "component": {
                "type": "application",
                "bom-ref": "pkg:vigil",
                "name": "vigil",
                "version": __version__,
                "licenses": [{"license": {"id": "MIT"}}],
            },
        },
        "components": components,
    }


def write_sbom(path: Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(sbom(), indent=2) + "\n", encoding="utf-8")
    return target


def third_party_licenses_text() -> str:
    lines = [
        "# Third-party licenses and notices",
        "",
        "**NOT LEGAL ADVICE.** This inventory is a release-engineering aid.",
        "Consult qualified counsel before distributing binaries, models or",
        "compliance templates, and verify current terms and patent rules in",
        "your jurisdiction.",
        "",
        "Vigil itself is released under the MIT License:",
        "",
        "```",
        MIT_TEXT.strip(),
        "```",
        "",
        "## Components",
        "",
        "| Component | License | Distribution | Source |",
        "|---|---|---|---|",
    ]
    for item in _COMPONENTS:
        lines.append(
            "| %s | %s | %s | %s |"
            % (
                item["name"],
                item["license"],
                item["distribution"],
                item["source"],
            )
        )
    lines.extend(
        [
            "",
            "## Distribution obligations",
            "",
            "- **Qt / PySide6 (LGPL-3.0):** dynamically linked wheels; keep Qt",
            "  libraries replaceable in bundles, include the LGPLv3 text and",
            "  source link, and do not statically merge Qt. The About/Licenses",
            "  page and `vigil licenses` expose this notice.",
            "- **FFmpeg / PyAV / OpenCV wheels:** ship LGPL-2.1 notices and the",
            "  corresponding FFmpeg source offer. Never bundle a GPL-enabled",
            "  FFmpeg or libx264 build. Stream copy is preferred; re-encoding is",
            "  a documented fallback.",
            "- **NVIDIA CUDA/cuDNN:** not redistributed by default; detect a",
            "  system runtime and let the user install a provider pack only",
            "  after reviewing its terms.",
            "- **Model weights:** never bundled in the repository or release.",
            "  Users fetch and accept licenses explicitly; hashes are pinned.",
            "",
            "## Model notices",
            "",
        ]
    )
    for item in _MODELS:
        lines.extend(
            [
                "### %s" % item["file"],
                "",
                "- License: %s" % item["license"],
                "- Source: %s" % item["source"],
                "- Redistributed: %s" % ("yes" if item["redistributed"] else "no"),
                "- Notice: %s" % item["notice"],
                "",
            ]
        )
    lines.extend(
        [
            "## Common license texts",
            "",
            "### BSD 3-Clause",
            "",
            "```",
            BSD3_TEXT.strip(),
            "```",
            "",
            "### LGPL-3.0 / Apache-2.0 / Boost / CC0",
            "",
            "Full texts are shipped in the release license bundle and are",
            "available from https://www.gnu.org/licenses/lgpl-3.0.txt,",
            "https://www.apache.org/licenses/LICENSE-2.0,",
            "https://www.boost.org/LICENSE_1_0.txt and",
            "https://creativecommons.org/publicdomain/zero/1.0/.",
            "",
        ]
    )
    return "\n".join(lines)


def write_license_bundle(path: Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(third_party_licenses_text(), encoding="utf-8")
    return target
