# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 設定（onedir 形式・UPX 無効：ウイルス対策ソフトの誤検知を減らすため）
# 使い方: build.bat を実行（直接なら: pyinstaller --noconfirm --clean qrsync.spec）

block_cipher = None

a = Analysis(
    ["run_qrsync.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=["win32timezone"],
    hookspath=[],
    runtime_hooks=[],
    # 開発時だけ使うもの・不要な大物を除外（ネットワーク関連の標準ライブラリは
    # 他の標準モジュールが内部で参照するため除外しない。通信しないことはコードで担保）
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
    console=False,           # 画面アプリ（CLI の結果は logs/ と終了コード）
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
