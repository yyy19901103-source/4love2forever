# -*- mode: python ; coding: utf-8 -*-
# PyInstaller spec: onedir, UPX disabled (reduces antivirus false positives).
# Usage: run build.bat (or: pyinstaller --noconfirm --clean qrsync.spec)
# Keep this file ASCII-only (Japanese Windows code page issues).

block_cipher = None

a = Analysis(
    ["run_qrsync.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=["win32timezone"],
    hookspath=[],
    runtime_hooks=[],
    # Exclude dev-only / large unused packages. Network-related stdlib modules are
    # NOT excluded (other stdlib modules reference them); no-network is enforced in code.
    excludes=["pytest", "PIL", "zxingcpp", "numpy", "IPython", "matplotlib"],
    noarchive=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,   # onedir
    name="qrsync",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # GUI app; CLI results go to logs/ and the exit code
    disable_windowed_traceback=False,
    version=None,
    icon=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="qrsync",
)
