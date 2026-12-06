"""文章の前処理: 文への分割・置換ルール・読み記号（AquesTalk 風）の整形。"""

from __future__ import annotations

import re
import unicodedata

from .config import to_katakana

_END = "。．！？!?♪"
_CLOSE = "」』）)】〕〉》\"'”’"
_SPEAKABLE = re.compile(r"[0-9A-Za-zぁ-ゖァ-ヺ一-鿿㐀-䶿々〆ヵヶ０-９Ａ-Ｚａ-ｚ]")


def apply_rules(text: str, rules: list) -> str:
    for r in rules:
        if r.regex and r.compiled is not None:
            text = r.compiled.sub(r.after, text)
        else:
            text = text.replace(r.before, r.after)
    return text


def speakable(text: str) -> bool:
    """読み上げる文字（かな・漢字・英数字）を含むか。記号だけの行は無音にする。"""
    return bool(_SPEAKABLE.search(text))


def _split_long(s: str, max_len: int) -> list:
    """長い文を読点（、，,）の位置で max_len 以下に分ける。読点が無ければそのまま。"""
    if len(s) <= max_len:
        return [s]
    out, cur = [], ""
    for part in re.split(r"(?<=[、，,])", s):
        if cur and len(cur) + len(part) > max_len:
            out.append(cur)
            cur = part
        else:
            cur += part
    if cur:
        out.append(cur)
    return out


def split_sentences(text: str, max_len: int = 120) -> list:
    """文章を文に分ける。

    戻り値: [{"text": 文, "para_end": 段落の終わりか}]
    - 「。！？」と改行で区切る。閉じかっこは前の文に付ける
    - 空行は段落の区切り（間を長めに取る）
    """
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    out = []
    for para in re.split(r"\n\s*\n", text):
        sentences = []
        for line in para.split("\n"):
            line = line.strip()
            if not line:
                continue
            buf = ""
            i = 0
            while i < len(line):
                ch = line[i]
                buf += ch
                i += 1
                if ch in _END:
                    while i < len(line) and (line[i] in _END or line[i] in _CLOSE):
                        buf += line[i]
                        i += 1
                    if buf.strip():
                        sentences.append(buf.strip())
                    buf = ""
            if buf.strip():
                sentences.append(buf.strip())
        parts = []
        for s in sentences:
            parts.extend(_split_long(s, max_len))
        for j, s in enumerate(parts):
            out.append({"text": s, "para_end": j == len(parts) - 1})
    return out


# ------------------------------------------------------------------ 読み記号
_VOWEL_OF = {}
for _v, _row in {
    "ア": "アカサタナハマヤラワガザダバパァャヮ",
    "イ": "イキシチニヒミリギジヂビピィ",
    "ウ": "ウクスツヌフムユルグズヅブプゥュヴ",
    "エ": "エケセテネヘメレゲゼデベペェ",
    "オ": "オコソトノホモヨロヲゴゾドボポォョ",
}.items():
    for _c in _row:
        _VOWEL_OF[_c] = _v


def normalize_kana(kana: str) -> str:
    """利用者が書いた読み記号を VOICEVOX が読める形に整える。

    - ひらがな → カタカナ、全角／半角の記号をそろえる
    - 長音「ー」→ 直前の母音（例: キョー → キョオ）。VOICEVOX の読み記号は「ー」を受け付けないため
    - 句点・？以外の文末記号は除く
    """
    s = unicodedata.normalize("NFKC", kana).strip()
    s = to_katakana(s)
    s = s.replace("’", "'").replace("‘", "'").replace("`", "'").replace("?", "？").replace(",", "、")
    s = s.replace("。", "").replace("．", "").replace(" ", "").replace("・", "/")
    out = []
    for ch in s:
        if ch in "ー〜～":
            # アクセント記号「'」と無声化記号「_」は飛ばして、直前の音を探す
            prev = next((c for c in reversed(out) if c in _VOWEL_OF or c in "ンッ/、？"), None)
            if prev is None or prev not in _VOWEL_OF:
                continue  # 「ンー」「ッー」や句の先頭の「ー」は伸ばす母音が無いので無視
            out.append(_VOWEL_OF[prev])
        else:
            out.append(ch)
    return "".join(out)
