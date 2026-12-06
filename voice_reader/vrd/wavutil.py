"""WAV（16bit・モノラル）の結合と無音の作成。標準ライブラリのみ。"""

from __future__ import annotations

import io
import wave


def make_wav(pcm: bytes, rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(pcm)
    return buf.getvalue()


def read_wav(data: bytes) -> tuple:
    """(pcm, rate)。16bit モノラル以外はエラー。"""
    with wave.open(io.BytesIO(data), "rb") as w:
        if w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("16bit モノラルの WAV ではありません")
        return w.readframes(w.getnframes()), w.getframerate()


def concat(wavs: list, gaps: list | None = None, rate: int | None = None) -> bytes:
    """WAV を順につなぐ。gaps[i] は i 番目の後に入れる無音（秒）。"""
    pcm = bytearray()
    r = rate
    for i, data in enumerate(wavs):
        p, rr = read_wav(data)
        if r is None:
            r = rr
        elif rr != r:
            raise ValueError("サンプリング周波数が異なる WAV はつなげません")
        pcm += p
        g = gaps[i] if gaps and i < len(gaps) else 0
        if g and g > 0:
            pcm += b"\x00\x00" * int(g * r)
    return make_wav(bytes(pcm), r or 24000)


def duration(data: bytes) -> float:
    p, r = read_wav(data)
    return len(p) / 2 / r
