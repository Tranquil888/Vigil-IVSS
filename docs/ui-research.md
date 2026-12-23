# UI and recognition research notes

Notes from looking at how comparable local surveillance tools handle face
enrollment, review, and live layouts, and how Vigil applies the ideas.

## Frigate face recognition

Frigate's face library separates a Train tab from recent recognitions and
advises building a foundation with a few clear front-facing photos, then adding
variation slowly. It explicitly warns that a single high-confidence frame does
not assign a name; recognition is decided across observations for a person
tracklet, weighted by face size. Its FAQ also says blurry, tiny, or grayscale
samples hurt more than they help.

How Vigil applies it:

- Per-person face avatars are cropped from the largest detected face with a
  small margin, showing the operator which crop is actually enrolled.
- Photo import keeps the durable source photo and reports face failures
  clearly; embeddings stay derived data that can be rebuilt.
- Tracklet voting and quality weighting in `analysis/decisions.py` and
  `analysis/pipeline.py` already follow the multi-observation rule. Vigil adds
  an optional per-person threshold override without removing the global
  thresholds.
- The People page now exposes role, alias, notification, watchlist, and
  threshold controls so a known person can be muted, watched, or tuned
  individually.

## Double Take and image preprocessing

Double Take retries Frigate images through multiple detector attempts and
preprocesses images with OpenCV before handing them to a detector. It also
keeps a training library separate from match results and exposes per-person
training images.

How Vigil applies it:

- `analysis/detection.py` adds a still-photo retry ladder: configured detector,
  HOG fallback, upscaling for small crops, overlapping tiles for large photos,
  and CLAHE contrast enhancement as a last resort. Every rectangle is mapped
  back to original image coordinates.
- The live pipeline still makes only one detector pass per sampled frame, so
  the display latency invariant and inference budget are unchanged.
- The People page renders the role list from storage, showing built-in and
  custom roles with an alert marker. Manage roles opens a modal editor for
  adding, renaming, flagging, or deleting custom roles; built-ins stay fixed,
  and removing a role moves its people to resident.
- The Events page adds an Alerts only filter over strangers, uncertain faces,
  watchlist people, and alert roles, and event details show the role label.
- The Live page adds a Columns selector (Auto or 1-4) while keeping draggable
  dividers, Reset layout, and double-click single view. With no enabled
  cameras the grid host stays visible with 2x2 "No camera enabled"
  placeholders instead of switching to an empty state.
- The left-rail toggle is pinned to one fixed window position in both expanded
  and collapsed states so the control never jumps under the pointer.

## Live layouts and event review

Surveillance consoles commonly let operators drag grid dividers rather than
forcing one fixed tile size, keep a single-camera view one double-click away,
and show a snapshot next to the selected event row rather than in a separate
window.

How Vigil applies it:

- The Live grid is built from nested `QSplitter`s (row splitter plus column
  splitters), with square 6 px handles, Reset layout, and double-click to open a
  tile in Single view.
- People and Cameras use draggable splitters between list and editor.
- Events uses a vertical splitter between the table and detail panel, a
  snapshot preview, resizable columns, a time-range filter, auto refresh, and
  CSV export. Stranger rows keep the green left stripe from `docs/DESIGN.md`.
