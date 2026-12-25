#!/usr/bin/env python3
"""Download verified InsightFace ONNX model packs for Vigil.

This script is a thin compatibility wrapper around
``vigil.model_fetch`` so the fetching and verification logic is shared
between the CLI, model manager and web UI.

    python scripts/fetch_insightface.py --dest models --pack buffalo_s --accept-license
    python scripts/fetch_insightface.py --show-license

Pinned release archive base:
https://github.com/deepinsight/insightface/releases/download/v0.7
(for example buffalo_s.zip; hashes and member sizes live in vigil.model_fetch).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from vigil.model_fetch import (  # noqa: E402,F401
    BASE_URL,
    CHUNK_SIZE,
    MODEL_LICENSE_FILE,
    MODEL_LICENSE_HOMEPAGE,
    MODEL_LICENSE_NOTICE,
    PACKS,
    USER_AGENT,
    Pack,
    _HttpsRedirectHandler,
    download,
    existing_archives,
    existing_files,
    extract_pack,
    fetch_pack,
    human_size,
    license_text,
    main,
    pack_dir,
    sha256_file,
    verify_archive,
)


if __name__ == "__main__":
    raise SystemExit(main())
