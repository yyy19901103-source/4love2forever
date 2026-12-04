"""P1: qrgen の単体テスト（英数字・日本語・空・最大長超過・数値）。"""
import copy

import pytest

from qrsync import qrgen
from qrsync.config import DEFAULT_CONFIG

QR = DEFAULT_CONFIG["qr"]

try:
    import zxingcpp  # 開発時のみ（S3 自己検証）。EXE には含めない
    from PIL import Image
except ImportError:  # pragma: no cover
    zxingcpp = None


def decode(png: bytes) -> list[str]:
    import io
    img = Image.open(io.BytesIO(png))
    return [r.text for r in zxingcpp.read_barcodes(img)]


@pytest.mark.parametrize("text", ["ABC123", "12345", "abc-xyz_01", "回転体工作課 票番123", "ﾊﾝｶｸｶﾅ", "a\tb\tc"])
def test_png_generated(text):
    png = qrgen.make_qr_png(text, QR)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(png) > 100


@pytest.mark.skipif(zxingcpp is None, reason="zxing-cpp 未導入")
@pytest.mark.parametrize("encoding", ["utf-8", "shift_jis"])
@pytest.mark.parametrize("text", ["ABC123", "12345", "回転体工作課 票番123", "漢字のみ", "a\tb\tc"])
def test_decode_roundtrip(text, encoding):
    """S3: 生成した QR を読み取り、内容が一致することを確認。"""
    cfg = dict(QR, encoding=encoding)
    assert decode(qrgen.make_qr_png(text, cfg)) == [text]


def test_empty_raises():
    with pytest.raises(ValueError):
        qrgen.make_qr_png("", QR)


def test_too_long():
    with pytest.raises(qrgen.QRTooLongError):
        qrgen.make_qr_png("A" * 5000, QR)


def test_max_version():
    cfg = dict(QR, max_version=2)
    qrgen.make_qr_png("ABC123", cfg)
    with pytest.raises(qrgen.QRTooLongError):
        qrgen.make_qr_png("X" * 200, cfg)


def test_unencodable_in_sjis():
    cfg = dict(QR, encoding="shift_jis")
    with pytest.raises(qrgen.QRTooLongError):
        qrgen.make_qr_png("絵文字😀", cfg)


@pytest.mark.parametrize("v, s", [
    (None, ""), ("", ""), (12.0, "12"), (12, "12"), (12.5, "12.5"), (0.1 + 0.2, "0.3"),
    (-3.0, "-3"), (1234567890123.0, "1234567890123"), (True, "TRUE"), (False, "FALSE"),
    (" A1 ", " A1 "), (float("nan"), ""),
])
def test_normalize(v, s):
    assert qrgen.normalize_value(v) == s


def test_normalize_strip():
    assert qrgen.normalize_value(" A1 ", strip_whitespace=True) == "A1"
    assert qrgen.normalize_value("   ", strip_whitespace=True) == ""


def test_join():
    assert qrgen.join_values(["A", 1.0, None], "\t") == "A\t1\t"
    assert qrgen.join_values([None, ""], "\t") == ""
    assert qrgen.join_values([5.0], "\t") == "5"


def test_hash_depends_on_text_and_settings():
    h1 = qrgen.content_hash("ABC", QR)
    assert len(h1) == 16 and h1 == qrgen.content_hash("ABC", copy.deepcopy(QR))
    assert h1 != qrgen.content_hash("ABD", QR)
    assert h1 != qrgen.content_hash("ABC", dict(QR, error="H"))
    assert h1 != qrgen.content_hash("ABC", dict(QR, size_mm=20))
    assert h1 == qrgen.content_hash("ABC", dict(QR, scale=5))  # 解像度だけなら作り直さない


def test_deterministic():
    assert qrgen.make_qr_png("ABC123", QR) == qrgen.make_qr_png("ABC123", QR)


def test_module_size():
    # ABC123 は版1(21モジュール)+余白4×2=29 → 15/29 = 0.517mm
    assert qrgen.module_size_mm("ABC123", QR) == pytest.approx(15 / 29)
