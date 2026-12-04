"""読み（ひらがな）への変換。音声認識の「同音の誤変換」「ひらがな出力」に強くするための層。

例: 認識結果「しじまちでちゅうだん」「全校てい待ち」でも、
    キーワード「指示待ち」「前工程」と読み（しじまち / ぜんこてい）で照合できる。

pyopenjtalk-plus（MIT, オフライン辞書同梱）があれば漢字も読みに変換する。
無い・読み込めない場合は、カタカナ→ひらがな変換のみ（ひらがな部分だけ読み照合）で動く。
"""

from __future__ import annotations

import os
import re
import threading
import unicodedata

_LETTERS = {
    "a": "エー", "b": "ビー", "c": "シー", "d": "ディー", "e": "イー", "f": "エフ", "g": "ジー",
    "h": "エイチ", "i": "アイ", "j": "ジェー", "k": "ケー", "l": "エル", "m": "エム", "n": "エヌ",
    "o": "オー", "p": "ピー", "q": "キュー", "r": "アール", "s": "エス", "t": "ティー", "u": "ユー",
    "v": "ブイ", "w": "ダブリュー", "x": "エックス", "y": "ワイ", "z": "ゼット",
}
_O_ROW = set("おこそとのほもよろごぞどぼぽょ")
_U_ROW = set("うくすつぬふむゆるぐずづぶぷゅ")
_E_ROW = set("えけせてねへめれげぜでべぺ")
_SAME = str.maketrans({"を": "お", "ぢ": "じ", "づ": "ず", "ゐ": "い", "ゑ": "え"})
_KEEP_RE = re.compile(r"[^ぁ-ゖa-z0-9]")

_lock = threading.Lock()
_g2p = None
_status = "未初期化"


def init() -> str:
    """pyopenjtalk の読み込みを試みる。状態の説明文字列を返す。"""
    global _g2p, _status
    with _lock:
        if _status != "未初期化":
            return _status
        try:
            if os.environ.get("VWL_DISABLE_G2P"):
                raise ImportError("VWL_DISABLE_G2P")
            import pyopenjtalk  # noqa

            pyopenjtalk.g2p("テスト", kana=True)
            _g2p = pyopenjtalk.g2p
            _status = "漢字の読み照合: 有効"
        except Exception as e:  # noqa: 無くても動く
            _g2p = None
            _status = f"漢字の読み照合: 無効（{type(e).__name__}）。ひらがな部分のみ読み照合"
        return _status


def status() -> str:
    return _status


def available() -> bool:
    init()
    return _g2p is not None


def _kata_to_hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)


def collapse(s: str) -> str:
    """長音・表記ゆれを畳む（こう/こー/こ → こ, てい/てー/て → て）。"""
    s = s.translate(_SAME).replace("ー", "").replace("すぃ", "し").replace("ずぃ", "じ")
    out = []
    for ch in s:
        if out:
            p = out[-1]
            if ch == "う" and (p in _O_ROW or p in _U_ROW):
                continue
            if ch == "い" and p in _E_ROW:
                continue
        out.append(ch)
    return "".join(out)


def to_reading(text: str) -> str:
    """文字列を「畳んだひらがな読み」にする。"""
    init()
    s = unicodedata.normalize("NFKC", text or "").lower()
    s = "".join(_LETTERS.get(c, c) for c in s)
    if _g2p is not None:
        try:
            s = _g2p(s, kana=True)
        except Exception:
            pass
    s = _kata_to_hira(s).replace("ー", "")
    # 読みにできない文字（漢字が残った場合など）は区切り「|」にして、前後がつながって誤一致しないようにする
    s = _KEEP_RE.sub("|", s)
    s = re.sub(r"\|+", "|", s)
    return collapse(s)


# ---------------------------------------------------------------- キーワード読みのキャッシュ
# 漢字の読み照合が使えない環境でも、キーワード側の読みは事前計算した値を使えるようにする。
_cache: dict = {}
_cache_dirty = False


def load_cache(path: str):
    global _cache
    import json

    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _cache = {str(k): str(v) for k, v in data.items()}
    except (OSError, ValueError):
        _cache = {}


def save_cache(path: str) -> bool:
    """漢字の読み照合が有効なときだけ保存（無効時の不完全な読みで上書きしない）。"""
    import json

    if not available() or not _cache_dirty:
        return False
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(dict(sorted(_cache.items())), f, ensure_ascii=False, indent=0)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def keyword_reading(word: str) -> str:
    """キーワードの読み。辞書が使えれば計算してキャッシュ、使えなければキャッシュを使う。"""
    global _cache_dirty
    if available():
        r = to_reading(word)
        if _cache.get(word) != r:
            _cache[word] = r
            _cache_dirty = True
        return r
    if word in _cache:
        return _cache[word]
    return to_reading(word)
