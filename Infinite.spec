# -*- mode: python ; coding: utf-8 -*-
"""Pacote completo do Infinite: painel, hub, voz, CLI, config e PWA."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "config"), "config"),
    (str(ROOT / "web"), "web"),
    (str(ROOT / "README.md"), "."),
    (str(ROOT / "installer" / "LICENSE.txt"), "."),
    (str(ROOT / "src" / "mapi" / "desktop_app" / "styles"), "mapi/desktop_app/styles"),
    (str(ROOT / "src" / "mapi" / "desktop_app" / "styles"), "styles"),
    (str(ROOT / "installer" / "infinite.ico"), "."),
]
binaries = []
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    "fastapi",
    "starlette",
    "pydantic",
    "anyio",
    "h11",
    "httpx",
    "httpcore",
    "qrcode",
    "qrcode.image.pil",
    "PIL",
    "PIL.Image",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "PySide6.QtNetwork",
    "comtypes",
    "pyttsx3",
    "pyttsx3.drivers",
    "pyttsx3.drivers.sapi5",
    "sounddevice",
    "numpy",
    "sympy",
    "pint",
    "psutil",
    "cryptography",
    "websockets",
    "certifi",
    "mapi.packaged",
    "mapi.cli",
    "mapi.desktop_app.main",
]


def _keep_mapi(name: str) -> bool:
    return name not in {"mapi.lm.model", "mapi.lm.train"}


for package in ("mapi", "uvicorn", "fastapi", "starlette", "qrcode", "pyttsx3"):
    try:
        extra = collect_submodules(package, filter=_keep_mapi if package == "mapi" else None)
        hiddenimports.extend(extra)
    except Exception:
        pass

for package in ("uvicorn", "sounddevice", "certifi", "pyttsx3"):
    try:
        collected_datas, collected_binaries, collected_hidden = collect_all(package)
        datas.extend(collected_datas)
        binaries.extend(collected_binaries)
        hiddenimports.extend(collected_hidden)
    except Exception:
        pass

hiddenimports = sorted(set(hiddenimports))

excludes = [
    "tkinter",
    "matplotlib",
    "IPython",
    "notebook",
    "pytest",
    "torch",
    "torchvision",
    "torchaudio",
    "torchgen",
    "diffusers",
    "transformers",
    "accelerate",
    "faster_whisper",
    "ctranslate2",
    "cv2",
    "scipy",
    "pandas",
    "numba",
    "triton",
    "onnxruntime",
]

icon = str(ROOT / "installer" / "infinite.ico")
version = str(ROOT / "installer" / "file_version_info.txt")
runtime_hook = str(ROOT / "installer" / "pyi_rth_infinite.py")

a = Analysis(
    [str(ROOT / "src" / "mapi" / "packaged.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[runtime_hook],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Infinite",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=version,
)

exe_cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="InfiniteCMD",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=icon,
    version=version,
)

coll = COLLECT(
    exe,
    exe_cli,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="Infinite",
)
