# Performance and configuration review

Date: 2026-12-23. Scope: recognition pipeline, SQLite storage, display path,
camera capture, configuration surface, and settings-to-runtime wiring.

## Summary

The review found and fixed three classes of issues:

1. **Settings that were wired only to the UI or config file** and did not
   affect running behavior.
2. **Hot-path costs** in gallery scoring, database writes, display-frame
   conversion, and unbounded in-memory state.
3. **Stability gaps** around camera reconfiguration, motion-disabled capture,
   batch write failures, and partial settings saves.

All 435 tests pass on Windows CPython 3.9.23 with `PySide6` and the local
`dlib-cuda` environment (3 POSIX-only permission tests skip on Windows).

## Measured improvements

Run `python tools/core_benchmark.py` to reproduce. Numbers below are from this
machine, 2026-12-23, before and after the changes in this review.

| Path | Before | After | Change |
|---|---:|---:|---|
| Gallery `min`, 1,000 people x 3 photos | 8.353 ms/query | 0.725 ms/query | ~11.5x faster |
| Gallery `top3_mean`, 1,000 people x 3 photos | 12.965 ms/query | 1.199 ms/query | ~10.8x faster |
| Pipeline `process`, 200 people x 3 photos | 1.476 ms/frame | 0.228 ms/frame | ~6.5x faster |
| DB writer, 1,500 dedupe-key events | 2,111 events/s | 4,392 events/s | ~2.1x faster |
| DB writer, 1,500 motion events (no dedupe key) | per-record transactions | 33,264 events/s | bulk batch path |
| Display tile refresh, new 1080p frame | 1.238 ms conversion+copy | 0.010 ms | no-copy shared buffer |
| Display tile refresh, same frame again | re-converted | 0.002 ms | frame identity cache |
| Reader, 50,000 rows, limit 200 | ~1.2-1.7 ms | ~1.2-1.3 ms | indexed for growth |

Motion update stayed at ~1.5 ms/frame for MOG2 and ~0.2-0.3 ms for the
lighter algorithms. Motion was intentionally not approximated.

### What changed in each hot path

- **Gallery scoring** (`analysis/gallery.py`): replaced Python loops over every
  person and per-person `rows - query` allocations with one contiguous matrix
  cache (`matrix @ query` plus cached row norms), `np.minimum.reduceat` for
  `min`, and `np.lexsort` plus a three-row vectorized sum for `top3_mean`.
  Cache invalidation happens on add/remove/replace. A brute-force equivalence
  test covers random 40-person galleries in both modes.
- **Pipeline** (`analysis/pipeline.py`): the gallery speedup removes most of
  the per-frame Python cost; `_detect` now filters detections below
  `face.min_face_px` before they create tracklets or overlay labels.
- **DB writer** (`storage/writer.py`): drains up to 128 queued records per
  batch, prefetches existing dedupe keys in one query, bulk-inserts simple
  events and notifications, and uses one transaction per batch. A failing
  batch is rolled back, counters restored, and records retried individually so
  one bad record does not lose good records or duplicate them. `_handle_record`
  remains as a single-record compatibility wrapper.
- **Database** (`storage/schema.py`, version 4): added
  `embedding(model_id, person_id)`, `event(person_id, ts_start)`,
  `event(tracklet_id)`, `event(snapshot_id)`, and `event(unknown_cluster_id)`
  indexes. `create_schema` adds missing indexes to existing databases with
  `CREATE INDEX IF NOT EXISTS`-equivalent `checkfirst` logic, so upgrades do not
  require dropping or recreating data.
- **Display** (`gui/widgets/video.py`): `VideoTile` keeps the frame array alive
  and wraps it in a `QImage` view instead of copying every frame, and reuses
  the converted image when the same frame is refreshed again. The static
  `_to_qimage` helper still returns an owned copy for callers that need one.
- **Avatar cache** (`gui/widgets/avatar.py`): cropped/list/detail avatar pixmaps
  are cached by path, mtime, name, size, and scheme; a bounded cache prevents
  repeated disk reads during Events auto-refresh while file changes invalidate.

## Bounded state and stability fixes

- **Track history** is capped at 32 samples in `IouTracker`; a long-lived face
  no longer grows an unbounded list.
- **Unknown clusters** older than `unknown_merge_window_s` are dropped on the
  next assignment; ids still advance monotonically.
- **Notifier cooldown map** drops expired entries periodically instead of
  retaining every cluster id forever.
- **Preroll buffer** is bounded to at most 10 frames per camera, preserves the
  original frame resolution and coordinate space so tracking and overlays stay
  aligned, and is filtered by `max_frame_age_s` when read. Delivery on gate
  open reserves one inference-queue slot for the current frame, so at most
  `queue_size - 1` pre-roll frames are delivered (with `queue_size=1`, none).
- **Camera rebuilds** now clear queued old-source frames and request inference
  tracklet resets for removed, added, and changed cameras after building the
  new worker set but before any new capture thread starts, so a new source
  cannot inherit votes or queued frames from an old one. The reset goes through
  the existing worker-thread reset queue.
- **Capture-thread config updates** are guarded by a supervisor lock;
  `set_inference_config` no longer mutates sampler or preroll deques while the
  capture thread is using them, and an unchanged analysis fps no longer resets
  the sampling deadline.
- **Settings save** validates a candidate config copy before touching the live
  config, and restores the previous sections if writing the file fails.
  Invalid values no longer leave a half-mutated runtime config. Applying new
  sections also refreshes the inference config reference held by capture
  supervisors, so preroll age limits do not stay stale.
- **Camera changes** now keep visible views in sync: live tile labels and the
  live camera selector update on a rename without rebuilding capture, and the
  Events camera filter follows added or removed cameras on its next refresh.
- **Role dialog/list** and **people page** edge cases from the prior UX pass
  remain covered: built-ins are fixed, deleting a role reassigns people,
  unknown stored roles are preserved instead of overwritten, and long labels
  are plain text.

## Configuration effectiveness audit

Every field is now either applied live or explicitly documented as a
next-launch setting. The settings UI spec is checked by a test against all
Pydantic section fields.

| Section | Field | Effect and application |
|---|---|---|
| `app` | `theme` | Applied live to the Qt stylesheet. |
| `app` | `log_level` | Applied live to the `vigil` logger on config apply/reload. |
| `app` | `start_minimized` | Startup behavior; read before the window is shown. |
| `inference` | `device` | Reloads the face backend when changed. |
| `inference` | `analysis_fps` | Updates capture supervisor sampling interval live; sampler now uses deadline scheduling to avoid float-boundary drift. |
| `inference` | `queue_size` | Resizes the bounded inference queue live. |
| `inference` | `max_frame_age_s` | Checked per queued frame in the inference loop and for preroll read. |
| `face` | `detector` | Reloads the face backend. |
| `face` | `known_threshold`, `unknown_threshold`, `margin`, `min_votes` | Read live in observation/tracklet decisions. |
| `face` | `min_face_px` | Now filters live detections below the minimum before tracking. |
| `face` | `min_face_px_embed` | Quality gate prevents embedding smaller faces. |
| `face` | `best_k` | Keeps the best observations per tracklet. |
| `face` | `uncertain_policy` | Applied live when a tracklet ends uncertain. |
| `face` | `gallery_score` | Selects `min` or `top3_mean` scoring live. |
| `face` | `max_detect_side` | Reloads the backend detector scale. |
| `face` | `unknown_merge_window_s`, `unknown_merge_threshold` | Reconfigured in place on the live grouper. |
| `face` | `track_iou`, `track_max_gap_s` | Updated on live trackers on apply. |
| `face` | `min_tracklet_observations` | Checked on finalise; exposed in Settings UI. |
| `face` | `models_dir` | Reloads the backend using the new model directory. |
| `motion` | `enabled` | Rebuilds capture/motion workers; disabled motion no longer fills the motion queue. |
| `motion` | `algorithm`, `sample_every`, `max_side`, `threshold_pct`, `min_area_px`, `min_duration_frames`, `cooldown_s`, `suppress_global_pct` | Rebuild capture/motion workers; `max_side` now scales the longest frame dimension. |
| `motion` | `preroll_s` | Bounded full-resolution capture ring feeds pre-trigger frames to inference when the motion gate opens; delivery is capped by `queue_size - 1`. |
| `display` | `grid_fps`, `single_fps` | Existing grid/single tile timers update live through `VideoTile.set_fps`. |
| `display` | `overlay_ttl_s` | Read per overlay publish. |
| `notify` | `desktop_enabled`, `sound_enabled`, `stranger_cooldown_s` | Read live by notifier/shell. |
| `capture` | `stall_timeout_s`, `backoff_*`, `offline_notify_after_s` | Rebuild capture workers with new values. |
| `capture` | `open_timeout_ms`, `buffer_size` | Passed to newly built OpenCV sources on rebuild. |
| `storage` | `data_dir` | Resolved at startup (and by CLI); next launch uses the new path. |
| `storage` | `event_retention_days` | Updated on the live DB writer; changing it resets the prune deadline so retention applies immediately. |
| `storage` | `log_retention_days` | Now pruned live on config apply/reload as well as startup. |
| `storage` | `snapshot_jpeg_quality` | Updated on the live snapshot store. |
| camera | `id`, `name`, `source`, `enabled`, `snapshot_enabled`, `motion`, `zones` | Rebuild/apply through camera manager and inference worker. `{stream}` in `source` is replaced by `analysis_stream` (`sub`/`main`); placeholder is documented in Cameras. |

## Accuracy review

- The local `data/dataset` evaluation was run with the installed CNN backend
  on GPU: 21 embeddings from 2 people, top-1 21/21, genuine mean distance
  0.136 (max 0.258), impostor mean 0.447 (min 0.430). At the shipped
  `known_threshold=0.28` and `unknown_threshold=0.38`, genuine pairs were
  accepted and impostor pairs were rejected on this small set. This confirms
  the default thresholds on this data; it does not replace calibration on a
  larger gallery (`docs/calibration.md`).
- `FrameSampler` previously stored `last = now`, which could skip a frame at
  floating-point boundaries and lower the effective analysis rate. It now
  advances a deadline by the exact interval and tolerates floating-point noise.
- Small detections below `min_face_px` no longer create tracks, overlays, or
  uncertain events; the previous behavior made that filter a no-op.
- `preroll_s` now lets frames captured before the motion gate opens reach
  recognition, which improves the chance of a usable face/snapshot on the
  first motion trigger without putting capture or display behind inference.
- No threshold defaults, model weights, or calibration assumptions were
  changed. Accuracy limits (dataset dependence, HOG fallback on CPU, no
  anti-spoofing, single-camera unknown grouping) remain documented in
  `docs/calibration.md`, `docs/models.md`, and `README.MD`.

## Scalability and residual limits

- SQLite remains a single-writer store by design. The batch writer removes
  transaction overhead for bursts; motion bursts are bulk inserted, while
  face events with tracklet/snapshot/cluster detail remain per-record inserts
  inside one transaction.
- Gallery scoring is an exact full scan of the in-memory matrix. At 1,000
  people it is under 1 ms per query; an approximate nearest-neighbor index
  would be needed only at a much larger enrollment scale and is intentionally
  out of scope for the local single-process design.
- Event retention runs hourly and now uses indexed lookup columns for orphan
  cleanup. Very large databases still benefit from SQLite vacuum/maintenance
  outside the app.
- Snapshot JPEG encoding and DB snapshot writes remain in the inference/writer
  path as before; face model inference remains the dominant cost on real
  hardware.
- `start_minimized` and `storage.data_dir` are intentionally read at startup;
  changing them in Settings updates the TOML file for the next launch.
- The full-resolution preroll ring costs up to `preroll_s * analysis_fps`
  frames per camera, capped at 10. That bound is deliberate: downscaling would
  change detector coordinates, tracking IoU, and overlay scale. Lower
  `preroll_s` or `queue_size` if memory is tight on many high-resolution
  cameras.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\core_benchmark.py
.\.venv\Scripts\python.exe scripts\eval_recognition.py --dataset data\dataset `
    --models models --detector dlib_cnn --limit-per-person 12 `
    --gallery-score min --require-cnn --json
```

The full test suite covers schema/index upgrade, batch rollback isolation and
same-batch duplicate ordering, successful settings save plus validation and
file-write rollback, presence of every settings section field (the behavior
audit above is exercised by the module/pipeline tests), frame-sampler deadline
behavior, preroll resolution/cap/frames, motion-disabled queues, analysis-stream
substitution, camera-rebuild queue clearing and pre-start resets, gallery
equivalence and cache invalidation, bounded caches, camera rename/filter sync,
and the display frame-reuse path.


## InsightFace backend review (2026-12-24)

Scope: the optional InsightFace second recognition backend, its config and
model selection, threshold mapping, storage model ids, evaluation tooling,
real camera/video validation, and multi-stream performance on an RTX 3050 8 GB.

### Model and configuration decisions

- Researched the InsightFace model zoo and selected `buffalo_s` as the default:
  SCRFD-500MF detection + MobileFaceNet (WebFace600K) 512-d recognition, ~16 MB
  of active weights, LFW 99.70 / CFP-FP 98.00. `buffalo_l` remains selectable
  for maximum accuracy; `buffalo_sc` has the same active weights in a 15 MB
  archive. Only detector and recognizer ONNX files are loaded.
- Added `face.detector = "insightface"`, pack selection, detector size and
  threshold, and calibrated `insightface_*` known/unknown/margin/merge
  thresholds. Effective thresholds are selected by active model id so dlib's
  0.28/0.38 thresholds and storage vectors are untouched.
- Embeddings are keyed by `insightface_<pack>` model id. Live backend changes
  close the old session, reload the active gallery, clear live clusters, reset
  tracklets, and never mix 128-d and 512-d vectors. `StrangerGrouper` ignores
  mismatched centroid dimensions.

### Optimization findings and changes

- **Direct two-model loading** through `insightface.model_zoo` instead of
  `FaceAnalysis` avoids loading unused landmark/genderage models, avoids
  `ensure_available` network checks (model resolution is local only), and
  cuts startup. InsightFace's loader stdout is redirected so JSON CLI output
  is valid.
- **cuDNN algorithm search:** the default `EXHAUSTIVE` search caused a 2.8 s
  warmup first run (3.8 s backend init, ~0.7 s first small-crop inference).
  Setting `cudnn_conv_algo_search = HEURISTIC` plus one startup warmup reduced
  init to ~0.6-0.9 s and the first-crop stall to ~15 ms while steady-state
  640px detection stayed ~9 ms (7.7 ms exhaustive vs 9.0 ms heuristic on raw
  frames; the startup trade is strongly favorable for live reloads).
- **Adaptive SCRFD input size** caps tiny image upscaling to ~2x (e.g. 96 px
  ChokePoint crop -> 192 px input). At the fixed 640 side SCRFD found 0 faces
  on 96 px crops; adaptive detection found 119/120 crops and is required for
  enrollment and calibration.
- **Detection cache and alignment reuse:** `detect()` caches 5-point landmarks
  for up to four live frames with weak references, so embedding a track does
  not rerun detection. A tight-region landmark recovery handles fallback
  enrollment rects when full-frame detection found no face. Alignment is a
  closed-form 5-point similarity warp in NumPy/OpenCV (verified identical to
  InsightFace `norm_crop`).
- **Provider fallback and honest status:** `auto` prefers
  `CUDAExecutionProvider`; `cpu`, `cuda`, `cuda:N`, `openvino`, `directml`/
  `dml`, `coreml`, `rocm` and `xnnpack` are validated in config. The
  backend instantiates sessions, then inspects the providers each session
  actually received; if CUDA requested but failed, it runs on CPU and reports
  CPU plus the fallback note in Diagnostics.
- **The display path is untouched:** the inference worker still owns all
  model calls on its own thread; cameras only sample into the bounded queue
  and the display only reads `LatestFrame`.
- **Robustness:** missing package/pack/recognizer degrades cleanly without
  network calls; stdout is quiet; `insightface_det_size` is rounded to a
  multiple of 32; ONNX Runtime default logger severity is raised to suppress
  dynamic-shape warning floods in stderr.

### Measured validation

Commands are recorded in [InsightFace](insightface.md) and reproduced locally on
2026-12-24 with `dlib-env` (Python 3.9.23, RTX 3050 8 GB, InsightFace 1.0.1,
ONNX Runtime GPU 1.19.2).

- ChokePoint P1E (25 people x 12): InsightFace 298/300 embeddings, 100% top-1,
  EER 1.2% @ 1.06, default known 1.00 accepts 96.6% genuine at 0% impostors;
  dlib CNN 272/300 embeddings, 98.2% top-1, EER 8.3% @ 0.30.
- ChokePoint P1L holdout: InsightFace 300/300, 100% top-1, EER 0% @ 0.99;
  dlib CNN 292/300, 100% top-1, EER 9.2% @ 0.28.
- Local datasets: InsightFace 24/24 embeddings on both `data/dataset` and
  `data/captured_faces` (dlib: 21/24 and 6/24 respectively) with 100% top-1.
- Real videos (`data/live-videos`, 80 sampled frames): InsightFace detected
  faces in 18/80 frames, with 9.1-9.8 ms detection p50 / 11.1-13.0 ms p95,
  3.6-3.8 ms embedding p50 / 3.8-5.2 ms p95, 13.0-15.8 ms per-frame p95, and
  12-15 estimated 5-FPS streams at p95 across repeat runs. dlib CNN detected no
  faces on the same frames and took 12.5-13.6 ms detect p50 / 18.3-23.6 ms p95.
- Held-out validation (`tools/recognition_validation.py`, 2026-12-24):
  synthetic non-face 0/60 false detections; real-frame background crops 0/96;
  P1L video with P1E-only enrollment (disjoint session/photos) 155/155 known
  frames correct with 0 as Unknown, 0/145 unenrolled frames as Known (9
  uncertain), tracklet level 7/7 known correct and 0/8 unknown as Known; live
  video unknown identities 0/63 as Known. Continuous-face measured service
  (detect + embed + decision) averaged 12.9-13.5 ms, p95 14.1-15.4 ms;
  bounded-queue simulation gives 12-14 streams at 5 FPS with zero drops and 14
  streams with <=1% drops; 16 streams begins dropping (3.4-6.2%), 20 streams
  23-25%. Use 12 streams as the conservative planning number.
- Four-camera 1080p probe (4 x 5 FPS, 10 s): 197-200 inference frames across
  runs, 0 drops, 0 errors, display p50/p95/p99 31/47/63 ms, within the display
  budget.
- CPU fallback on 40 1080p frames: detect p50/p95 14.9/21.3 ms, init 0.66 s,
  ~9 estimated streams at 5 FPS; GPU RSS ~1.2-1.35 GB process with CUDA
  runtime, GPU memory delta roughly 0.1-0.3 GB.

### Residual limits

- One inference worker serializes all cameras and faces per frame; the
  batched multi-face embedding path exists (`embed_batch`, added in 3.0) but
  still runs on the single inference worker. Single-face frames have large
  headroom on the RTX 3050, while many faces per frame or CPU-only systems
  will lower the stream estimate.
- Threshold defaults are calibrated on ChokePoint and the local captured sets;
  every real gallery should be recalibrated. `captured_faces` suggests some
  cameras benefit from a known threshold near 1.10-1.15.
- `buffalo_s` runs through ONNX Runtime CPU/CUDA; TensorRT and model
  quantization were not enabled. Model weights carry InsightFace's
  non-commercial research terms.
- Packaging can collect InsightFace/ONNX Runtime when present, but frozen
  Windows builds still need matching CUDA/cuDNN runtime DLLs for GPU use.

### Verification

```powershell
$models = "$env:LOCALAPPDATA\Vigil\models"
# Use a supported Python 3.12-3.14 venv on modern releases; dlib-env was the
# historical local GPU/dlib environment used for the 2026-12-24 numbers.
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools\recognition_benchmark.py --backend all --video-dir data\live-videos --frames 80 --stride 10 --models $models --json
.\.venv\Scripts\python.exe tools\four_camera_probe.py --video-dir data\latency-1080p --detector insightface --insightface-model buffalo_s --seconds 10 --json
.\.venv\Scripts\python.exe scripts\eval_recognition.py --detector insightface --insightface-model buffalo_s --dataset data\chokepoint\faces --models $models --limit-per-person 12 --gallery-score min --require-cnn --json
.\.venv\Scripts\python.exe tools\recognition_validation.py --backend insightface --insightface-model buffalo_s --models $models --json
```

## Final performance and optimization review (25 December 2026, shipped in v3.2.0)

Scope: hot paths, recording/storage cleanup, recording interval queries,
web streaming/API sizing, capture lifecycle, quality/object preprocessing,
config resolution, gallery updates, metrics and benchmark coverage. A
read-only review produced P0-P3 findings; the following were fixed in this
pass (remaining items are listed below so they are not lost):

| Finding | Fix |
|---|---|
| P0: clip redaction shared the live face backend, blurred whole frames with 51x51 Gaussian on every frame and leaked `VideoCapture` on errors. | Clip redaction now uses a separate lazy offline backend (when the host backend is not injected), bounded to 2 concurrent exports, releases capture/writer in `finally`, uses a fast mosaic fallback only when detection fails/unavailable, and returns **no** full-frame blur when the detector finds no faces. |
| P0: recording cleanup loaded every segment, used `rglob` sorted over the whole tree, re-resolved config per row and ran `SUM` on every quota deletion (O(N²)). | Orphan sync streams `segments_page`; orphan discovery iterates `rglob` without materializing/sorting; retention caches per-camera effective config per cleanup run; quota/free-space enforce batches of 100 oldest rows and compute total bytes once (subtracting freed bytes). |
| P0: interval queries (`camera_id + end_ts >= start + start_ts <= end`) scanned archive history via the `(camera_id, start_ts)` index. | Added `ix_recording_segment_camera_end (camera_id, end_ts, start_ts)`; `create_schema`/`_ensure_indexes` adds it on existing databases. |
| P1: recording managers subscribed to bus activity even in continuous mode and never unsubscribed. | Activity bus subscription is enabled only for motion/event gated recording, cleared on mode change, and removed on stop; re-added on start. |
| P1: SSE subscription leaked on HEAD/error paths; MJPEG encoded/sent unchanged frames and cached JPEGs by `id(image)`. | SSE subscribes inside the stream callback (HEAD never subscribes); MJPEG caches by frame identity (not object id), skips unchanged frames and only holds the last frame reference per camera. |
| P1: `/api/recordings` returned the entire archive by default. | Defaults to the newest 500 segments (max 2000, `limit` query supported). |
| P1: snapshots read the full JPEG into memory; static assets re-read disk with `no-store`. | Snapshot responses stream via the file response; static files are cached by mtime and served with `public, max-age=3600` (service worker `no-cache`). |
| P2: capture set OpenCV timeouts after open, did not close a failed source, published a frame after stop, and grew `state_history` unbounded. | OpenCV open params include open/read timeout; failed open closes the source; stop is checked after read before publish; `state_history` is capped at 128 entries. |
| P2: quality gate computed grayscale/Laplacian before checking minimum face size/backend capability. | Capability and geometric `min_face_px_embed` checks happen before `assess_quality`. |
| P1/P2: notifier single-thread blocking, snapshot encode on inference thread, single shared inference queue fairness, per-frame Pydantic resolution, gallery full rebuild per photo, metrics repeated aggregates, benchmark coverage. | Not changed in this pass; documented as residual scaling limits below. |

### Remaining performance limits (honest)

- The notifier processes channels sequentially on one thread; a slow channel
  can delay later alerts/toasts up to its timeout/retries. Per-channel worker
  queues are the next improvement for high alert volume.
- Snapshot JPEG encode/hash/write still runs on the inference thread when a
  tracklet closes; a bounded snapshot writer is the next improvement for
  many-face frames.
- One inference worker serves one shared drop-oldest queue; preroll bursts can
  evict other cameras' pending frames. Per-camera queues/round-robin are a
  larger architectural change, not a regression from this pass.
- Config resolution rebuilds effective section models per frame/per tracklet;
  gallery rebuild on photo enrollment re-reads all embeddings. Fine for the
  1-16 camera typical site; cache/incremental update is recommended at
  64+ cameras or large galleries.
- `/api/metrics` still performs aggregate counts/sums per scrape; cache stats
  with a short TTL when scraping large archives frequently.
- Benchmark tools cover core hot paths, synthetic recording/soak and
  recognition validation, not HTTP load, clip export throughput or storage
  cleanup at archive scale; add those benchmarks before making 64-128 camera
  performance claims.
