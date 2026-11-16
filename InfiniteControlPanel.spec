# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['src/mapi/desktop_main.py'],
    pathex=['src'],
    binaries=[],
    datas=[('qt.conf', '.'), ('src/mapi/desktop_app/styles', 'src/mapi/desktop_app/styles'), ('config', 'config'), ('README.md', '.')],
    hiddenimports=['httpx', 'PySide6.QtCore', 'PySide6.QtWidgets', 'PySide6.QtGui', 'PySide6.QtSvg'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='InfiniteControlPanel',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='InfiniteControlPanel',
)
