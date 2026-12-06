"""声の一覧（話者・スタイル）に、利用規約の情報と声の高さ・速さの実測値を付ける。"""

from __future__ import annotations

from .config import terms_for

WHISPER_HZ = 20.0  # これ未満は「ささやき（声帯を使わない）」


def describe_style(st: dict) -> str:
    hz = st.get("hz")
    if hz is None:
        return ""
    if hz < WHISPER_HZ:
        return "ささやき声"
    if hz >= 330:
        h = "とても高い"
    elif hz >= 280:
        h = "高め"
    elif hz >= 220:
        h = "ふつう〜やや低め（女性）"
    elif hz >= 170:
        h = "低め"
    else:
        h = "低い"
    ms = st.get("mora_ms") or 0
    sp = "ゆっくり" if ms >= 150 else ("はやめ" if ms and ms < 115 else "")
    return h + ("・" + sp if sp else "")


def build_catalog(speakers: list, terms: dict, stats: dict, corporate_use: bool) -> list:
    out = []
    for sp in speakers:
        t = terms_for(terms, sp["name"])
        styles = []
        for s in sp["styles"]:
            st = stats.get(int(s["id"]), {})
            styles.append({
                "id": int(s["id"]),
                "name": s["name"],
                "hz": st.get("hz"),
                "mora_ms": st.get("mora_ms"),
                "desc": describe_style(st),
            })
        usable = t.corporate_ok or not corporate_use
        out.append({
            "name": sp["name"],
            "credit": t.credit,
            "corporate": t.corporate,
            "condition": t.condition,
            "url": t.url,
            "usable": usable,
            "styles": styles,
        })
    return out


def style_index(catalog: list) -> dict:
    """style_id -> (話者, スタイル)"""
    out = {}
    for sp in catalog:
        for st in sp["styles"]:
            out[st["id"]] = (sp, st)
    return out
