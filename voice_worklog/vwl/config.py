"""設定ファイル（config/*.csv, settings.json）の読み込みと検証。

CSV は Excel で編集される前提:
- 文字コードは UTF-8(BOM付) / UTF-8 / Shift_JIS(cp932) のどれでも読める
- Excel が先頭の 0 を消す（"01" -> "1"）ため、数字だけのコードは 2 桁に補う
- キーワードは「|」「｜」「、」「,」のどれで区切ってもよい
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
from dataclasses import dataclass, field

from . import paths

EVENT_TYPES = {"開始": "START", "中断": "PAUSE", "再開": "RESUME", "終了": "END"}

DEFAULT_SETTINGS = {
    "host": "127.0.0.1",
    "port": 8765,
    "open_browser": True,
    "num_threads": 2,
    "decoding_method": "modified_beam_search",
    "hotwords_score": 1.5,
    "min_confidence": 0.6,
    "min_audio_rms": 0.002,
    "min_audio_sec": 0.4,
    "max_audio_sec": 30,
    "output_dir": "output",
    "save_audio": False,
    "ptt_key": "Space",
    "work_category": {
        "major_code": "01",
        "major_name": "作業時間",
        "middle_code": "01",
        "middle_name": "正味作業",
        "minor_code": "0A",
        "minor_name": "作業",
    },
    "unclassified_category": {
        "major_code": "05",
        "major_name": "ロス時間",
        "middle_code": "99",
        "middle_name": "未分類",
        "minor_code": "99",
        "minor_name": "要確認",
    },
}


class ConfigError(Exception):
    """設定ファイルの誤り（ファイル名と行番号付きで利用者に見せる）。"""


@dataclass(frozen=True)
class Category:
    major_code: str
    major_name: str
    middle_code: str
    middle_name: str
    minor_code: str
    minor_name: str
    keywords: tuple = ()

    @property
    def key(self) -> str:
        return f"{self.major_code}-{self.middle_code}-{self.minor_code}"

    @property
    def label(self) -> str:
        return (
            f"{self.major_code}.{self.major_name}/"
            f"{self.middle_code}：{self.middle_name}/"
            f"{self.minor_code}：{self.minor_name}"
        )

    def to_dict(self) -> dict:
        return {
            "key": self.key,
            "label": self.label,
            "major_code": self.major_code,
            "major_name": self.major_name,
            "middle_code": self.middle_code,
            "middle_name": self.middle_name,
            "minor_code": self.minor_code,
            "minor_name": self.minor_name,
            "keywords": list(self.keywords),
        }


@dataclass(frozen=True)
class Task:
    code: str
    name: str
    keywords: tuple = ()

    def to_dict(self) -> dict:
        return {"code": self.code, "name": self.name, "keywords": list(self.keywords)}


@dataclass
class AppConfig:
    settings: dict
    categories: list
    tasks: list
    events: dict  # "START" -> [keywords]
    warnings: list = field(default_factory=list)
    config_dir: str = ""

    @property
    def readings_cache_path(self) -> str:
        return os.path.join(self.config_dir, "readings_cache.json")

    @property
    def work_category(self) -> Category:
        return category_from_dict(self.settings["work_category"])

    @property
    def unclassified_category(self) -> Category:
        return category_from_dict(self.settings["unclassified_category"])

    def category_by_key(self, key: str):
        for c in self.categories:
            if c.key == key:
                return c
        if key == self.unclassified_category.key:
            return self.unclassified_category
        if key == self.work_category.key:
            return self.work_category
        return None

    def task_by_code(self, code: str):
        for t in self.tasks:
            if t.code == code:
                return t
        return None


def category_from_dict(d: dict) -> Category:
    return Category(
        fix_code(d["major_code"]),
        d["major_name"],
        fix_code(d["middle_code"]),
        d["middle_name"],
        fix_code(d["minor_code"]),
        d["minor_name"],
        tuple(d.get("keywords", ())),
    )


def fix_code(code) -> str:
    """Excel で "01" が "1" になった場合などを 2 桁に戻す。"""
    s = str(code).strip()
    if re.fullmatch(r"\d", s):
        return "0" + s
    return s


_SPLIT_RE = re.compile(r"[|｜、,，;；/／\n]+")


def split_keywords(s: str) -> tuple:
    out = []
    for k in _SPLIT_RE.split(s or ""):
        k = k.strip()
        if k and k not in out:
            out.append(k)
    return tuple(out)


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
    """(行番号, dict) のリストを返す。必須列が無ければ ConfigError。"""
    name = os.path.basename(path)
    if not os.path.exists(path):
        raise ConfigError(f"{name} が見つかりません: {path}")
    text = read_text_any(path)
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip() for h in (reader.fieldnames or [])]
    missing = [c for c in required if c not in header]
    if missing:
        raise ConfigError(f"{name}: 必要な列がありません: {', '.join(missing)}（1行目の見出しを確認してください）")
    rows = []
    for i, row in enumerate(reader, start=2):
        row = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k is not None}
        if not any(row.values()):
            continue  # 空行
        if row.get(required[0], "").startswith("#"):
            continue  # コメント行
        rows.append((i, row))
    return rows


def load_categories(path: str, warnings: list) -> list:
    cols = ["大区分コード", "大区分名", "中区分コード", "中区分名", "小区分コード", "小区分名", "キーワード"]
    name = os.path.basename(path)
    cats, seen = [], {}
    for line, r in read_csv_rows(path, cols):
        for c in cols[:6]:
            if not r[c]:
                raise ConfigError(f"{name} {line}行目: 「{c}」が空です")
        cat = Category(
            fix_code(r["大区分コード"]),
            r["大区分名"],
            fix_code(r["中区分コード"]),
            r["中区分名"],
            fix_code(r["小区分コード"]),
            r["小区分名"],
            split_keywords(r["キーワード"]),
        )
        if cat.key in seen:
            raise ConfigError(f"{name} {line}行目: 区分コード {cat.key} が {seen[cat.key]}行目と重複しています")
        seen[cat.key] = line
        if not cat.keywords:
            warnings.append(f"{name} {line}行目: {cat.label} にキーワードがありません（音声では選ばれません）")
        cats.append(cat)
    if not cats:
        raise ConfigError(f"{name}: 区分が1件もありません")
    return cats


def load_tasks(path: str, warnings: list) -> list:
    cols = ["作業コード", "作業名", "キーワード"]
    name = os.path.basename(path)
    tasks, seen = [], {}
    for line, r in read_csv_rows(path, cols):
        if not r["作業コード"] or not r["作業名"]:
            raise ConfigError(f"{name} {line}行目: 作業コード・作業名は必須です")
        code = fix_code(r["作業コード"])
        if code in seen:
            raise ConfigError(f"{name} {line}行目: 作業コード {code} が {seen[code]}行目と重複しています")
        seen[code] = line
        kws = split_keywords(r["キーワード"])
        if r["作業名"] not in kws:
            kws = kws + (r["作業名"],)
        tasks.append(Task(code, r["作業名"], kws))
    if not tasks:
        raise ConfigError(f"{name}: 作業が1件もありません")
    return tasks


def load_events(path: str) -> dict:
    cols = ["種別", "キーワード"]
    name = os.path.basename(path)
    events = {v: [] for v in EVENT_TYPES.values()}
    for line, r in read_csv_rows(path, cols):
        kind = EVENT_TYPES.get(r["種別"])
        if kind is None:
            raise ConfigError(f"{name} {line}行目: 種別は 開始/中断/再開/終了 のどれかにしてください（「{r['種別']}」）")
        for k in split_keywords(r["キーワード"]):
            if k not in events[kind]:
                events[kind].append(k)
    for jp, kind in EVENT_TYPES.items():
        if not events[kind]:
            raise ConfigError(f"{name}: 「{jp}」のキーワードがありません")
    return events


def load_settings(path: str) -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    if os.path.exists(path):
        try:
            user = json.loads(read_text_any(path))
        except json.JSONDecodeError as e:
            raise ConfigError(f"settings.json の書式が誤っています（{e.lineno}行目 {e.colno}文字目）: {e.msg}")
        for k, v in user.items():
            if k.startswith("_"):
                continue  # コメント用キー
            if isinstance(v, dict) and isinstance(s.get(k), dict):
                s[k].update(v)
            else:
                s[k] = v
    return s


def load_config(config_dir: str | None = None) -> AppConfig:
    d = config_dir or paths.path("config")
    warnings: list = []
    settings = load_settings(os.path.join(d, "settings.json"))
    cats = load_categories(os.path.join(d, "categories.csv"), warnings)
    tasks = load_tasks(os.path.join(d, "tasks.csv"), warnings)
    events = load_events(os.path.join(d, "events.csv"))
    cfg = AppConfig(settings, cats, tasks, events, warnings)
    cfg.config_dir = d
    keys = {c.key for c in cats}
    for special in (cfg.work_category, cfg.unclassified_category):
        if special.key in keys:
            raise ConfigError(f"settings.json の区分 {special.key} が categories.csv と重複しています")
    return cfg
