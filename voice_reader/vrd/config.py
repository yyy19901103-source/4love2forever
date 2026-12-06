"""設定ファイル（config フォルダ）の読み書き。

Excel で編集しやすいように CSV は UTF-8(BOM付き) で保存し、Shift_JIS(cp932) でも読めるようにする。
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from dataclasses import dataclass, field

from . import paths

DEFAULT_SETTINGS = {
    "host": "127.0.0.1",
    "port": 8770,
    "open_browser": True,
    "cpu_threads": 0,  # 0 = 自動（CPUコア数。最大4）
    "max_loaded_models": 4,  # 同時にメモリに置く音声モデル（VVM）の数
    "corporate_use": True,  # True: 企業利用で事前確認が必要な声を選べなくする
    "max_sentence_chars": 120,  # これより長い文は読点で分けて読む
    "max_text_chars": 50000,
    "sample_text": "こんにちは。本日の作業内容をご説明します。落ち着いて、一つずつ進めましょう。",
}

DEFAULT_PARAMS = {
    "speed": 1.0,  # 話速 0.5〜2.0
    "pitch": 0.0,  # 音高 -0.15〜0.15
    "intonation": 1.0,  # 抑揚 0〜2
    "volume": 1.0,  # 音量 0〜2
    "pause": 1.0,  # 読点（、）の間の長さ 0〜3 倍
    "gap": 0.4,  # 文と文の間（秒）0〜3
    "pre": 0.1,  # 文頭の無音（秒）
    "post": 0.1,  # 文末の無音（秒）
}

PARAM_RANGES = {
    "speed": (0.5, 2.0),
    "pitch": (-0.15, 0.15),
    "intonation": (0.0, 2.0),
    "volume": (0.0, 2.0),
    "pause": (0.0, 3.0),
    "gap": (0.0, 5.0),
    "pre": (0.0, 1.5),
    "post": (0.0, 1.5),
}

WORD_TYPES = {
    "固有名詞": "PROPER_NOUN",
    "名詞": "COMMON_NOUN",
    "普通名詞": "COMMON_NOUN",
    "動詞": "VERB",
    "形容詞": "ADJECTIVE",
    "接尾辞": "SUFFIX",
}

# 実測（2026-12-06）: 優先度 5 では元の辞書にある語（例: 試運転）を上書きできず、7〜9 で上書きできた
DEFAULT_PRIORITY = 8

DICT_COLUMNS = ["表記", "読み", "アクセント", "品詞", "優先度", "メモ"]
REPLACE_COLUMNS = ["置換前", "置換後", "種類", "メモ"]
TERMS_COLUMNS = ["話者", "クレジット", "企業利用", "条件", "規約URL"]


class ConfigError(Exception):
    """利用者に見せる設定エラー（ファイル名・行番号つき）。"""


@dataclass
class DictWord:
    surface: str
    reading: str  # カタカナ
    accent: int  # アクセント核の位置（0 = 平板）
    word_type: str = "COMMON_NOUN"
    priority: int = 8
    memo: str = ""
    line: int = 0

    def to_row(self) -> dict:
        jp = {v: k for k, v in WORD_TYPES.items() if k != "普通名詞"}
        return {
            "表記": self.surface,
            "読み": self.reading,
            "アクセント": str(self.accent),
            "品詞": jp.get(self.word_type, "名詞"),
            "優先度": str(self.priority),
            "メモ": self.memo,
        }


@dataclass
class ReplaceRule:
    before: str
    after: str
    regex: bool = False
    memo: str = ""
    line: int = 0
    compiled: object = None

    def to_row(self) -> dict:
        return {"置換前": self.before, "置換後": self.after, "種類": "正規表現" if self.regex else "文字", "メモ": self.memo}


@dataclass
class VoiceTerms:
    speaker: str
    credit: str
    corporate: str  # "可" / "要確認"
    condition: str = ""
    url: str = ""

    @property
    def corporate_ok(self) -> bool:
        return self.corporate.strip() in ("可", "OK", "○")


@dataclass
class AppConfig:
    settings: dict
    words: list
    rules: list
    presets: list  # 初期プリセット
    my_presets: list  # 利用者が保存したプリセット
    terms: dict  # 話者名 -> VoiceTerms
    stats: dict  # style_id -> {"hz", "mora_ms", "pitch_sd"}
    config_dir: str = ""
    warnings: list = field(default_factory=list)

    def file(self, name: str) -> str:
        return os.path.join(self.config_dir, name)


# ------------------------------------------------------------------ 文字コード・CSV
def read_text_any(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp932"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ConfigError(f"{os.path.basename(path)}: 文字コードを判別できません（UTF-8 か Shift_JIS で保存してください）")


def read_csv_rows(path: str, required: list) -> list:
    """(行番号, dict) のリスト。必須列が無ければ ConfigError。"""
    name = os.path.basename(path)
    if not os.path.exists(path):
        raise ConfigError(f"{name} が見つかりません: {path}")
    text = read_text_any(path)
    reader = csv.DictReader(io.StringIO(text))
    header = [(h or "").strip() for h in (reader.fieldnames or [])]
    missing = [c for c in required if c not in header]
    if missing:
        raise ConfigError(f"{name}: 必要な列がありません: {', '.join(missing)}（1行目の見出しを確認してください）")
    rows = []
    for i, row in enumerate(reader, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
        if not any(row.values()):
            continue
        if row.get(required[0], "").startswith("#"):
            continue  # コメント行
        rows.append((i, row))
    return rows


def write_csv(path: str, columns: list, rows: list):
    """Excel で文字化けしないよう UTF-8(BOM付き)・CRLF で、一時ファイル経由で安全に保存する。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, lineterminator="\r\n", extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: r.get(c, "") for c in columns})
    try:
        os.replace(tmp, path)
    except PermissionError:
        os.remove(tmp)
        raise ConfigError(f"{os.path.basename(path)} を保存できません。Excel で開いている場合は閉じてください。")


# ------------------------------------------------------------------ カナ
_HIRA_TO_KATA = {chr(c): chr(c + 0x60) for c in range(0x3041, 0x3097)}


def to_katakana(s: str) -> str:
    return "".join(_HIRA_TO_KATA.get(ch, ch) for ch in s)


_KATA_RE = re.compile(r"^[ァ-ヴー]+$")
_SMALL = set("ァィゥェォャュョヮ")


def mora_count(kata: str) -> int:
    return sum(1 for ch in kata if ch not in _SMALL)


# ------------------------------------------------------------------ 読み辞書
def parse_word(row: dict, line: int = 0, name: str = "dictionary.csv") -> DictWord:
    where = f"{name} {line}行目" if line else name
    surface = row.get("表記", "").strip()
    reading = to_katakana(row.get("読み", "").strip().replace(" ", "").replace("　", ""))
    if not surface:
        raise ConfigError(f"{where}: 「表記」が空です")
    if not reading or not _KATA_RE.match(reading):
        raise ConfigError(f"{where}: 「読み」はカタカナかひらがなで書いてください（「{row.get('読み', '')}」）")
    acc_s = row.get("アクセント", "").strip() or "0"
    try:
        accent = int(float(acc_s))
    except ValueError:
        raise ConfigError(f"{where}: 「アクセント」は数字で書いてください（「{acc_s}」）")
    n = mora_count(reading)
    if not 0 <= accent <= n:
        raise ConfigError(f"{where}: 「アクセント」は 0〜{n}（読みの音の数）で書いてください（「{acc_s}」）")
    wt_s = row.get("品詞", "").strip() or "名詞"
    wt = WORD_TYPES.get(wt_s, wt_s if wt_s in WORD_TYPES.values() else None)
    if wt is None:
        raise ConfigError(f"{where}: 「品詞」は {'/'.join(k for k in WORD_TYPES if k != '普通名詞')} のどれかです（「{wt_s}」）")
    pr_s = row.get("優先度", "").strip() or str(DEFAULT_PRIORITY)
    try:
        pr = int(float(pr_s))
    except ValueError:
        raise ConfigError(f"{where}: 「優先度」は 0〜10 の数字で書いてください（「{pr_s}」）")
    if not 0 <= pr <= 10:
        raise ConfigError(f"{where}: 「優先度」は 0〜10 です（「{pr_s}」）")
    return DictWord(surface, reading, accent, wt, pr, row.get("メモ", "").strip(), line)


def load_words(path: str, warnings: list) -> list:
    if not os.path.exists(path):
        return []
    name = os.path.basename(path)
    words, seen = [], {}
    for line, r in read_csv_rows(path, ["表記", "読み"]):
        w = parse_word(r, line, name)
        if w.surface in seen:
            warnings.append(f"{name} {line}行目: 「{w.surface}」は {seen[w.surface]}行目にもあります（後の行を使います）")
            words = [x for x in words if x.surface != w.surface]
        seen[w.surface] = line
        words.append(w)
    return words


def save_words(path: str, words: list):
    write_csv(path, DICT_COLUMNS, [w.to_row() for w in words])


# ------------------------------------------------------------------ 置換ルール
def parse_rule(row: dict, line: int = 0, name: str = "replace.csv") -> ReplaceRule:
    where = f"{name} {line}行目" if line else name
    before = row.get("置換前", "")
    if not before:
        raise ConfigError(f"{where}: 「置換前」が空です")
    kind = (row.get("種類", "") or "文字").strip()
    if kind not in ("文字", "正規表現"):
        raise ConfigError(f"{where}: 「種類」は 文字 か 正規表現 です（「{kind}」）")
    rule = ReplaceRule(before, row.get("置換後", ""), kind == "正規表現", row.get("メモ", "").strip(), line)
    if rule.regex:
        try:
            rule.compiled = re.compile(before)
        except re.error as e:
            raise ConfigError(f"{where}: 正規表現の書き方に誤りがあります（{e}）")
    return rule


def load_rules(path: str) -> list:
    if not os.path.exists(path):
        return []
    name = os.path.basename(path)
    return [parse_rule(r, line, name) for line, r in read_csv_rows(path, ["置換前", "置換後"])]


def save_rules(path: str, rules: list):
    write_csv(path, REPLACE_COLUMNS, [r.to_row() for r in rules])


# ------------------------------------------------------------------ 声の規約
def load_terms(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    out = {}
    for _line, r in read_csv_rows(path, TERMS_COLUMNS[:3]):
        t = VoiceTerms(r["話者"], r["クレジット"] or f"VOICEVOX:{r['話者']}", r["企業利用"] or "要確認",
                       r.get("条件", ""), r.get("規約URL", ""))
        out[t.speaker] = t
    return out


def terms_for(terms: dict, speaker: str) -> VoiceTerms:
    """一覧に無い話者は「要確認」として扱う（安全側）。"""
    t = terms.get(speaker)
    if t is None:
        t = VoiceTerms(speaker, f"VOICEVOX:{speaker}", "要確認", "規約一覧に無い声です。VVM付属の README.txt を確認してください。")
    return t


# ------------------------------------------------------------------ JSON
def _load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        return json.loads(read_text_any(path))
    except json.JSONDecodeError as e:
        raise ConfigError(f"{os.path.basename(path)} の書式が誤っています（{e.lineno}行目 {e.colno}文字目）: {e.msg}")


def save_json(path: str, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def clean_params(p: dict | None, base: dict | None = None) -> dict:
    """範囲外・不正な値を丸める。"""
    out = dict(base or DEFAULT_PARAMS)
    for k, v in (p or {}).items():
        if k in PARAM_RANGES:
            try:
                x = float(v)
            except (TypeError, ValueError):
                continue
            if x != x:  # NaN
                continue
            lo, hi = PARAM_RANGES[k]
            out[k] = min(hi, max(lo, x))
    return out


def clean_preset(p: dict) -> dict | None:
    if not isinstance(p, dict) or not str(p.get("name", "")).strip():
        return None
    try:
        sid = int(p.get("style_id"))
    except (TypeError, ValueError):
        return None
    return {"name": str(p["name"]).strip()[:40], "style_id": sid, "params": clean_params(p.get("params")),
            "note": str(p.get("note", ""))[:200]}


def load_settings(path: str) -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    for k, v in _load_json(path, {}).items():
        if not k.startswith("_"):
            s[k] = v
    return s


def load_config(config_dir: str | None = None) -> AppConfig:
    d = config_dir or paths.path("config")
    warnings: list = []
    settings = load_settings(os.path.join(d, "settings.json"))
    words = load_words(os.path.join(d, "dictionary.csv"), warnings)
    rules = load_rules(os.path.join(d, "replace.csv"))
    presets = [x for x in (clean_preset(p) for p in _load_json(os.path.join(d, "presets.json"), [])) if x]
    my = [x for x in (clean_preset(p) for p in _load_json(os.path.join(d, "my_presets.json"), [])) if x]
    terms = load_terms(os.path.join(d, "voice_terms.csv"))
    stats_raw = _load_json(os.path.join(d, "voice_stats.json"), [])
    stats = {int(r["id"]): r for r in stats_raw if isinstance(r, dict) and "id" in r}
    cfg = AppConfig(settings, words, rules, presets, my, terms, stats, d, warnings)
    return cfg
