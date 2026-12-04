"""config.json の読込・既定値マージ・検証。

方針：仕様書で未確定の項目はすべてここに設定項目として置き、既定値を持たせる。
"""
from __future__ import annotations

import copy
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

APP_NAME = "QRSync"
APP_VERSION = "1.0.0"

DEFAULT_CONFIG: dict[str, Any] = {
    # Q1: 対象ブック名（部分一致）・シート名。空なら GUI で選択／アクティブシート
    "workbook_name_contains": "",
    "sheet_name": "",
    # Q6: QR の元になる列（複数指定時は join_separator で連結）
    "source_columns": ["C"],
    "join_separator": "\t",
    # R1: QR を置く列
    "target_column": "L",
    # Q2: データ開始行
    "start_row": 2,
    "poll_interval_sec": 1.0,
    "qr": {
        "error": "M",          # L / M / Q / H
        "encoding": "utf-8",   # utf-8 / shift_jis（Q4）
        "border": 4,           # クワイエットゾーン（モジュール数）
        "scale": 10,           # 1モジュールのピクセル数
        "size_mm": 15,         # Q5: 貼付サイズ（mm角）
        "boost_error": False,  # True: 同じ版数で入る範囲で誤り訂正レベルを自動で上げる
        "eci": False,          # True: ECI ヘッダを付ける（非対応リーダーあり）
        "max_version": None,   # 例 10。超える値はエラー扱い（None=規格上限40）
    },
    "margin_pt": 2.0,
    "auto_row_height": True,
    "strip_whitespace": False,
    "log_cell_values": False,
    "backup_before_batch_save": True,
    # COM 再試行（Excel がセル編集中・ダイアログ表示中のとき）
    "com_retries": 10,
    "com_retry_wait_sec": 0.5,
    # 自動保存ON（共同編集の可能性）のブックで警告のみ出すか、処理を止めるか
    "block_autosave_workbook": False,
}

_COL_RE = re.compile(r"^[A-Z]{1,3}$")
_ERROR_LEVELS = {"L", "M", "Q", "H"}
_ENCODINGS = {"utf-8", "shift_jis"}


class ConfigError(ValueError):
    """config.json の内容が不正。"""


def app_base_dir() -> Path:
    """EXE（またはソース実行時は qrsync/ フォルダ）の場所。config.json と logs/ の基準。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    # src/qrsync/config.py -> qrsync/
    return Path(__file__).resolve().parents[2]


def column_to_index(col: str) -> int:
    """'A'->1, 'L'->12, 'AA'->27"""
    col = col.upper()
    if not _COL_RE.match(col):
        raise ConfigError(f"列名が不正です: {col!r}")
    n = 0
    for ch in col:
        n = n * 26 + (ord(ch) - 64)
    if n > 16384:  # Excel の最大列 XFD
        raise ConfigError(f"列名が範囲外です: {col!r}")
    return n


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if k.startswith("_"):  # "_comment" などは無視
            continue
        if k not in out:
            raise ConfigError(f"未知の設定項目です: {k!r}")
        if isinstance(out[k], dict):
            if not isinstance(v, dict):
                raise ConfigError(f"{k!r} はオブジェクトで指定してください")
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def validate(cfg: dict) -> dict:
    """検証し、正規化した設定を返す（列名は大文字化）。"""
    cfg = copy.deepcopy(cfg)
    cols = cfg["source_columns"]
    if isinstance(cols, str):
        cols = [cols]
    if not cols or not all(isinstance(c, str) for c in cols):
        raise ConfigError("source_columns は列名の配列で指定してください（例 [\"C\"]）")
    cfg["source_columns"] = [c.strip().upper() for c in cols]
    for c in cfg["source_columns"]:
        column_to_index(c)
    cfg["target_column"] = str(cfg["target_column"]).strip().upper()
    column_to_index(cfg["target_column"])
    if cfg["target_column"] in cfg["source_columns"]:
        raise ConfigError("監視する列とQRを入れる列が同じです（target_column と source_columns の重複）")

    if not isinstance(cfg["start_row"], int) or not (1 <= cfg["start_row"] <= 1_048_576):
        raise ConfigError("start_row は 1 以上の整数で指定してください")
    if not isinstance(cfg["poll_interval_sec"], (int, float)) or cfg["poll_interval_sec"] < 0.2:
        raise ConfigError("poll_interval_sec は 0.2 以上で指定してください")
    if not isinstance(cfg["join_separator"], str):
        raise ConfigError("join_separator は文字列で指定してください")

    q = cfg["qr"]
    q["error"] = str(q["error"]).upper()
    if q["error"] not in _ERROR_LEVELS:
        raise ConfigError("qr.error は L/M/Q/H のいずれかです")
    q["encoding"] = str(q["encoding"]).lower().replace("-", "_").replace("utf_8", "utf-8")
    if q["encoding"] in ("sjis", "cp932", "shift_jis"):
        q["encoding"] = "shift_jis"
    if q["encoding"] not in _ENCODINGS:
        raise ConfigError("qr.encoding は utf-8 / shift_jis のいずれかです")
    if not isinstance(q["border"], int) or not (0 <= q["border"] <= 20):
        raise ConfigError("qr.border は 0〜20 の整数です（規格推奨 4）")
    if not isinstance(q["scale"], int) or not (1 <= q["scale"] <= 50):
        raise ConfigError("qr.scale は 1〜50 の整数です")
    if not isinstance(q["size_mm"], (int, float)) or not (3 <= q["size_mm"] <= 200):
        raise ConfigError("qr.size_mm は 3〜200 の数値です")
    if q["max_version"] is not None and (
        not isinstance(q["max_version"], int) or not (1 <= q["max_version"] <= 40)
    ):
        raise ConfigError("qr.max_version は 1〜40 の整数か null です")

    if not isinstance(cfg["margin_pt"], (int, float)) or cfg["margin_pt"] < 0:
        raise ConfigError("margin_pt は 0 以上の数値です")
    if not isinstance(cfg["com_retries"], int) or cfg["com_retries"] < 0:
        raise ConfigError("com_retries は 0 以上の整数です")
    if not isinstance(cfg["com_retry_wait_sec"], (int, float)) or cfg["com_retry_wait_sec"] < 0:
        raise ConfigError("com_retry_wait_sec は 0 以上の数値です")
    for k in ("auto_row_height", "strip_whitespace", "log_cell_values",
              "backup_before_batch_save", "block_autosave_workbook"):
        if not isinstance(cfg[k], bool):
            raise ConfigError(f"{k} は true / false で指定してください")
    for k in ("boost_error", "eci"):
        if not isinstance(q[k], bool):
            raise ConfigError(f"qr.{k} は true / false で指定してください")
    return cfg


def load_config(path: str | os.PathLike | None = None) -> dict:
    """config.json を読み、既定値とマージして検証する。ファイルが無ければ既定値。"""
    p = Path(path) if path else app_base_dir() / "config.json"
    if not p.exists():
        return validate(DEFAULT_CONFIG)
    try:
        with open(p, encoding="utf-8-sig") as f:
            user = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"{p} の JSON 形式が不正です（{e.lineno}行目）: {e.msg}") from e
    if not isinstance(user, dict):
        raise ConfigError(f"{p} の最上位はオブジェクトにしてください")
    return validate(_deep_merge(DEFAULT_CONFIG, user))


def parse_columns(text: str) -> list[str]:
    """画面入力の列指定を配列にする。全角・小文字・区切り（, 、 + 空白）を許容。

    "C" -> ["C"], "ｃ，ｄ" -> ["C", "D"], "C+D E" -> ["C", "D", "E"]
    """
    import unicodedata

    t = unicodedata.normalize("NFKC", text or "").upper()
    for sep in ("、", "+", ";", " ", "\t"):
        t = t.replace(sep, ",")
    cols = [c.strip() for c in t.split(",") if c.strip()]
    if not cols:
        raise ConfigError("列を入力してください（例: C　複数なら C,D,E）")
    for c in cols:
        column_to_index(c)
    if len(set(cols)) != len(cols):
        raise ConfigError("同じ列が2回指定されています")
    return cols


def apply_layout(cfg: dict, source_text: str, target_text: str, start_row_text: str) -> dict:
    """画面で入力した「元の列・QR列・開始行」を反映した新しい設定を返す（検証済み）。"""
    import unicodedata

    new = copy.deepcopy(cfg)
    new["source_columns"] = parse_columns(source_text)
    tgt = parse_columns(target_text)
    if len(tgt) != 1:
        raise ConfigError("QR列は1列だけ指定してください（例: L）")
    new["target_column"] = tgt[0]
    s = unicodedata.normalize("NFKC", str(start_row_text)).strip()
    if not s.isdigit():
        raise ConfigError("開始行は数字で入力してください（例: 2）")
    new["start_row"] = int(s)
    return validate(new)


def save_config(cfg: dict, path: str | os.PathLike | None = None) -> Path:
    """設定を config.json に書く（UTF-8・日本語のまま・整形）。"""
    p = Path(path) if path else app_base_dir() / "config.json"
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, p)  # 書き込み途中で壊れないよう一時ファイル経由
    return p
