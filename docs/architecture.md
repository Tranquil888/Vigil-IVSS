# Architecture

Vigil is primarily one Python process with long-lived worker threads and an
embedded local web/API server. It does spawn optional/local child processes
for stream-copy recording (system FFmpeg or the optional go2rtc restream
sidecar) and exposes SQLite-backed state to local CLI clients. A camera frame
is a Python object that travels through queues; the display reads only the
newest one.

The desktop shell and the headless `vigil serve` loop are two hosts for the
same `AppContext`. The headless host owns no Qt objects: it installs SIGTERM
and SIGINT handlers for graceful shutdown and SIGHUP for live config reload,
then waits on events. `vigil` and its CLI commands live in `cli/` and never
import PySide6; the desktop `gui` extra is optional. The web server, recording
workers, storage manager, backup scheduler and notifier are owned by
`AppContext` and start/stop with it; all of them degrade visibly when an
optional dependency, model, provider or child binary is absent.

## Threads

| Thread | Count | Owns | Never does |
|---|---|---|---|
| Qt main | 1 | windows, pages, timers, tray, painting | face backends, database writes, blocking waits |
| Settings apply | 1 transient | prepares a changed face backend off the Qt thread, then activates it atomically through the inference worker | painting, database writes |
| Headless main | 1 | signal events, reload calls, shutdown | face backends, database writes, Qt |
| Capture supervisor | one per enabled camera | one video source, `LatestFrame`, sampling | inference, painting |
| Motion worker | one per camera with motion enabled | background model, zone masks | inference, database writes |
| Inference worker | 1 for all cameras | tracker, gallery decisions, snapshots, atomic backend activation | painting, database writes |
| Recording worker | one per enabled recorded camera | segment writer (`CameraRecorder`), FFmpeg/PyAV/OpenCV backend, optional child process | inference, painting |
| Storage manager | 1 when recording/storage is active | retention/quota/free-space cleanup, orphan index sync, event flags | inference, painting |
| Web/API server | 1 accept loop plus bounded request threads | local UI/API, auth/RBAC, MJPEG/SSE, media range serving | model calls on live path, painting |
| Restream sidecar manager | 1 optional | loopback-only go2rtc lifecycle/config | inference, painting |
| Backup scheduler | 1 when enabled | periodic SQLite backups and pruning | inference, painting |
| DB writer | 1 | event/notification inserts and retention prune | inference, painting |
| Notifier | 1 | cooldowns, channel dispatch, toast callbacks | inference, database writes |

The notifier delivers toasts by emitting a Qt signal. `ToastBridge` in
`gui/shell.py` queues that signal onto the GUI thread, so a worker never
touches a widget. On a headless server there is no toast callback; the
notifier records `status = "unavailable"`, `reason = "no_notification_channel"`
and never pretends a desktop toast was shown. Outbound channels (SMTP,
webhook, MQTT, ntfy, Telegram) are disabled by default and make no network
call while disabled.

Recordings are written by independent per-camera recorder threads so a slow
disk or a camera reconnect cannot stall capture or display. A recorder may
spawn system FFmpeg for stream-copy segments (10 s default); if FFmpeg/PyAV is
absent it falls back to OpenCV re-encode or reports an explicit unavailable
status. The `StorageManager` thread owns retention, quotas, free-space
emergency deletion and orphan reconciliation; it is never on the display or
inference path.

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
                                   -> optional object detector / person gate
                                   -> tracker
                                   -> quality gate
                                   -> embedding + gallery + rules
                                   -> EventBus ------> DBWriterThread -> SQLite
                                                \----> Notifier -> channels/toast
                                                \----> StorageManager (segment flags)
                                                \----> RecordingManager (motion/event gating)
                                                \----> OverlayStore -> VideoTile
                                                \----> Web SSE / metrics

camera -> CameraRecorder (stream copy / fallback) -> cache -> recordings/<cam>/...
                                                        \-> RecordingStore index -> StorageManager cleanup

Browser/mobile -> WebServer -> auth/RBAC -> Reader (SQLite reads) / media ranges
                                \--------> MJPEG / optional go2rtc WebRTC/MSE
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
  check. Snapshot retention unlinks only files contained under the snapshots
  directory.
- `Reader` opens its own connection for the web UI/API/diagnostics. It never
  writes. Recording segment index reads also go through `RecordingStore`
  connection-per-call queries and are bounded with default limits on web
  list endpoints.
- `PeopleStore`, `EmbeddingStore`, `AuthStore`, `AuditStore`, `ClusterStore`,
  `RecordingStore` and the config/web handlers run short transactions from
  their callers (people edits, login/session touch throttling, audit,
  recording index inserts/deletes). SQLite WAL permits one writer at a time;
  keep these transactions short and never put them on capture/display paths.
  Event/notification inserts still go through the single writer thread.

Tables (schema v7):

| Table | Holds |
|---|---|
| `schema_meta` | schema version |
| `camera` | camera ids and names |
| `person` | name, alias, role, notes, enable/notify/watchlist flags, threshold override, avatar path |
| `role` | built-in and custom role records: slug, label, alert flag |
| `person_image` | imported photo path, sha256, quality |
| `embedding` | normalized vector blob, model id, dimension (optional encryption at rest) |
| `tracklet` | one row per decided tracklet |
| `event` | motion, known face, stranger, uncertain, object/person/rule, camera online/offline |
| `snapshot` | JPEG path and hash |
| `unknown_cluster` | centroid, first and last seen, visit count |
| `notification` | delivery channel, status, reason, attempts, error, updated_at |
| `recording_segment` | camera, path, start/end timestamps, size, codec, flags, lock/state |
| `user` | local accounts, scrypt password hash, role, enabled, timestamps, encrypted TOTP secret/state |
| `user_recovery_code` | hashed single-use TOTP recovery codes with used timestamp |
| `session` | hashed session token, CSRF token, user, expiry, last seen |
| `api_key` | hashed API key, prefix, role, scopes, expiry/revocation |
| `audit_log` | timestamp, user, action, target, detail, IP |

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
  not a slower display. Recording/storage/web failures degrade visibly through
  status/diagnostics and never block capture/display.
- A missing optional recording tool/model/provider reports an explicit
  `unavailable` / fallback status instead of pretending to work. Web threads
  serve indexed media snapshots/ranges and never call live face models; clip
  redaction uses a separate lazy offline backend when available and a fast
  full-frame mosaic fallback if it cannot initialize.
- During shutdown the context stops the web server, restream sidecar, backup
  scheduler, cameras, inference, notifier, recordings, storage manager, clips
  and DB writer in order, then closes the bus, overlays, backends, reader and
  database.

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
| event/notification inserts through one writer | `DBWriterThread` (other stores use short transactions) |
| recording/storage/web never block display | independent worker threads, bounded queues, `LatestFrame`-only display reads |
| secrets and vectors stay out of logs | `telemetry/redaction.py` |
| thresholds are configurable | `config/models.py` and the Settings page |
