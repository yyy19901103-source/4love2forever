"""発話テキスト → （イベント種別, 区分, 作業）の判定。

方針: LLM は使わず、区分表のキーワード照合で判定する（説明可能・GPU不要・現場で辞書を育てられる）。
1. 正規化（全角半角・カタカナ→ひらがな・漢数字→算用数字・空白/句読点除去）
2. キーワード出現箇所を列挙し、長いキーワードから順に文字範囲を確保（重複カウント防止）
3. 区分ごとに確保した文字数を得点とし、1位と2位の比で信頼度を出す
4. 表記で一致しないときは「読み」（ひらがな）で照合（認識結果の同音誤変換・ひらがな出力に対応）
5. それでも無いときだけ、あいまい一致（類似度）で候補を出す（必ず要確認にする）
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher

from . import reading

_PUNCT_RE = re.compile(r"[\s、。,.，．!！?？・「」『』（）()\[\]【】〜~…‥ー－―‐-]+")
_KANJI_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_KANJI_UNITS = {"十": 10, "百": 100, "千": 1000}
_KANJI_NUM_RE = re.compile(r"[〇零一二三四五六七八九十百千]+")


def kanji_to_int(s: str):
    """「三十」→30, 「百二十五」→125, 「二〇」→20。変換できなければ None。"""
    if all(ch in _KANJI_DIGITS for ch in s):
        return int("".join(str(_KANJI_DIGITS[ch]) for ch in s))
    total, cur = 0, 0
    for ch in s:
        if ch in _KANJI_DIGITS:
            cur = _KANJI_DIGITS[ch]
        elif ch in _KANJI_UNITS:
            total += (cur or 1) * _KANJI_UNITS[ch]
            cur = 0
        else:
            return None
    return total + cur


def _kanji_num_sub(m: re.Match) -> str:
    v = kanji_to_int(m.group(0))
    return m.group(0) if v is None else str(v)


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "").lower()
    # 長音「ー」は意味を持つ（クレーン）ので、句読点除去の前に保護
    s = s.replace("ー", "\u0000")
    s = _PUNCT_RE.sub("", s)
    s = s.replace("\u0000", "ー")
    # カタカナ → ひらがな（ァ U+30A1 〜 ヶ U+30F6）
    s = "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c for c in s)
    s = _KANJI_NUM_RE.sub(_kanji_num_sub, s)
    return s


# 区分の判定に意味を持たない語（あいまい一致の対象から外す）
GENERIC_WORDS = ["作業", "ので", "から", "です", "ます", "でした", "ました", "します", "しました", "ちょっと",
                 "今から", "いまから", "えーと", "えっと", "あの", "その", "ため", "により", "によって"]


@dataclass
class Match:
    target: object  # Category / Task / イベント種別(str)
    score: float
    confidence: float
    keywords: list = field(default_factory=list)
    fuzzy: bool = False
    position: int = -1
    method: str = "表記"  # 表記 / 読み / あいまい  # 最後に一致した位置（イベントの前後関係に使う）


class KeywordIndex:
    """target -> keywords の照合器。norm で表記照合／読み照合を切り替える。"""

    def __init__(self, items, norm=normalize, min_len: int = 1, method: str = "表記", key_norm=None):
        """items: [(target, [keyword, ...]), ...]  key_norm: キーワード側の正規化（省略時 norm）"""
        self.norm = norm
        key_norm = key_norm or norm
        self.method = method
        self.entries = []  # (normalized_kw, raw_kw, target_index)
        self.targets = []
        for target, kws in items:
            ti = len(self.targets)
            self.targets.append(target)
            for k in kws:
                nk = key_norm(k)
                if nk and len(nk) >= min_len and "|" not in nk:
                    self.entries.append((nk, k, ti))
        # 長いキーワード優先
        self.entries.sort(key=lambda e: -len(e[0]))

    def _occurrences(self, text_n: str):
        occ = []
        for nk, raw, ti in self.entries:
            start = text_n.find(nk)
            while start >= 0:
                occ.append((start, start + len(nk), nk, raw, ti))
                start = text_n.find(nk, start + 1)
        # 長い順 → 先に出た順
        occ.sort(key=lambda o: (-(o[1] - o[0]), o[0]))
        return occ

    def claimed_mask(self, text_n: str) -> list:
        """キーワードに一致した文字位置（True）のマスク。text_n は self.norm 済み。"""
        claimed = [False] * len(text_n)
        for s, e, *_ in self._occurrences(text_n):
            if not any(claimed[s:e]):
                for i in range(s, e):
                    claimed[i] = True
        return claimed

    def match(self, text: str, **kw) -> list:
        return self.match_n(self.norm(text), **kw)

    def match_n(self, text_n: str, fuzzy: bool = False, fuzzy_threshold: float = 0.75,
                fuzzy_text: str | None = None) -> list:
        """得点順の Match リスト（空なら一致なし）。text_n は self.norm 済み。

        fuzzy_text: あいまい一致に使う文字列（norm 済み）。イベント語などを除いた残りを渡す。
        """
        if not text_n:
            return []
        claimed = [False] * len(text_n)
        scores: dict = {}
        kws: dict = {}
        last_pos: dict = {}
        for s, e, nk, raw, ti in self._occurrences(text_n):
            if any(claimed[s:e]):
                continue
            for i in range(s, e):
                claimed[i] = True
            scores[ti] = scores.get(ti, 0) + (e - s)
            kws.setdefault(ti, []).append(raw)
            last_pos[ti] = max(last_pos.get(ti, -1), s)
        if scores:
            ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
            best = ranked[0][1]
            second = ranked[1][1] if len(ranked) > 1 else 0
            out = []
            for ti, sc in ranked:
                other = second if ti == ranked[0][0] else best
                conf = sc / (sc + other) if other else 1.0
                out.append(Match(self.targets[ti], sc, round(conf, 3), kws[ti], False, last_pos[ti], self.method))
            return out
        if not fuzzy:
            return []
        ft = text_n if fuzzy_text is None else fuzzy_text
        if len(ft.replace("|", "")) < 2:
            return []
        return self._fuzzy(ft, fuzzy_threshold)

    def _fuzzy(self, text_n: str, threshold: float) -> list:
        best: dict = {}
        for nk, raw, ti in self.entries:
            if len(nk) < FUZZY_MIN_LEN:
                continue  # 短い語のあいまい一致は誤判定が多い（例: ふりょ〔不良〕≒ふりっ）
            L = len(nk)
            r_best = 0.0
            for w in (L - 1, L, L + 1):
                if w <= 0 or w > len(text_n):
                    continue
                for i in range(0, len(text_n) - w + 1):
                    r = SequenceMatcher(None, nk, text_n[i:i + w]).ratio()
                    if r > r_best:
                        r_best = r
            if r_best >= threshold and r_best > best.get(ti, (0, ""))[0]:
                best[ti] = (r_best, raw)
        ranked = sorted(best.items(), key=lambda x: (-x[1][0], x[0]))
        # あいまい一致は必ず要確認になるよう信頼度を半分にする
        return [Match(self.targets[ti], r, round(r * 0.5, 3), [raw], True, -1, "あいまい") for ti, (r, raw) in ranked]


def _residual(text_n: str, masks: list) -> str:
    """マスクされた（キーワード一致済みの）文字を区切り「|」に置き換えた残り。"""
    out = []
    for i, ch in enumerate(text_n):
        out.append("|" if any(m[i] for m in masks) else ch)
    return "".join(out)


@dataclass
class Classification:
    text: str
    normalized: str
    event: str  # START / PAUSE / RESUME / END / UNKNOWN
    event_keywords: list
    category: object  # Category or None
    category_confidence: float
    category_keywords: list
    category_fuzzy: bool
    task: object  # Task or None
    task_keywords: list
    candidates: list  # 上位の区分候補 [(Category, confidence)]
    reading: str = ""
    category_method: str = ""  # 表記 / 読み / あいまい

    def to_dict(self) -> dict:
        return {
            "text": self.text,
            "normalized": self.normalized,
            "reading": self.reading,
            "event": self.event,
            "event_keywords": self.event_keywords,
            "category": self.category.to_dict() if self.category else None,
            "category_confidence": self.category_confidence,
            "category_keywords": self.category_keywords,
            "category_fuzzy": self.category_fuzzy,
            "category_method": self.category_method,
            "task": self.task.to_dict() if self.task else None,
            "task_keywords": self.task_keywords,
            "candidates": [{"key": c.key, "label": c.label, "confidence": p} for c, p in self.candidates],
        }


READING_CONFIDENCE = 0.9  # 読み一致は表記一致より少し割り引く
READING_MIN_LEN = 3
FUZZY_MIN_LEN = 4       # 読みが短い語（まち・きず等）は誤一致が多いので読み照合に使わない


class Classifier:
    def __init__(self, config):
        self.config = config
        reading.init()
        cache = getattr(config, "readings_cache_path", "")
        if cache:
            reading.load_cache(cache)
        cats = [(c, c.keywords) for c in config.categories]
        tasks = [(t, t.keywords) for t in config.tasks]
        evs = [(k, v) for k, v in config.events.items()]
        self.cat_index = KeywordIndex(cats)
        self.task_index = KeywordIndex(tasks)
        self.event_index = KeywordIndex(evs)
        self.generic_index = KeywordIndex([("GENERIC", GENERIC_WORDS)])
        rd, kr = reading.to_reading, reading.keyword_reading
        self.cat_rindex = KeywordIndex(cats, rd, READING_MIN_LEN, "読み", kr)
        self.task_rindex = KeywordIndex(tasks, rd, READING_MIN_LEN, "読み", kr)
        self.event_rindex = KeywordIndex(evs, rd, READING_MIN_LEN, "読み", kr)
        self.generic_rindex = KeywordIndex([("GENERIC", GENERIC_WORDS)], rd, 2, "読み", kr)
        if cache:
            reading.save_cache(cache)  # 辞書が使える環境なら最新の読みを保存（EXE側の予備）

    @staticmethod
    def _layered(surface: list, by_reading: list) -> list:
        """表記一致を優先し、無ければ読み一致（信頼度を割り引く）。"""
        if surface:
            return surface
        for m in by_reading:
            m.confidence = round(m.confidence * READING_CONFIDENCE, 3)
        return by_reading

    def classify(self, text: str) -> Classification:
        text_n = normalize(text)
        text_r = reading.to_reading(text)

        # イベント: 複数の種別が出たら「最後に言った方」を採用（例: 中断していた作業を再開 → 再開）
        ev = self._layered(self.event_index.match_n(text_n), self.event_rindex.match_n(text_r))
        event, ev_kws = "UNKNOWN", []
        if ev:
            last = max(ev, key=lambda m: m.position)
            event, ev_kws = last.target, last.keywords

        tasks = self._layered(self.task_index.match_n(text_n), self.task_rindex.match_n(text_r))
        cats = self._layered(self.cat_index.match_n(text_n), self.cat_rindex.match_n(text_r))
        if not cats:
            # あいまい一致は、イベント語・作業名・汎用語を除いた残りの「読み」で行う
            # （「作業」が「再作業」に似ている、といった誤判定を防ぐ）
            masks = [self.event_rindex.claimed_mask(text_r), self.task_rindex.claimed_mask(text_r),
                     self.generic_rindex.claimed_mask(text_r)]
            cats = self.cat_rindex.match_n(text_r, fuzzy=True, fuzzy_text=_residual(text_r, masks))
            if not cats:
                # 読みで見つからなければ表記でも（漢字の読み照合が無効な環境向け）
                masks = [self.event_index.claimed_mask(text_n), self.task_index.claimed_mask(text_n),
                         self.generic_index.claimed_mask(text_n)]
                cats = self.cat_index.match_n(text_n, fuzzy=True, fuzzy_text=_residual(text_n, masks))
        cat = cats[0] if cats else None
        task = tasks[0] if tasks else None

        # イベント語が無い場合の推定
        if event == "UNKNOWN":
            if cat is not None and not cat.fuzzy:
                event = "PAUSE"  # 「クレーン待ち」だけでも中断とみなす
            elif task is not None:
                event = "START"  # 「B作業」だけでも作業開始とみなす

        return Classification(
            text=text,
            normalized=text_n,
            event=event,
            event_keywords=ev_kws,
            category=cat.target if cat else None,
            category_confidence=cat.confidence if cat else 0.0,
            category_keywords=cat.keywords if cat else [],
            category_fuzzy=cat.fuzzy if cat else False,
            task=task.target if task else None,
            task_keywords=task.keywords if task else [],
            candidates=[(m.target, m.confidence) for m in cats[:5]],
            reading=text_r,
            category_method=cat.method if cat else "",
        )

    def hotwords(self) -> list:
        """音声認識に渡すホットワード（区分・作業のキーワード）。"""
        out = []
        for c in self.config.categories:
            out.extend(c.keywords)
        for t in self.config.tasks:
            out.extend(t.keywords)
        seen, res = set(), []
        for k in out:
            k = unicodedata.normalize("NFKC", k).strip()
            if len(k) >= 2 and k not in seen:
                seen.add(k)
                res.append(k)
        return res
