# -*- mode: python ; coding: utf-8 -*-
import os
import sys
# More aggressive collection for OpenVINO frontends and plugins
from PyInstaller.utils.hooks import (collect_all, collect_data_files, collect_dynamic_libs,
                                     collect_submodules, copy_metadata)

# Inference runs on OpenVINO / ONNX Runtime only. PyTorch and Ultralytics
# are dev-only (model conversion) and must never end up in the bundle.
datas, binaries, hiddenimports = collect_all("onnxruntime")

# python-snap7 3.x is pure Python (no snap7.dll). Collect all submodules
# since some are imported lazily. Should an old 1.x/2.x be installed by
# mistake, collect_dynamic_libs still bundles its DLL instead of shipping a
# build whose PLC silently fails.
binaries += collect_dynamic_libs("snap7")
datas += collect_data_files("snap7")
hiddenimports += collect_submodules("snap7")

# OpenVINO is particularly tricky with plugins/frontends
datas_ov, binaries_ov, hiddenimports_ov = collect_all("openvino")
# copy_metadata is crucial for OpenVINO 2024 discovery
datas += datas_ov + copy_metadata("openvino")
binaries += binaries_ov
hiddenimports += hiddenimports_ov + [
    'openvino._pyopenvino',
    'openvino.inference_engine',
    'openvino.preprocess',
    'openvino.runtime',
]

# Ensure we get the frontend libraries which are often missed
try:
    import openvino
    ov_path = os.path.dirname(openvino.__file__)
    
    # Mirror the entire internal hierarchy of the openvino package
    for root, dirs, files in os.walk(ov_path):
        for file in files:
            if file.endswith('.so') or '.so.' in file:
                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(root, os.path.dirname(ov_path))
                binaries.append((full_path, rel_path))
            elif file == 'plugins.xml':
                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(root, os.path.dirname(ov_path))
                datas.append((full_path, rel_path))
except ImportError:
    pass

block_cipher = None

# Base directories
project_root = os.getcwd()
backend_dir = os.path.join(project_root, 'backend')
desktop_dir = os.path.join(project_root, 'desktop')

# Exported models (data/ is git-ignored, so a fresh clone has none). The app
# cannot download or convert models, so the build refuses to continue
# without them: run `python scripts/prepare_models.py` first.
models_dir = os.path.join(project_root, 'data', 'models')
_exports = [f for f in (os.listdir(models_dir) if os.path.isdir(models_dir) else [])
            if f.endswith(('_openvino_model', '.onnx'))]
if not _exports:
    raise SystemExit("ERROR: no exported models in data/models. "
                     "Run 'python scripts/prepare_models.py' (dev requirements) first.")
# Bundle only the exports, not the .pt sources
model_datas = []
for f in _exports:
    src = os.path.join(models_dir, f)
    # a folder's files go into a folder of the same name; a file into data/models
    model_datas.append((src, os.path.join('data', 'models', f) if os.path.isdir(src) else os.path.join('data', 'models')))

a = Analysis(
    [os.path.join(desktop_dir, 'main.py')],
    pathex=[project_root, backend_dir, desktop_dir],
    binaries=binaries,
    datas=datas + [
        ('backend', 'backend'),
    ] + model_datas,
    hiddenimports=hiddenimports + [
        'qasync',
        'PySide6.QtOpenGLWidgets',
        'PySide6.QtSvg',
        'cv2',
        'openvino',
        'onnxruntime',
        'snap7',
        'pydantic',
        'backend.camera_process',
        'backend.detector',
        'backend.plc_manager',
        'backend.plc_client',
        'backend.process_manager',
        'backend.event_store',
        'backend.capture',
        'backend.config',
        'backend.models',
        'backend.translations',
        'backend.version',
        'backend.alarm_rules',
        'backend.snapshots',
        'backend.model_paths',
        'backend.model_meta',
        'backend.image_io',
        # backend modules are also imported by their top-level names
        # (backend/ is on sys.path), e.g. inside the camera subprocess
        'desktop.autostart',
        'desktop.ui.log_window',
        'backend.logging_setup', 'logging_setup',
        'alarm_rules', 'snapshots', 'camera_process', 'capture', 'detector',
        'config', 'models', 'plc_client', 'plc_manager', 'process_manager',
        'event_store', 'translations', 'version', 'model_paths', 'model_meta', 'image_io',
        'unittest',
    ],
    hookspath=[],
    # ... (rest stays the same)
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'tkinter',
        # dev-only (model conversion); also keeps them out if installed
        'torch', 'torchvision', 'ultralytics', 'onnx', 'onnxslim',
        'matplotlib', 'polars', 'scipy', 'pandas', 'IPython',
        # Qt modules the app does not use
        'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick',
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtQuick3D', 'PySide6.Qt3DCore',
        'PySide6.QtMultimedia', 'PySide6.QtPdf', 'PySide6.QtCharts', 'PySide6.QtDataVisualization',
        'PySide6.QtBluetooth', 'PySide6.QtPositioning', 'PySide6.QtSensors', 'PySide6.QtDesigner',
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

# Linux: use the target's own C++ runtime and GBM. Bundled copies from the
# build system (older than the target's) are loaded first and break the
# target's Mesa graphics driver: EGL fails, Qt falls back without OpenGL and
# the camera views stay blank (seen on Ubuntu 24.04 with a 22.04 build).
# Every supported target is the build system's release or newer, so its own
# copies are new enough.
if sys.platform.startswith('linux'):
    _host_libs = ('libstdc++.so', 'libgcc_s.so', 'libgbm.so', 'libdrm.so')
    a.binaries = [b for b in a.binaries if not os.path.basename(b[0]).startswith(_host_libs)]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='VDetect',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False, # Set to False for clean production build
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.abspath(os.path.join('desktop', 'ui', 'assets', 'icon.ico')) if os.path.exists(os.path.join('desktop', 'ui', 'assets', 'icon.ico')) else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='VDetect',
)
