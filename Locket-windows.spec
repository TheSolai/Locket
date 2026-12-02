# -*- mode: python ; coding: utf-8 -*-
"""
Locket — Windows PyInstaller spec.

This is the same as Locket.spec but without the macOS .app bundle wrapper
(it produces a one-folder bundle at dist/Locket/Locket.exe).

Build with (on Windows, or in a Windows CI runner):
  pyinstaller Locket-windows.spec

Output:
  dist/Locket/Locket.exe       (the launcher)
  dist/Locket/_internal/        (Python + deps)
  dist/Locket/data/dist/        (frontend)
  dist/Locket/data/src-ui-public/  (icons)
"""
import sys
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve()
ENTRY = str(ROOT / "locket.py")

DATA = [
    # The compiled React app (index.html + assets/*). Only these two — not
    # the whole dist/ folder, which also holds PyInstaller's own output and
    # the disk-image staging directory.
    (str(ROOT / "dist" / "index.html"), "dist"),
    (str(ROOT / "dist" / "assets"), "dist/assets"),
    (str(ROOT / "src-ui" / "public"), "src-ui-public"),
]

HIDDEN_IMPORTS = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "api",
    "api.server",
    "api.db",
    "api.ollama",
    "api.cards",
    "api.system",
    "api.enneagram",
    "api.enneagram_soul",
    "api.enneagram_quiz",
    "api.memory_categories",
    "api.keeper",
    "api.hardware",
    "aiosqlite",
    "clr_loader",
    # python-multipart — FastAPI imports it lazily on the file-upload route,
    # so PyInstaller's static analysis can miss it. Without it the bundled
    # app dies at startup.
    "python_multipart",
    "multipart",
] + collect_submodules("uvicorn")

# Excluded modules — stuff we know we don't need that would bloat the bundle.
# matplotlib stays excluded (we don't use it).
EXCLUDES = [
    "tkinter",
    "test",
    "unittest",
    "pytest",
    "matplotlib",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "PySide6",
    "wx",
    "gtk",
]

a = Analysis(
    [ENTRY],
    pathex=[str(ROOT)],
    binaries=[],
    datas=DATA,
    hiddenimports=HIDDEN_IMPORTS,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    strip=False,
    upx=True,
    console=False,  # windowed app
    disable_windowed_traceback=False,
    target_arch=None,
)

a.binaries = [b for b in a.binaries if b[0] not in EXCLUDES]

pyz = PYZ(a.pure, a.zipped_data)

EXE = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Locket",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    # Icon — the .ico at the project root
    icon=str(ROOT / "icons" / "icon.ico") if (ROOT / "icons" / "icon.ico").exists() else None,
)

coll = COLLECT(
    EXE,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    name="Locket",
)
