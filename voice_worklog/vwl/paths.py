"""実行場所（EXE / Python）に依存しないパス解決。"""

from __future__ import annotations

import os
import sys


def base_dir() -> str:
    """config/ web/ models/ output/ が置かれるフォルダ。

    - EXE 実行時: VoiceWorkLog.exe と同じフォルダ
    - Python 実行時: app.py のあるフォルダ（voice_worklog/）
    環境変数 VWL_BASE_DIR で上書き可能（テスト用）。
    """
    env = os.environ.get("VWL_BASE_DIR")
    if env:
        return os.path.abspath(env)
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def path(*parts: str) -> str:
    return os.path.join(base_dir(), *parts)
