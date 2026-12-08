# V-Detect

Real-time object detection and inspection for industrial lines: RTSP IP cameras, YOLO26 (OpenVINO) inference,
zone-based alarm rules and Siemens S7 PLC integration — as a native desktop application (PySide6, Turkish UI).

![Main window](docs/images/ana_pencere.png)

## Features

- **Multi-camera monitoring** — one OS process per camera, latest-frame pipeline without backlog, automatic reconnect.
- **Polygon zones** — draw any number of zones per camera; detections are counted per zone and class.
- **Alarm rules** — e.g. *"fewer than 4 screws in zone Body"* for missing-part inspection; operators `< ≤ = ≠ ≥ >`,
  AND/OR, hold time, evaluation gate (always / reference part present / PLC trigger bit).
- **Siemens S7 PLCs (python-snap7)** — many-to-many mapping: lifebit, aggregate detection and fault bits per PLC,
  alarm/fault bit per camera, optional bit per rule; read-modify-write keeps the PLC program's own bits intact.
- **Camera fault monitoring** — no images, model not loaded or unreadable trigger → fault badge, event and PLC bit.
- **Event log & snapshots** — alarm/fault history in SQLite, snapshot per alarm, live *Log* window and rotating log file.
- **Privacy** — face blurring and display crop (detection still runs on the full frame).
- **Training data collection** — raw frames or video per session, AI paused while recording.
- **Kiosk deployment** — Windows installer (Inno Setup) and Linux AppImage, full-screen autostart.

## Quick Start

Requires Python 3.12.

```bash
git clone https://github.com/ersozo/v-detect-d.git
cd v-detect-d
python -m venv .venv
# Windows: .venv\Scripts\activate      Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt   # runtime + model conversion, build, tests
python scripts/prepare_models.py      # export yolo26n + every .pt in data/models (the app loads only exported models)

python desktop/main.py              # add --fullscreen for kiosk mode
```

On first start the `yolo26n` model is downloaded and converted to OpenVINO (needs internet once). Configuration,
models, snapshots and logs are stored in `data/` (development) or `%APPDATA%\VDetect` / `~/.local/share/v-detect`
(installed builds).

## Tests

```bash
pytest
```

The suite runs without hardware: python-snap7 is replaced by an in-memory fake, camera capture and detector by
stubs, and Qt runs offscreen. `tests/test_plc_snap7_protocol.py` additionally drives the real python-snap7 3.x
client against its built-in S7 server on localhost (skipped if python-snap7 3.x is not installed).

## Building

| Target  | Command                                                         | Output                           |
| ------- | --------------------------------------------------------------- | -------------------------------- |
| Models  | `python scripts/prepare_models.py [n s …] [path/best.pt]` (convert official or custom .pt models; the app has no PyTorch) | `data/models/`           |
| Windows | `python scripts/build.py` (PyInstaller + Inno Setup 6)          | `dist/VDetect/`, `Output/VDetect_Setup.exe` |
| Linux   | `./scripts/build_appimage.sh` — see [BUILD_UBUNTU.md](BUILD_UBUNTU.md) | `V-Detect-<version>-x86_64.AppImage` |

Start full screen at login: `VDetect.exe --install-autostart` / `./V-Detect-….AppImage --install-autostart`
(`--remove-autostart` to undo). Linux application menu with icon: `./V-Detect-….AppImage --install-menu`
(`--remove-menu` to undo).

## Documentation

- [Kullanım Kılavuzu](docs/KULLANIM_KILAVUZU.md) ([PDF](docs/V-Detect_Kullanim_Kilavuzu.pdf)) — user manual (Turkish):
  cameras, zones, alarm rules, PLC, logs, troubleshooting. Regenerate screenshots / PDF with
  `python scripts/make_manual_screenshots.py` and `python scripts/build_manual_pdf.py`.
- [ARCHITECTURE.md](ARCHITECTURE.md) — processes, data flow, alarm/PLC logic, persistence, packaging
- [BUILD_UBUNTU.md](BUILD_UBUNTU.md) — building the Linux AppImage

## Project Layout

```
desktop/    PySide6 UI (main window, camera cards, forms, log window), entry point desktop/main.py
backend/    camera processes, capture, detector, alarm rules, PLC, event store, config
scripts/    build, model preparation, autostart helpers
tests/      pytest suite
docs/       user manual and screenshots
```

## Notes

- The app runs exported models only (OpenVINO / ONNX Runtime). PyTorch and Ultralytics are in `requirements-dev.txt` for
  model conversion and are never bundled. Intel Macs can only install PyTorch 2.2.2; `requirements-dev.txt` pins it there.
- Camera passwords are stored in plain text in `cameras_db.json`; protect the data folder with OS permissions.
