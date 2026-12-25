# Models

Vigil supports two face backends. The default uses three dlib model files; an
optional second backend uses InsightFace ONNX model packs (see
[InsightFace](insightface.md) for model choices, calibration, and measured
results). All model files are data files, not Python packages, and they are
never downloaded at run time.

## dlib models

| File | Role | License / size checked |
|---|---|---|
| `mmod_human_face_detector.dat` | CNN face detector | CC0/public domain; exact SHA256 pinned |
| `shape_predictor_5_face_landmarks.dat` | Preferred 5-point landmarks for alignment | CC0/public domain; exact SHA256 pinned, 9,150,489 bytes |
| `shape_predictor_68_face_landmarks.dat` | Legacy 68-point fallback accepted if already present | non-commercial ibug 300-W terms; no longer downloaded |
| `dlib_face_recognition_resnet_model_v1.dat` | ResNet, produces the 128-d embedding | CC0/public domain; exact SHA256 pinned |

Vigil 3.2 prefers the 5-point landmark model (smaller and aligned with dlib's
face-recognition example) and keeps backwards compatibility with an existing
68-point file. Hash pinning catches a truncated download or an HTML error page
saved under a `.dat` name.

## Fetch them

```powershell
python scripts\fetch_models.py --dest "$env:LOCALAPPDATA\Vigil\models"
```

The script downloads each `.bz2` from dlib.net, decompresses it to a
temporary file, checks the size, and moves it into place. It deletes the
archive unless you pass `--keep-archive`. It refuses to overwrite existing
files unless you pass `--force`. If the Python TLS stack cannot reach dlib.net,
the script retries with `curl` when it is on `PATH`.

```powershell
python scripts\fetch_models.py --dest D:\models --force
```

A `models` folder in the repository root is ignored by git. It is a convenient
local target when you run the app from a checkout:

```powershell
python scripts\fetch_models.py --dest models
```

The canonical URLs are kept in `scripts/fetch_models.py`:

- `https://dlib.net/files/mmod_human_face_detector.dat.bz2`
- `https://dlib.net/files/shape_predictor_5_face_landmarks.dat.bz2`
- `https://dlib.net/files/dlib_face_recognition_resnet_model_v1.dat.bz2`

## Optional object detector (NanoDet, Apache-2.0)

No object weights are bundled. The audited permissive option is OpenCV Zoo's
NanoDet-Plus 1.5x 416 ONNX model:

```powershell
vigil models fetch nanodet_plus_m_1_5x_416 --accept-license
```

Registry entry (`vigil models list/verify`):
- filename `nanodet_plus_m_1_5x_416.onnx`
- SHA256 `4b82da9944b88577175ee23a459dce2e26e6e4be573def65b1055dc2d9720186`
- size 3,800,954 bytes; input 416x416; 80 COCO classes
- license: OpenCV Zoo `object_detection_nanodet` directly is Apache-2.0;
  NanoDet weights/scripts are Apache-2.0 (RangiLyu/nanodet). COCO dataset terms
  apply to evaluation; review them for commercial use. The model notice is
  written next to the downloaded file as `nanodet_plus_m_1_5x_416.onnx.LICENSE.txt`.

Enable with `detection.enabled = true`, `detection.model =
"nanodet_plus_m_1_5x_416"` (the audited default; input size 416 is applied
automatically for NanoDet), `objects = ["person", "car", "truck", "bicycle"]`
and optional `person_gate_faces = true`. The decoder groups the exported
class/box maps by anchor count so both the ONNX Runtime order (three class maps
then three box maps) and interleaved exports work. Missing runtime/model
cleanly disables object detection only; motion and face recognition continue.

## Optional MQTT dependency

`pip install paho-mqtt>=2.0` enables the MQTT/Home Assistant notification
channel. The channel was verified locally against a real localhost MQTT 3.1.1
socket broker (CONNECT/PUBLISH/QoS1 PUBACK, retained HA discovery once, then
event topic publishes). SMTP delivery was likewise verified against a local
SMTP socket server in addition to TLS/auth mocks.

## Liveness (optional, unvalidated hook)

`liveness.enabled` defaults to false and no liveness weights are bundled.
The adapter accepts a user-supplied local ONNX model whose output is a
live/spoof score, reports score/reason, and can reject a spoof-labelled crop
from events. **No passive anti-spoofing/liveness model has been validated or
benchmarked with published FAR/FRR evidence, and the project makes no
anti-spoofing claim; optical spoofing (printed photos, screens, masks) is
possible.** Missing model/runtime reports an explicit unavailable reason, and
Diagnostics/doctor always include the caveat plus `validated: false`.

## InsightFace packs

Install the optional backend with `pip install -e ".[insightface]"` (or
`onnxruntime-gpu` on NVIDIA GPUs) and fetch a pack:

```powershell
python scripts\fetch_insightface.py --dest "$env:LOCALAPPDATA\Vigil\models" --pack buffalo_s --accept-license
```

The fetch script downloads the official InsightFace v0.7 zip over HTTPS,
checks its pinned SHA256 and member sizes, and extracts only the active files
into `<models dir>/insightface/<pack>/`:

| Pack | Detector | Recognizer | Active files |
|---|---|---|---|
| `buffalo_s` (default) | `det_500m.onnx` | `w600k_mbf.onnx` | ~16 MB |
| `buffalo_sc` | `det_500m.onnx` | `w600k_mbf.onnx` | ~16 MB (15 MB archive) |
| `buffalo_l` | `det_10g.onnx` | `w600k_r50.onnx` | ~191 MB |

Landmark, gender/age, and other models in a zip are ignored because Vigil
does not load them. Every install also writes `MODEL.LICENSE.txt` with the
InsightFace non-commercial research terms and archive details. Resolution
checks `<models_dir>/insightface/<pack>`, `<models_dir>/<pack>`,
`<models_dir>/models/<pack>`, then the standard `~/.insightface/models/<pack>`
cache (override the cache root with `VIGIL_INSIGHTFACE_HOME`). A missing pack
degrades to motion-only mode and no network call is made.

The canonical release URL is
`https://github.com/deepinsight/insightface/releases/download/v0.7/<pack>.zip`.

## Where Vigil looks

`face.models_dir` in the config sets the directory. When it is empty, Vigil
uses `<data dir>/models`, which is `%LOCALAPPDATA%\Vigil\models` unless you
set `VIGIL_DATA_DIR` or `storage.data_dir`.

An empty `face.models_dir` with a custom data directory follows the data
directory. A relative path in `face.models_dir` is resolved against the
process working directory, not the data directory, so prefer an absolute
path when the two differ.

## What happens when a file is missing

Vigil probes the backend at startup and on settings refresh. It degrades
instead of crashing:

| Situation | Result |
|---|---|
| `face.detector = "none"` | Face recognition is off. Motion events still work. |
| dlib not installed | Backend unavailable, motion events still work. The status says dlib is missing. |
| No CUDA device | Detection uses HOG. Embeddings still work on the CPU when the other two files are present. The status says why. |
| CUDA present, cuDNN missing | Detection uses HOG. The status says cuDNN was not found. |
| CNN file missing | Detection falls back to the HOG detector. The status says HOG is in use. |
| Landmark file missing | Detection works, embedding is disabled. The status says why. |
| ResNet file missing | Detection works, embedding is disabled. The status says why. |
| All files present | Detection and recognition run. The status reports CPU or GPU. |
| InsightFace package missing | Backend unavailable, motion events still work. The status says InsightFace is not installed. |
| InsightFace pack missing | Backend unavailable, motion events still work. The status names the pack and search directory. |
| InsightFace recognition file missing | Detection runs with the detector; embedding is disabled with the missing file listed. |
| ONNX Runtime CUDA provider fails | Falls back to `CPUExecutionProvider`; Diagnostics reports the provider actually used. |

Recognition requires both the landmark predictor and the ResNet model for
dlib, or both the detector and recognizer files for InsightFace. Without them
the People page still stores names and photos. An imported photo is saved
to the person folder and shown in the list even when no embedding could be
computed. When the models are installed later, open People and press
Rebuild embeddings to fill in the missing vectors without importing the photos
again.

## Embeddings

Each imported photo contributes one normalized vector per active backend.
dlib vectors are 128-d under `model_id = "dlib_resnet_v1"`; InsightFace vectors
are 512-d under `model_id = "insightface_buffalo_s"`,
`insightface_buffalo_sc`, or `insightface_buffalo_l`. The gallery is rebuilt
from enabled people only, in memory, for the active model id, and is swapped
atomically.

If the model version changes, old vectors stay in the database under the old
`model_id`. The People page Rebuild embeddings button embeds every stored photo
that has no vector for the current model. It reports how many were added,
already indexed, and failed, so a partially installed model set is visible
instead of silent. Switching backends never mixes 128-d and 512-d vectors.

## CUDA

A dlib wheel from PyPI is usually a CPU build. A CUDA build reports
`dlib.DLIB_USE_CUDA` and at least one device through
`dlib.cuda.get_num_devices()`. The backend status shows `cuda` when both are
true.

dlib exposes no call that reports whether cuDNN is present, so Vigil probes the
usual library names (`cudnn64_9.dll`, `cudnn_ops64_9.dll`, and the version 8
and Linux equivalents) with `ctypes.CDLL`. The result is best effort: a missing
library forces the detector to HOG, while a library that loads but fails later
shows up as an inference error in the Diagnostics report.

`inference.device` accepts `auto`, `cpu`, `cuda`, `cuda:N`, `openvino`,
`directml`/`dml`, `coreml`, `rocm` and `xnnpack`, and the value is validated
at startup. For dlib the value is a declaration of intent, not a runtime
switch: dlib uses CUDA when it was compiled with CUDA and a device is visible,
otherwise it runs on the CPU. For InsightFace it selects the ONNX Runtime
provider list (`CUDAExecutionProvider`/OpenVINO/DirectML/CoreML/ROCm/XNNPACK
with CPU fallback); `cuda:N` sets the provider device id. The backend verifies
the provider each session actually received, falls back to CPU if the
requested provider cannot initialize, and reports the real provider in
Diagnostics. The Settings page shows both the configured detector and the
runtime status.

CUDA builds also need the matching runtime DLLs at run time. `build_cuda.ps1`
does not bundle NVIDIA DLLs by default (verify redistribution terms first);
pass `-BundleCudaRuntime` to copy verified-NVIDIA-signed `cudnn64_9.dll`,
`cudart64_12.dll`, and `cublasLt64_12.dll` when present, after which a missing
DLL produces a warning. A CUDA 11 installation will not provide the `_12`
names, so check the exact versions your dlib build expects. The application
still starts and falls back to CPU when the DLLs are absent, provided dlib
itself can load.

## License

The dlib files are downloaded from dlib.net, not redistributed with Vigil.
The InsightFace archives are downloaded from the official InsightFace release,
not redistributed with Vigil, and their pretrained weights are published for
non-commercial research use. Check the terms that apply to each model file
before commercial use.
