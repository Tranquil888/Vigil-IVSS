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
