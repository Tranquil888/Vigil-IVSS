# Architecture

Vigil is one process with a small number of long-lived threads. There is no
child process, no local server, and no IPC. A camera frame is a Python object
that travels through queues; the display reads only the newest one.

The desktop shell and the headless `vigil serve` loop are two hosts for the
same `AppContext`. The headless host owns no Qt objects: it installs SIGTERM
and SIGINT handlers for graceful shutdown and SIGHUP for live config reload,
then waits on events. `vigil` and its CLI commands live in `cli/` and never
import PySide6; the desktop `gui` extra is optional.

## Threads

| Thread | Count | Owns | Never does |
|---|---|---|---|
| Qt main | 1 | windows, pages, timers, tray, painting | face backends, database writes, blocking waits |
| Settings apply | 1 transient | prepares a changed face backend off the Qt thread, then activates it atomically through the inference worker | painting, database writes |
| Headless main | 1 | signal events, reload calls, shutdown | face backends, database writes, Qt |
| Capture supervisor | one per enabled camera | one video source, `LatestFrame`, sampling | inference, painting |
| Motion worker | one per camera with motion enabled | background model, zone masks | inference, database writes |
| Inference worker | 1 for all cameras | tracker, gallery decisions, snapshots, atomic backend activation | painting, database writes |
| DB writer | 1 | every event insert | inference, painting |
| Notifier | 1 | cooldowns, toast callbacks | inference, database writes |

The notifier delivers toasts by emitting a Qt signal. `ToastBridge` in
`gui/shell.py` queues that signal onto the GUI thread, so a worker never
touches a widget. On a headless server there is no toast callback; the
notifier records `status = "unavailable"`, `reason = "no_notification_channel"`
and never pretends a desktop toast was shown.

## Data flow

```
camera -> CaptureSupervisor -+-> LatestFrame(1) ---------------> VideoTile timer
                             |
                             +-> motion queue (2) -> MotionWorker -> motion gate
                             |                                         |
                             +-> inference queue (4) <-----------------+
                                        |
                                        v
                                 InferenceWorker
                                   -> tracker
                                   -> quality gate
                                   -> embedding + gallery
                                   -> EventBus ------> DBWriterThread -> SQLite
                                                \----> Notifier -> tray toast
                                                \----> OverlayStore -> VideoTile
```

The capture supervisor publishes every frame to `LatestFrame`. It publishes
a copy to the motion queue every `motion.sample_every` frames. It publishes
to the inference queue only when the motion gate is open and the time-based
sampler is due. The sampler uses `inference.analysis_fps`, not the camera
frame rate, so a 25 fps camera at 5 analysis fps sends one frame in five.

`LatestFrame` has a capacity of one. `put` replaces the previous frame and
returns immediately. `latest` never waits. `DropOldestQueue` drops its oldest
item when full, so a slow consumer increases the drop counter, not latency.

The display tile polls at `display.grid_fps` or `display.single_fps` and
calls `latest()` on its timer. It does not consume a queue and cannot
back up. `tests/test_latency_invariant.py` guards this with a p95 budget, and
`tests/e2e/test_latency.py` repeats the check with a burned-clock video, a
real capture thread, and a 150 ms inference delay.

## Clocks

- `Frame.captured_at` is monotonic. It measures age and timeouts.
- `Frame.wall_time` is epoch time. It is written to the database and shown
  in the UI.
- Overlay expiry is monotonic.
- Event timestamps are epoch floats.

Keeping the two clocks separate avoids wall-clock jumps breaking the stall
detector or the latency measurement.

## Database

SQLite in WAL mode with `foreign_keys=ON` and `synchronous=NORMAL`. The
schema is created at startup by `storage.schema.create_schema`.

- `DBWriterThread` is the only writer of events, tracklets, clusters, and
  notifications. It reads `EventRecord` objects from its own bus
  subscription, drains up to 128 records per batch, prefetches existing
  `dedupe_key` values in one query, bulk-inserts simple events and
  notifications, and retries a failed batch record-by-record. Duplicate
  `dedupe_key` values are skipped before insert, and a unique index backs that
  check.
- `Reader` opens its own connection for the GUI. It never writes.
- `PeopleStore` and `EmbeddingStore` are used by the GUI for short,
  user-initiated transactions: create a person, add a photo, disable a
  person, rebuild the gallery. These writes are small and cannot contend
  with the event burst enough to matter. Event writes still go through the
  single writer thread.

Tables:

| Table | Holds |
|---|---|
| `schema_meta` | schema version |
| `camera` | camera ids and names |
| `person` | name, alias, role, notes, enable/notify/watchlist flags, threshold override, avatar path |
| `role` | built-in and custom role records: slug, label, alert flag |
| `person_image` | imported photo path, sha256, quality |
| `embedding` | normalized vector blob, model id, dimension |
| `tracklet` | one row per decided tracklet |
| `event` | motion, known face, stranger, uncertain, camera online/offline |
| `snapshot` | JPEG path and hash |
| `unknown_cluster` | centroid, first and last seen, visit count |
| `notification` | delivery channel, status, reason |

Embeddings are stored as little-endian float32 blobs and are never written to
the developer log. The gallery is rebuilt from enabled people only, for the
active backend's model id (`dlib_resnet_v1` for dlib, `insightface_<pack>` for
InsightFace). The two embedding spaces stay separate; switching the backend
reloads the gallery, resets open tracklets, and closes the old model session.

## Failure behavior

- A camera that will not open enters `BACKOFF`, retries with exponential
  backoff plus jitter, and publishes `camera_offline` after
  `capture.offline_notify_after_s`. A reconnect publishes `camera_online`.
- A camera that opens but stops delivering frames for
  `capture.stall_timeout_s` is treated as stalled and reconnects.
- A missing CNN model downgrades detection to HOG. A missing shape or ResNet
  model disables embedding and recognition, and the settings page shows the
  reason. A missing dlib leaves motion events working.
- For InsightFace, a missing package or pack makes that backend unavailable;
  a missing recognizer disables embedding while detection still runs; a
  missing or failed CUDA provider falls back to CPU and Diagnostics reports the
  provider actually used. No model is downloaded at run time.
- A full inference queue drops old frames. The result is fewer observations,
  not a slower display.
- During shutdown the context stops capture first, then inference, the
  notifier, and the writer. The event bus and overlays are closed last.

## Configuration boundary

`config/models.py` is the only schema. `config/loader.py` merges a partial
TOML file over the defaults and writes it back with tomlkit, preserving
comments in scalar sections. Arrays of tables (`[[cameras]]`) are rebuilt on
save, which is the documented cost of editing structured camera data.

The GUI reads a `VigilConfig` object and the read-only views exposed by
`AppContext`. It never constructs a worker, never imports dlib, and never
opens the database directly. The CLI shares the same SQLite database, config
loader, `PeopleStore`, `AppContext` enrollment methods, and diagnostics
report; it is another client, not a second source of truth.

On Windows camera secrets use DPAPI. On POSIX they use Fernet with a
`secrets.key` file and 0600 permissions on the key and store; the headless
CLI `vigil secrets` manages that store.

## Where the invariants live

| Invariant | Enforced by |
|---|---|
| capture drains continuously | `CaptureSupervisor._publish`, no blocking calls |
| display reads only the newest frame | `LatestFrame` capacity 1, tile timer |
| inference consumes sampled copies | `FrameSampler`, `DropOldestQueue` |
| no display-path dlib calls | GUI imports; `VideoTile` only reads overlays |
| one DB writer | `DBWriterThread`, GUI writes limited to people edits |
| secrets and vectors stay out of logs | `telemetry/redaction.py` |
| thresholds are configurable | `config/models.py` and the Settings page |
