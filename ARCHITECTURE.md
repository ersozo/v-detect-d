# V-Detect — System Architecture

## Overview

V-Detect is a native desktop application for real-time object detection, industrial monitoring and AI dataset collection.
It captures RTSP camera feeds, runs YOLO26 inference (via OpenVINO), counts detections per polygon zone and class, evaluates
configurable **alarm rules** (e.g. "fewer than 4 screws in zone *Body*" for missing-part inspection), monitors camera health,
and drives Siemens S7 PLCs with many-to-many output mapping. A raw data harvesting pipeline supports custom model training.

---

## Design Principles

| #   | Principle                             | Implementation                                                                                       |
| --- | ------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| 1   | **Streaming ≠ Detection ≠ PLC**       | Camera processes only capture/detect/count; alarm logic and PLC I/O live in the main process         |
| 2   | **Each camera = separate OS process** | `multiprocessing.Process` per camera for CPU isolation (no GIL)                                      |
| 3   | **Backlog-free**                      | Reader thread keeps only the newest frame; leaky queues (`maxsize=1`) for frames and events          |
| 4   | **Many-to-Many PLC**                  | Each camera (and each rule) defines its own PLC bit outputs; one PLC serves many cameras             |
| 5   | **Rules in the main process**         | Rule changes apply instantly without restarting cameras; PLC trigger bits are read where rules run   |
| 6   | **Fail safe, never latch**            | Stale/stopped cameras, paused AI or unreadable triggers never raise or hold an alarm; faults are reported separately |
| 7   | **Don't touch foreign PLC bits**      | PLC bytes are read-modify-written; only V-Detect's own bits change                                   |
| 8   | **Crash-safe configuration**          | Atomic JSON writes with `.bak` backup; invalid entries are skipped, never wipe the whole file        |
| 9   | **Native Desktop UI**                 | PySide6 (Qt), Turkish UI, per-camera alarm colours and fault badges                                  |
| 10  | **AI-Aware Data Collection**          | Raw capture pipeline; AI paused while recording                                                      |
| 11  | **Privacy-First Cropping**            | Crop applied *after* inference — detection on full frame, UI view and snapshots are cropped          |
| 12  | **Production Data Isolation**         | OS-standard data paths (%APPDATA% / ~/.local/share)                                                  |
| 13  | **Bundled Optimized Inference**       | Pre-exported OpenVINO/ONNX models can be bundled (`scripts/prepare_models.py`)                       |

---

## System Diagram

```
                 ┌──────────────────────────────────────────────┐
                 │               PySide6 Desktop                │
                 │      MainWindow · CameraCards · Forms        │
                 └───────▲──────────────────────────▲───────────┘
          frames (JPEG,  │                          │  alert / fault
          leaky queue)   │                          │  callbacks
                 ┌───────┴──────────────────────────┴───────────┐
                 │             AppState (lazy init)             │
                 │   ProcessManager · EventStore · configs      │
                 │  ┌────────────────────────────────────────┐  │
                 │  │ PLCManager                             │  │
                 │  │  · legacy detection alarm              │  │
                 │  │  · RuleEngine per camera               │  │
                 │  │  · camera fault monitor                │  │
                 │  │  · PLC read / write loop (10 Hz)       │  │
                 │  └────────────────────────────────────────┘  │
                 └───────▲────────────────┬────────────────┬────┘
                         │ events         │ commands       │ snap7
                         │ (counts,       │ (config,       │ (read / write)
                         │  leaky)        │  set_alarm …)  │
                 ┌───────┴────────────────▼─────┐          │
                 │ CameraProcess × N            │          │
                 │ (one OS process per camera)  │          │
                 │  ├ RTSP reader thread        │          │
                 │  ├ YOLO detection            │          │
                 │  ├ zone × class counting     │          │
                 │  ├ annotate / privacy crop   │          │
                 │  └ snapshots, data collection│          │
                 └──────────────┬───────────────┘          │
                                ▼                          ▼
                 ┌──────────────────────────────┐   ┌──────────────────────────┐
                 │ captures/<camera name>/      │   │ PLC A · PLC B · PLC …    │
                 │   detections/ · training/    │   │ Siemens S7, many ↔ many  │
                 └──────────────────────────────┘   └──────────────────────────┘
```

---

## Data Flow

### Frame pipeline (per camera process)

```
RTSP camera
  │  cv2.VideoCapture (FFmpeg, TCP) — read continuously by a background thread
  ▼
RTSPCapture.read()          newest frame not returned before (waits ≤ 5 s,
  │                         None → reconnect). Slow loop = latest frame only;
  │                         fast loop = every frame once (real-time recordings)
  ├─► Data collection active? → save raw frame / video, AI paused
  ▼
Detector.detect()           YOLO on OpenVINO / ONNX Runtime (exported models, no torch)
  │                         on the bounding box of all zones (or ROI / full frame)
  ▼
Zone assignment             a detection counts in EVERY zone containing its centre
  │
  ├─► annotate (boxes, zones, labels) → privacy crop → JPEG → frame_queue
  ├─► event → event_queue   {is_detected, all_counts, zone_counts, names,
  │                          evaluated, model_ok, timestamp, frame_ts}
  ├─► buffer                annotated JPEGs of detection frames, last 3 s
  └─► snapshot              the frame the main process asks for ("snapshot" frame_ts)
                            + ≤ 1/s while the alarm lasts
                              (legacy mode: while detecting; rule mode: while
                               the main process reports a rule alarm)
```

### Alarm decision (main process, `PLCManager`, 10 Hz)

```
event_queues ──► per camera:
   ├─ no alarm rules → legacy: any detection in zones/ROI = alarm (0.8 s off-delay)
   └─ alarm rules    → RuleEngine:
         gate open?  (always | anchor object in zone | PLC trigger bit = 1)
         rules       count(zone, class) <op> N   combined with AND / OR
         hold time   condition must persist hold_ms (default 1 s) to set/clear
   ├─ fault monitor  → no images / model not loaded / trigger unreadable (3 s hold)
   ├─ on change      → UI callback, EventStore row, "set_alarm" to camera (snapshots);
   │                   on alarm start also "snapshot" with the deciding event's frame_ts
   └─ PLC I/O        → read trigger bits, write lifebit / alarm / fault / rule bits
```

### IPC

| Queue            | Direction      | Content                                                                               |
| ---------------- | -------------- | ------------------------------------------------------------------------------------- |
| `frame_queue`    | camera → UI    | Annotated JPEG bytes (leaky, latest only)                                             |
| `event_queue`    | camera → main  | Detection state and per-zone/per-class counts (leaky, latest only)                    |
| `control_queue`  | main → camera  | `update_config`, `set_zones`, `set_roi`, `clear_*`, `update_quality`, `update_data_collection`, `set_alarm`, `snapshot`, `disk_full`, `get_frame` |
| `response_queue` | camera → main  | `(request_id, jpeg)` replies to `get_frame`; never blocks the camera, stale replies are discarded |

The UI's `CameraWorker` looks its frame queue up again whenever it changes, so the feed recovers automatically when a camera
process is restarted (health check every 10 s, settings changes).

---

## Alarm Rules

Configured per camera in **Kamera Ayarları → Alarm Kuralı Ayarla** (`camera["alarm_rules"]`, validated by `AlarmRuleSet`):

| Setting        | Values                                                                                     |
| -------------- | ------------------------------------------------------------------------------------------ |
| Rule           | zone (or all zones) × class ID × operator (`<` `<=` `==` `!=` `>=` `>`) × count             |
| Combination    | AND (all rules met) / OR (any rule met)                                                    |
| Hold time      | condition must hold continuously for `hold_ms` to raise and to clear the alarm (default 1000) |
| Gate           | *always* · *anchor*: a reference object (class, min count) is visible in a zone (0.5 s tolerance) · *plc*: level-triggered PLC bit |
| Outputs        | camera alarm bit (`plc_outputs`) and optional bit per rule                                 |

Safety behaviour: a rule referring to a deleted zone never fires; no evaluation while the camera is stale, the AI is paused
for data collection, the model failed to load, or the PLC trigger is unknown. Rule and anchor classes are added to the
detector's class list automatically. Zones carry stable ids (`z_xxxxxxxx`) so renaming a zone does not break rules. A zone's `color`
(`#RRGGBB`, picked with the same colour dialog as the alarm colour) is purely visual; older configs with `severity` are migrated on load.

## Camera Fault Monitoring

A running camera is **faulted** when, for at least 3 s: no event for 5 s (or none within 60 s of start-up), the model is not
loaded, its PLC trigger bit cannot be read, or its alarm evaluation fails. Cameras stopped on purpose and data collection are not faults.
Faults are shown as a badge on the camera card, logged as events and written to PLC bits (see below).

## PLC Communication (`plc_manager.py`, `plc_client.py`)

Per PLC instance, every cycle (10 Hz):

| Bit                       | Configured in       | Meaning                                                              |
| ------------------------- | ------------------- | -------------------------------------------------------------------- |
| Lifebit                   | PLC form            | toggles every cycle (main process alive)                             |
| Detection (aggregate)     | PLC form            | any camera mapped to this PLC is alarming                            |
| Camera fault (aggregate)  | PLC form (optional) | any camera mapped to this PLC is faulted                             |
| Camera alarm bit          | Camera form         | this camera's alarm                                                  |
| Camera fault bit          | Camera form         | this camera's fault                                                  |
| Rule bit                  | Alarm rule dialog   | this rule is met                                                     |
| Trigger (read)            | Alarm rule dialog   | rule gate in *plc* mode                                              |

* Writes are grouped per (DB, byte) and **read-modify-written**; bits not owned by V-Detect are preserved.
* If two mappings target the same bit, `True` wins (an alarm is never masked).
* Outputs that disappear (camera deleted, mapping removed) are written `False` once.
* Outputs also count as "disappeared" when the PLC's own bits or its DB number are changed; an old address the PLC does not
  have is logged and skipped. After a change of IP/rack/slot nothing is reset, because that is another device.
* Every PLC has its own connect / read-write job. A PLC that does not answer delays neither the other PLCs nor the alarm
  evaluation; its trigger bits count as unknown after 2 s.
* Changing a PLC's IP/rack/slot or disabling it drops the old connection immediately; reconnects are retried every 30 s.
* An error in one cycle is logged and the loop goes on. A camera whose alarm cannot be evaluated has no alarm and is faulted.
* A camera is "mapped" to a PLC if it has a camera output, a rule output or its trigger on that PLC.

## Event Log (`event_store.py`, `events.db`)

One row per **state change** (alarm or fault on/off), not per frame. Columns are class-neutral:
`camera_id`, `is_detected` (became active 1 / cleared 0), `obj_count`, `timestamp`, `label` (e.g. `Gövde: Vida < 4 (görülen 2)`),
`kind` (`detection` / `rule` / `fault`), `snapshot_ts` (capture time of the frame the alarm was decided on). Rows older than 90 days are deleted at start-up and once a day. A damaged
database is renamed to `events.db.corrupt-<timestamp>` and a new one is started. Older databases are migrated
automatically (legacy `person_*` columns renamed, new columns added).

Snapshots are stored as `captures/<camera>/detections/<YY.MM.DD>/<unix-milliseconds>.jpg`, named after the
capture time of the frame they show. Each event carries the capture time of the frame its counts come from
(`frame_ts`); when an alarm starts the main process stores it as `snapshot_ts` and asks the camera to save exactly
that frame, so the count in the event text and the boxes in the image always come from the same frame.
Double-clicking an alarm in the sidebar opens that file; events without `snapshot_ts` (older versions) fall back to
the snapshot closest to the event time (±5 s, whole-second names included).

## Logging (`logging_setup.py`, `log_window.py`)

Camera processes send their log records to the main process through a multiprocessing queue (`QueueHandler` →
`QueueListener`). The main process writes every record, tagged with its source (camera, `PLC`, `Sistem`), to:

- `<data>/logs/vdetect.log` — rotating, 5 MB × 5 files, kept in the field where no console exists;
- an in-memory buffer (last 5000 lines) shown live in the **Log** window (level / source filters, search,
  "open log folder");
- the console, in development runs only.

Passwords in RTSP URLs are masked (`rtsp://user:***@host`) before anything is written. Native OpenCV/FFmpeg
messages (e.g. `[tcp @ …] Connection refused`) bypass Python logging and only appear on a console; V-Detect's own
"Failed to connect" / "Reconnecting" messages carry the same information.

## Robustness

- **One instance per data folder** (`vdetect.lock`, Qt `QLockFile`): two instances would fight over the same PLC bits.
- **Durations use the monotonic clock**, wall time is only stored in events and file names; setting the PC clock is harmless.
- **Bounded UI backlog**: `CameraWorker` has at most one decoded frame waiting for the UI thread.
- **Crash reasons are logged**: camera process crashes and uncaught exceptions in Qt slots / threads go to the log file.
- **Storage limits** (`storage.py`, `settings.json`, checked every minute): snapshots older than 90 days are deleted; above
  90 % disk usage the oldest go first (never the last 7 days). If that is not enough, cameras get `disk_full` and only save
  alarm-start images. Unreadable settings switch the clean-up off instead of falling back to defaults.
- **Health check** (10 s) restarts dead camera processes and retries cameras that could not be started.
- RTSP open / read time out after 15 s / 5 s (OpenCV default: 30 s).

## Configuration Persistence (`config.py`)

`cameras_db.json` and `plcs_db.json` are written atomically (temp file + `fsync` + replace) and the previous version is kept
as `*.bak`. On load, an unreadable file is recovered from the backup; invalid cameras/PLCs are skipped individually and the
original file is preserved as `*.invalid-<timestamp>` for manual recovery. If a file cannot be written, the user is told.

## Model Loading (`detector.py`)

Only exported models are loaded: `*_openvino_model` (OpenVINO) or `.onnx` (ONNX Runtime, CPU). `model_paths.py` maps the
camera setting to candidates (size `n` → `yolo26n_*`, `best` / legacy `best.pt` → `best_openvino_model`, `best.onnx`;
user folder before bundled; frozen Linux/macOS prefer ONNX) and skips incomplete exports; the detector tries them in
order. A `.pt` without an export is reported with the conversion command. Pre/post-processing mirrors Ultralytics
(centred letterbox, pad 114, class-aware NMS at IoU 0.5 for raw `[1, 4+nc, N]` outputs, `[1, N, 6]` for end-to-end
exports); `tests/test_detector.py` compares the boxes against Ultralytics when it is installed. Conversion happens only in
`scripts/prepare_models.py` (dev requirements).

---

## File Map

```
desktop/
├── main.py                 Entry point (qasync loop). Light at import time: camera subprocesses
│                           (spawn) re-import it. Flags: --fullscreen, --install/--remove-autostart
├── autostart.py            Login autostart: Windows Startup shortcut / XDG autostart entry
├── core/
│   └── app_state.py        Global state, created lazily by AppState.init()
└── ui/
    ├── main_window.py      Dashboard: camera grid, full-screen toggle, event sidebar
    ├── camera_widget.py    CameraCard + CameraWorker (frame decoding thread), alarm/fault visuals
    ├── log_window.py       "Log": live log viewer with filters
    ├── color_button.py     Shared colour picker button (alarm colour, zone colour)
    ├── info_button.py      "i" icon with an explanation on hover / click
    └── forms/
        ├── camera_form.py          Connection, AI, image and PLC output settings (+ validation)
        ├── alarm_rule_form.py      Alarm rule editor with live counts
        ├── plc_form.py             PLC manager & instance editor
        ├── roi_form.py             Polygon zone editor
        ├── crop_form.py            Visual privacy-crop selection
        ├── storage_form.py         Snapshot retention and disk limit
        ├── data_collection_form.py Training-data recording settings
        └── validation.py           Pydantic errors → Turkish messages

backend/
├── camera_process.py       Per-camera process: capture, detect, zone×class counting, annotate, publish
├── capture.py              RTSPCapture with background reader thread and reconnect
├── detector.py             Loading of exported YOLO models and inference
├── alarm_rules.py          RuleEngine (operators, AND/OR, hold time, gates)
├── plc_manager.py          Alarm decisions, fault monitoring, multi-PLC I/O loop
├── plc_client.py           snap7 helpers: connect, read bits, read-modify-write outputs
├── process_manager.py      Camera process lifecycle, IPC, capture folders, health check
├── event_store.py          SQLite audit trail (state changes, retention, migrations)
├── snapshots.py            Snapshot file names; write / find an event's snapshot
├── storage.py              Snapshot retention, disk limit, pausing saves on a full disk
├── logging_setup.py        Central logging: child→main queue, rotating file, UI buffer, masking
├── config.py               Paths and crash-safe JSON persistence
├── models.py               Pydantic models (cameras, zones, rules, PLCs)
├── zone_colors.py          Zone default colours, legacy severity migration, hex→BGR
├── translations.py         COCO class names → Turkish
└── version.py

scripts/
├── build.py                Windows: PyInstaller bundle + Inno Setup installer (version passed in)
├── build_appimage.sh       Linux: AppImage via linuxdeploy
├── prepare_models.py       Download & pre-export models into data/models before packaging
├── build_manual_pdf.py     docs/KULLANIM_KILAVUZU.md → PDF (python-markdown + Qt WebEngine)
├── make_manual_screenshots.py  Regenerate docs/images (real dialogs, demo data, synthetic workpiece)
├── setup_startup.py        Dev wrapper for desktop/autostart.py
└── vdetect.desktop         Desktop entry used inside the AppImage

tests/                      pytest suite (no hardware: fake snap7, stub capture/detector, offscreen Qt)

docs/
├── KULLANIM_KILAVUZU.md    User manual (Turkish)
├── V-Detect_Kullanim_Kilavuzu.pdf   PDF version (scripts/build_manual_pdf.py)
└── images/                 Screenshots used by the manual and README

data/                       Development data (git-ignored). Installed builds use:
│                           Windows: %APPDATA%\VDetect   Linux: ~/.local/share/v-detect
├── cameras_db.json (+ .bak) Camera definitions, zones, alarm rules, PLC outputs
├── plcs_db.json    (+ .bak) PLC instances
├── events.db               Alarm / fault audit trail
├── logs/vdetect.log        Application log (rotating)
├── models/                 YOLO weights and exports
└── captures/<camera name>/
    ├── detections/<YY.MM.DD>/   Alarm snapshots
    └── training/session_*/      Raw data collection (JPG / AVI)
```

Renaming a camera moves its capture folder (never merges into an existing one); camera names must be unique.

---

## Dependencies

- **UI**: PySide6, qasync
- **AI**: OpenVINO, onnxruntime (Ultralytics / PyTorch only for model conversion, dev requirements)
- **Computer vision**: OpenCV
- **Industrial**: python-snap7 (Siemens S7)
- **Validation**: pydantic v2
- **Storage**: SQLite3 (stdlib)
- **Tests**: pytest

`requirements.txt` is the runtime set (no PyTorch / Ultralytics); `requirements-dev.txt` adds model conversion, build and
test tools. PyTorch publishes no macOS Intel wheels after 2.2.2; `requirements-dev.txt` pins torch 2.2.2 / torchvision
0.17.2 / numpy<2 on macOS x86_64 only.

---

## Hardware Considerations

The multiprocess architecture scales with CPU cores.
- **Minimum**: 4 cores (2–4 cameras)
- **Recommended**: 8+ cores (8+ cameras)
- **Acceleration**: Intel CPU with OpenVINO support recommended (CPU inference; no CUDA path).

---

## Deployment & Packaging

### Models
`data/` is not in git. Run `python scripts/prepare_models.py [n s ...]` on the build machine before packaging; the spec
refuses to build without exported models, and bundles only the exports (not the `.pt` files). The app never downloads or
converts models.

### Windows
`python scripts/build.py` → PyInstaller (`vdetect.spec`) → `dist/VDetect`, then Inno Setup (`vdetect_installer.iss`) with
the version from `backend/version.py` → `Output/VDetect_Setup.exe`. ISCC.exe is looked up via the `ISCC` env var, PATH,
the registry, Program Files and `%LOCALAPPDATA%\Programs` (per-user install); an old installer is deleted first, and the
script fails if the installer could not be built. Ship `Output/VDetect_Setup.exe`, never `dist/VDetect/VDetect.exe` alone
(it needs the `_internal` folder next to it).

### Linux (Ubuntu)
`./scripts/build_appimage.sh` → PyInstaller + linuxdeploy → `V-Detect-<version>-x86_64.AppImage` (see BUILD_UBUNTU.md).

### Autostart (kiosk use)
`VDetect.exe --install-autostart` or `./V-Detect-….AppImage --install-autostart` registers a full-screen start at login
using the executable's real path (`--remove-autostart` undoes it). In development: `python scripts/setup_startup.py`.

---

## Running Locally

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt

pytest                      # test suite
python desktop/main.py      # run the application
python scripts/build.py     # Windows production build
```

---

## Known Limitations

- Camera passwords are stored in plain text in `cameras_db.json` (protect the data folder with OS permissions).
- Training data is never deleted automatically; above the disk limit data collection is paused.
- Read-modify-write of a PLC byte is not atomic: a bit the PLC program changes between V-Detect's read and write of the same
  byte is overwritten with its old value. Reserve whole bytes for V-Detect.
- When the app is closed, its last alarm bits stay in the PLC; the PLC program must watch the lifebit.
