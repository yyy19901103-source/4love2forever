"""QR 画像生成（Excel 非依存の純粋関数群）。

将来 Code128 等に差し替える場合は、このモジュールと同じ関数
（normalize_value / make_qr_png / content_hash）を持つモジュールを用意する。
"""
from __future__ import annotations

import hashlib
import io
import math
from typing import Any, Iterable

import segno
from segno.encoder import DataOverflowError

MM_TO_PT = 72.0 / 25.4  # 1mm = 2.8346pt


class QRTooLongError(ValueError):
    """値が QR の容量（または qr.max_version）を超えた。"""


def normalize_value(v: Any, strip_whitespace: bool = False) -> str:
    """Excel の Range.Value2 の値を QR に入れる文字列にする。

    - None / 空文字 -> ""（＝QR を作らない）
    - 数値は表示形式ではなく値で文字列化。Excel の有効桁(15桁)に合わせる
      12.0 -> "12", 0.1+0.2 -> "0.3"
    - bool -> "TRUE"/"FALSE"（Excel の表示に合わせる）
    - 日付は Value2 ではシリアル値（例 45995）になる。利用者マニュアルに記載。
    """
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return ""
        if v.is_integer() and abs(v) < 1e15:
            return str(int(v))
        s = "%.15g" % v
        return s
    s = str(v)
    if strip_whitespace:
        s = s.strip()
    return s


def join_values(values: Iterable[Any], separator: str, strip_whitespace: bool = False) -> str:
    """複数列の値を連結する。全列が空なら ""。"""
    parts = [normalize_value(v, strip_whitespace) for v in values]
    if all(p == "" for p in parts):
        return ""
    if len(parts) == 1:
        return parts[0]
    return separator.join(parts)


def settings_fingerprint(qr_cfg: dict) -> str:
    """QR の見た目・中身に影響する設定。変わったら全行を作り直すためハッシュに含める。"""
    return "|".join(
        str(qr_cfg.get(k))
        for k in ("error", "encoding", "border", "size_mm", "boost_error", "eci", "max_version")
    )


def content_hash(text: str, qr_cfg: dict) -> str:
    """SHA-256 先頭16桁（M5）。設定の指紋を含むので、設定変更時も再生成される。"""
    h = hashlib.sha256()
    h.update(settings_fingerprint(qr_cfg).encode("utf-8"))
    h.update(b"\x00")
    h.update(text.encode("utf-8"))
    return h.hexdigest()[:16]


def _make(text: str, qr_cfg: dict) -> "segno.QRCode":
    if text == "":
        raise ValueError("空文字から QR は作れません")
    try:
        qr = segno.make(
            text,
            error=qr_cfg["error"].lower(),
            encoding=qr_cfg["encoding"],
            eci=bool(qr_cfg.get("eci", False)),
            micro=False,
            boost_error=bool(qr_cfg.get("boost_error", False)),
        )
    except DataOverflowError as e:
        raise QRTooLongError(f"QR の容量を超えています（{len(text)}文字）") from e
    except UnicodeEncodeError as e:
        raise QRTooLongError(
            f"文字コード {qr_cfg['encoding']} で表せない文字が含まれています"
        ) from e
    max_v = qr_cfg.get("max_version")
    if max_v is not None and qr.version > max_v:
        raise QRTooLongError(
            f"QR の版数 {qr.version} が上限 {max_v} を超えています（{len(text)}文字）"
        )
    return qr


def make_qr_png(text: str, qr_cfg: dict) -> bytes:
    """text の QR を PNG バイト列で返す（純粋関数）。

    例外: QRTooLongError（容量超過・文字コード不可）、ValueError（空文字）
    """
    qr = _make(text, qr_cfg)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=int(qr_cfg["scale"]), border=int(qr_cfg["border"]))
    return buf.getvalue()


def module_size_mm(text: str, qr_cfg: dict) -> float:
    """印刷時の1モジュールの大きさ(mm)。小さすぎると読めない機種がある。"""
    qr = _make(text, qr_cfg)
    w, _ = qr.symbol_size(scale=1, border=int(qr_cfg["border"]))
    return float(qr_cfg["size_mm"]) / w
