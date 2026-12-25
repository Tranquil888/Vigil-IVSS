# Third-party licenses and notices

**NOT LEGAL ADVICE.** This inventory is a release-engineering aid.
Consult qualified counsel before distributing binaries, models or
compliance templates, and verify current terms and patent rules in
your jurisdiction.

Vigil itself is released under the MIT License:

```
MIT License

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
```

## Components

| Component | License | Distribution | Source |
|---|---|---|---|
| vigil | MIT | bundled | local repository |
| opencv-python-headless | Apache-2.0 (OpenCV) plus LGPL-2.1 FFmpeg in wheels | bundled wheel | https://github.com/opencv/opencv-python |
| numpy | BSD-3-Clause | bundled wheel | https://numpy.org/ |
| pydantic | MIT | bundled wheel | https://github.com/pydantic/pydantic |
| SQLAlchemy | MIT | bundled wheel | https://www.sqlalchemy.org/ |
| tomlkit | MIT | bundled wheel | https://github.com/toPython/tomlkit |
| psutil | BSD-3-Clause | bundled wheel | https://github.com/giampaolo/psutil |
| cryptography | Apache-2.0 OR BSD-3-Clause | bundled wheel | https://github.com/pyca/cryptography |
| PySide6-Essentials | LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only | optional gui extra | https://www.qt.io/qt-for-python |
| PyAV | BSD-3-Clause (PyAV) plus LGPL-2.1 FFmpeg in wheels | optional record extra | https://github.com/PyAV-Org/PyAV |
| dlib | Boost Software License 1.0 | optional dlib extra / user-installed | https://github.com/davisking/dlib |
| InsightFace | MIT code; pretrained model packs are non-commercial research only | optional insightface extra; no weights bundled | https://github.com/deepinsight/insightface |
| onnxruntime | MIT | optional insightface/onnx extra | https://github.com/microsoft/onnxruntime |
| paho-mqtt | EPL-2.0 OR Apache-2.0 | optional mqtt extra | https://github.com/eclipse-paho/paho.mqtt.python |
| onnx | Apache-2.0 | development extra only (synthetic provider smoke graphs; never bundled at runtime) | https://github.com/onnx/onnx |
| pywin32 | PSF-2.0 | optional winservice extra on Windows | https://github.com/mhammond/pywin32 |
| go2rtc | MIT | optional user-run fetch; binary not bundled by default | https://github.com/AlexxIT/go2rtc |
| playwright | Apache-2.0 | optional browsertest extra; never bundled at runtime | https://github.com/microsoft/playwright-python |
| alembic | MIT | development extra | https://alembic.sqlalchemy.org/ |
| pytest | MIT | development extra only | https://pytest.org/ |
| PyInstaller | GPL-2.0-or-later WITH bootloader-exception | development extra only | https://pyinstaller.org/ |
| Inno Setup | Inno Setup License (freeware redistribution permitted) | build-time tool only | https://jrsoftware.org/isinfo.php |

## Distribution obligations

- **Qt / PySide6 (LGPL-3.0):** dynamically linked wheels; keep Qt
  libraries replaceable in bundles, include the LGPLv3 text and
  source link, and do not statically merge Qt. The About/Licenses
  page and `vigil licenses` expose this notice.
- **FFmpeg / PyAV / OpenCV wheels:** ship LGPL-2.1 notices and the
  corresponding FFmpeg source offer. Never bundle a GPL-enabled
  FFmpeg or libx264 build. Stream copy is preferred; re-encoding is
  a documented fallback.
- **NVIDIA CUDA/cuDNN:** not redistributed by default; detect a
  system runtime and let the user install a provider pack only
  after reviewing its terms.
- **Model weights:** never bundled in the repository or release.
  Users fetch and accept licenses explicitly; hashes are pinned.

## Model notices

### mmod_human_face_detector.dat

- License: CC0-1.0
- Source: https://dlib.net/files/mmod_human_face_detector.dat.bz2
- Redistributed: no
- Notice: User-fetched dlib CNN face detector; not in the repository.

### shape_predictor_5_face_landmarks.dat

- License: CC0-1.0
- Source: https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2
- Redistributed: no
- Notice: Preferred 5-point landmark model. Replaces the 68-point ibug 300-W model whose dataset terms exclude commercial use. Hash pinned by scripts/fetch_models.py; not redistributed.

### shape_predictor_68_face_landmarks.dat

- License: Non-commercial only (ibug 300-W terms)
- Source: legacy user file
- Redistributed: no
- Notice: Legacy fallback accepted if already present, but no longer downloaded. Users needing commercial terms must switch to the 5-point model.

### dlib_face_recognition_resnet_model_v1.dat

- License: CC0-1.0
- Source: https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2
- Redistributed: no
- Notice: User-fetched dlib 128-d face embedding model; not redistributed.

### insightface/<pack>/*.onnx

- License: Non-commercial research use only
- Source: https://github.com/deepinsight/insightface/releases/download/v0.7/
- Redistributed: no
- Notice: Optional buffalo_s/buffalo_sc/buffalo_l packs are non-commercial research use only. Not redistributed; scripts/fetch_insightface.py requires explicit license acceptance and writes MODEL.LICENSE.txt into the pack.

### nanodet_plus_m_1_5x_416.onnx

- License: Apache-2.0 (OpenCV Zoo model directory; NanoDet)
- Source: https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/object_detection_nanodet/object_detection_nanodet_2022nov.onnx
- Redistributed: no
- Notice: Audited permissive object detector (OpenCV Zoo object_detection_nanodet directory Apache-2.0; NanoDet weights/scripts Apache-2.0, RangiLyu/nanodet). Trained/evaluated on COCO 2017; review COCO dataset/image terms for your jurisdiction before commercial use. Pinned SHA256/size; user-fetched only, never bundled.

### object detector weights (other optional)

- License: Must be audited per model and dataset before download
- Source: user-supplied / audited model manager entry
- Redistributed: no
- Notice: No other object detector weights are bundled. AGPL/GPL detectors are not acceptable as default downloads without a license audit.

## Common license texts

### BSD 3-Clause

```
BSD 3-Clause License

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
```

### LGPL-3.0 / Apache-2.0 / Boost / CC0

Full texts are shipped in the release license bundle and are
available from https://www.gnu.org/licenses/lgpl-3.0.txt,
https://www.apache.org/licenses/LICENSE-2.0,
https://www.boost.org/LICENSE_1_0.txt and
https://creativecommons.org/publicdomain/zero/1.0/.
