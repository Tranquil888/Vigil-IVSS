# InsightFace backend

Vigil has a second face recognition backend built on InsightFace's SCRFD
detector and ArcFace recognition ONNX models. It runs alongside dlib; dlib
stays the default so existing installs do not change behaviour. Select it in
`config.toml` or Settings:

```toml
[inference]
device = "auto"              # auto | cpu | cuda | cuda:N

[face]
detector = "insightface"     # dlib_cnn | dlib_hog | insightface | none
insightface_model = "buffalo_s"  # buffalo_s | buffalo_sc | buffalo_l
insightface_det_size = 640   # SCRFD input side, 160..1280
insightface_det_thresh = 0.5
insightface_known_threshold = 1.00
insightface_unknown_threshold = 1.10
insightface_margin = 0.08
insightface_unknown_merge_threshold = 0.90
```

## Model choice

The InsightFace model zoo lists legacy packs with their detection and
recognition models, model sizes, and accuracy benchmarks:

| Pack | Detection | Recognition | Package size | Active files | LFW | CFP-FP | AgeDB-30 | IJB-C (E4) |
|---|---|---|---:|---:|---:|---:|---:|---:|
| `antelopev2` | SCRFD-10GF | ResNet100 @ Glint360K | 407 MB | ~191 MB | — | — | — | — |
| `buffalo_l` | SCRFD-10GF | ResNet50 @ WebFace600K | 326 MB | ~191 MB | 99.83 | 99.33 | 98.23 | 97.25 |
| `buffalo_s` | SCRFD-500MF | MobileFaceNet @ WebFace600K | 159 MB | ~16 MB | 99.70 | 98.00 | 96.58 | 95.02 |
| `buffalo_sc` | SCRFD-500MF | MobileFaceNet @ WebFace600K | 16 MB | ~16 MB | 99.70 | 98.00 | 96.58 | 95.02 |

Sources: InsightFace model zoo (`deepinsight/insightface`, `model_zoo/README.md`)
and the current Python package model guide. The published MR-ALL averages are
91.25 for `buffalo_l` and 71.87 for `buffalo_s`; the local ChokePoint results
below show the gap is much smaller on Vigil's camera-crop workload.

**Default: `buffalo_s`.** It combines a 0.5 GFLOPs detector with a 13 MB
MobileFaceNet recognizer and produces 512-d embeddings. Compared with dlib's
128-d ResNet it has ~4x the embedding dimension, a modern ArcFace objective,
and far better small/low-quality face detection. Compared with `buffalo_l` its
active detector and recognizer are roughly 12x smaller and much cheaper on an
RTX 3050 8 GB while keeping strong LFW/CFP-FP accuracy. `buffalo_sc` contains
the same two active ONNX files in a 15 MB archive (no landmark or attribute
models); use it if download size matters. `buffalo_l` remains available for
users who want the highest accuracy and have GPU headroom.

Vigil loads only the detection and recognition files directly through
InsightFace's model zoo. It never loads the landmark, gender/age, or other
unused models from a pack, so runtime memory and startup cost stay small even
if a full `buffalo_s`/`buffalo_l` directory is present.

## Install and model files

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[insightface]"
.\.venv\Scripts\python.exe scripts\fetch_insightface.py `
    --dest "$env:LOCALAPPDATA\Vigil\models" --pack buffalo_s
```

For NVIDIA GPUs install the GPU ONNX Runtime instead of the CPU build:

```powershell
.\.venv\Scripts\python.exe -m pip uninstall -y onnxruntime
.\.venv\Scripts\python.exe -m pip install onnxruntime-gpu
```

The installed ONNX Runtime needs matching CUDA/cuDNN/CUFFT runtime DLLs on
`PATH`. If the CUDA provider cannot be created, the backend falls back to CPU
and reports the actual provider in Diagnostics; it does not claim GPU use.

The fetch script downloads the official InsightFace v0.7 release archive over
HTTPS, verifies its pinned SHA256 and extracted member sizes, and installs only
the detector and recognizer under `<models dir>/insightface/<pack>/`. It never
runs from the application: missing packs degrade to motion-only events.

At the end of 2026, InsightFace 2.x introduced `raccoon_s`/`raccoon_l` and
requires Python 3.10+, while Vigil also supports Python 3.9 and the widely
mirrored `buffalo_*` v0.7 release packs. `buffalo_s` is the default here; it
uses the same SCRFD-500M detector and MobileFaceNet recognizer family as the
legacy compact packs and is directly supported by InsightFace 0.7.3+ and 1.x.
`buffalo_l` remains selectable for users who want the higher-capacity
SCRFD-10G/ResNet50 pair; `buffalo_sc` is the smallest download with identical
active weights to `buffalo_s`. Nothing in Vigil downloads a model at run time.

Model resolution checks, in order:

1. `<face.models_dir>/insightface/<pack>/`
2. `<face.models_dir>/<pack>/`
3. `<face.models_dir>/models/<pack>/`
4. `~/.insightface/models/<pack>/` (standard InsightFace cache; override the
   home with `VIGIL_INSIGHTFACE_HOME`)

## Thresholds

Embeddings are L2-normalized and scored with Euclidean distance
`sqrt(2 - 2 * cosine)`, the same formula dlib uses, but InsightFace's 512-d
ArcFace space has a different scale. Effective thresholds are selected from
the `insightface_*` fields whenever the active model id starts with
`insightface_`; dlib continues to use `known_threshold`, `unknown_threshold`,
`margin`, and `unknown_merge_threshold`.

| Setting | Default | Cosine equivalent | Meaning |
|---|---:|---:|---|
| `insightface_known_threshold` | 1.00 | 0.500 | below this, a clear known match |
| `insightface_unknown_threshold` | 1.10 | 0.395 | above this, a confident stranger |
| `insightface_margin` | 0.08 | — | required gap to runner-up person |
| `insightface_unknown_merge_threshold` | 0.90 | 0.595 | same-stranger grouping distance |

Per-person `threshold_override` values are raw distances on the active
model's scale; recalibrate them if you switch backends. See
[Calibration](calibration.md) for the leave-one-out workflow.

## Storage and live switching

Each enrolled photo contributes a normalized 512-d vector stored under
`model_id = "insightface_buffalo_s"` (or `insightface_buffalo_sc` /
`insightface_buffalo_l`). dlib vectors remain under `dlib_resnet_v1`. The two
embedding spaces never mix:

- Switching `face.detector` or `insightface_model` rebuilds the backend live,
  reloads the gallery for the new model id, closes the old backend, clears live
  stranger clusters, and resets open tracklets.
- Existing photos are not re-imported; press Rebuild embeddings on People (or
  run the CLI rebuild) to fill vectors for the new model id.
- Unknown visit clusters record the active model id and ignore centroids whose
  dimension differs.

## Reliability behaviour

| Situation | Result |
|---|---|
| InsightFace or ONNX Runtime not installed | Backend unavailable; motion events still work. Status says it is not installed. |
| Model pack not found | Backend unavailable with the pack name and search directory; no network call. |
| Recognition ONNX missing or too small | Detection works, embedding disabled; reason lists the missing file. |
| CUDA requested but provider/DLLs unavailable | Falls back to `CPUExecutionProvider`; status reports CPU and the fallback note. |
| Model fails to load | Backend unavailable with the loader error; app keeps running. |
| Pack directory changed / device changed | Live rebuild through `apply_config`; old session is closed. |

Additional runtime details:

- **Adaptive detector input:** SCRFD runs at the configured square side for
  camera frames, but caps tiny 96px crops to ~2x upscale (e.g. 192px input).
  This makes ChokePoint-style face crops detectable without running a 640px
  graph on a 96px image.
- **Detection reuse:** `detect()` caches 5-point landmarks for the last four
  frames using weak references. `embed()` aligns from the cached landmarks and
  falls back to a tight region detector only when the full frame found no face.
- **Warmup and cuDNN plan search:** CUDA sessions use
  `cudnn_conv_algo_search=HEURISTIC` and run one warmup pass at startup. On
  this machine that cut backend init from ~3.8 s to ~0.9 s (3.8 s -> 0.57 s in
  the benchmark) and removed a 0.7-2.8 s first-frame stall, while steady-state
  detection stayed around 9 ms per 640px frame.
- **Quiet loading:** InsightFace's model loader prints to stdout; Vigil
  redirects it so JSON CLI output and desktop logs stay clean.
- **Alignment:** the 5-point ArcFace similarity transform is implemented with
  NumPy/OpenCV and matches InsightFace's `norm_crop` exactly (zero pixel
  difference in verification).

## Measured results

Machine: Windows 11, RTX 3050 8 GB, Python 3.9.23, InsightFace 1.0.1,
ONNX Runtime GPU 1.19.2. Reproduce with:

```powershell
$models = "$env:LOCALAPPDATA\Vigil\models"
.\dlib-env\Scripts\python.exe scripts\eval_recognition.py `
    --detector insightface --insightface-model buffalo_s `
    --dataset data\chokepoint\faces --models $models `
    --limit-per-person 12 --gallery-score min --require-cnn --json
.\dlib-env\Scripts\python.exe tools\recognition_benchmark.py `
    --backend all --video-dir data\live-videos --frames 80 --stride 10 `
    --models $models --json
.\dlib-env\Scripts\python.exe tools\four_camera_probe.py `
    --video-dir data\latency-1080p --detector insightface `
    --insightface-model buffalo_s --seconds 10 --json
```

`four_camera_probe.py` uses the same data model directory by default; pass
`--models models` when testing a checkout-local dlib folder, or use the
default when the setup script installed models under `%LOCALAPPDATA%`. The
evaluation and benchmark commands need the images/videos from this repository,
which are not redistributed.

### Accuracy and recall

Leave-one-out with `gallery_score = min` and 12 images per person where
available (ChokePoint `P1E`/`P1L` have 25 people x 12):

| Dataset | Backend | Embeddings | Skipped | Top-1 | Genuine mean / p90 / max | Impostor mean / min | EER |
|---|---|---:|---:|---:|---|---|---:|
| ChokePoint P1E | dlib CNN | 272/300 | 28 | 98.2% | 0.201 / 0.294 / 0.426 | 0.378 / 0.258 | 8.3% @ 0.30 |
| ChokePoint P1E | InsightFace `buffalo_s` | 298/300 | 2 | **100.0%** | 0.652 / 0.907 / 1.157 | 1.220 / 1.053 | **1.2% @ 1.06** |
| ChokePoint P1L | dlib CNN | 292/300 | 8 | 100.0% | 0.204 / 0.268 / 0.341 | 0.362 / 0.227 | 9.2% @ 0.28 |
| ChokePoint P1L | InsightFace `buffalo_s` | 300/300 | 0 | **100.0%** | 0.664 / 0.797 / 0.984 | 1.213 / 0.997 | **0.0% @ 0.99** |
| Local `data/dataset` | dlib CNN | 21/24 | 3 | 100.0% | 0.136 / 0.208 / 0.258 | 0.447 / 0.430 | 0.0% @ 0.43 |
| Local `data/dataset` | InsightFace `buffalo_s` | 24/24 | 0 | 100.0% | 0.476 / 0.675 / 0.990 | 1.296 / 1.271 | **0.0% @ 1.00** |
| Local `data/captured_faces` | dlib CNN | 6/24 | 18 | 100.0% | 0.299 / 0.335 / 0.341 | 0.467 / 0.445 | 0.0% @ 0.33 |
| Local `data/captured_faces` | InsightFace `buffalo_s` | 24/24 | 0 | 100.0% | 0.459 / 0.951 / 1.103 | 1.260 / 1.149 | **0.0% @ 1.11** |

With the shipped defaults (known 1.00, unknown 1.10), InsightFace accepts
96.6% of P1E genuine pairs at 0% impostors, 100% of P1L genuine pairs with
92.7% of impostors rejected, 100% of local dataset genuine pairs at 0%
impostors, and 91.7% of captured-face genuine pairs at 0% impostors. On the
sampled real camera videos in `data/live-videos`, InsightFace detected faces
in 18 of 80 frames while dlib CNN detected none in the same 80 frames; on 120
ChokePoint crops InsightFace detected 119 and dlib 108.

### Speed and multi-stream capacity

`tools/recognition_benchmark.py` sampled 80 frames across the four
`data/live-videos` clips (RTX 3050, `HEURISTIC` cuDNN search, `buffalo_s`):

One representative run (repeat runs varied by roughly 1-3 ms and 12-15
estimated streams):

| Measure | dlib CNN | InsightFace `buffalo_s` |
|---|---:|---:|
| Backend init | 0.86 s | 0.56-1.40 s |
| Frames with a detection | 0/80 | 18/80 |
| Face embedding calls | 0 | 18 |
| Detection p50 / p95 | 12.5 / 18.3 ms | 9.1 / 11.1 ms |
| Embedding p50 / p95 | not reached | 3.6 / 3.8 ms |
| Per-frame p50 / p95 | 12.5 / 18.3 ms | 9.2 / 13.0 ms |
| Capacity at p95 (5 FPS streams) | 10* | **15** |

\* dlib's estimate is detection-only because it found no faces to embed.
On the 120 tight ChokePoint crops dlib's detector is faster (0.91 ms p50 vs
4.88 ms), but InsightFace embeds 34% faster (3.49 ms vs 5.31 ms p50) and
detected 11 more faces. On 40 1080p frames from `data/latency-1080p`,
InsightFace CPU fallback ran detection at p50 14.9 ms / p95 21.3 ms with a
0.66 s init, still enough for ~9 streams at 5 FPS on this CPU.

Four-camera probe (`data/latency-1080p`, 4 cameras x 5 analysis FPS, 10 s):
197-200 inference frames across repeat runs, 0 drops, 0 errors, display p50
31 ms / p95 47 ms / p99 63 ms, matching the existing display-latency budget.
The inference worker processed the 4-stream demand (about 20 frames/s) with
large headroom. Process RSS grew to ~1.2-1.35 GB with the CUDA provider (mostly
ONNX Runtime/CUDA runtime); measured GPU memory increase was roughly 0.1-0.3 GB
for the two active sessions.

### Scope and limits

- One inference worker is shared by all cameras, as designed. At p95 ~13 ms
  per frame for one visible face, an RTX 3050 has headroom for roughly 10-15
  streams at 5 analysis FPS; many faces per frame or a slower CPU reduce that
  estimate. Frames are sampled per camera and dropped from the bounded queue
  instead of delaying capture or display.
- Accuracy numbers come from local datasets; calibrate thresholds for your own
  gallery and camera angles (see [Calibration](calibration.md)). The captured
  set suggests a known threshold around 1.05-1.10 can be appropriate for some
  cameras, while ChokePoint favors 1.00-1.04.
- No anti-spoofing/liveness, age-invariant training, or cross-camera face
  clustering is provided. The `buffalo_*` model weights are distributed by
  InsightFace for non-commercial research use; check the model license before
  commercial deployment. Vigil's own code remains MIT-licensed.
