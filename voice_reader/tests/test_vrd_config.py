import json
import os

import pytest
from vrd_testutil import CONFIG_DIR, copy_config

from vrd.config import (ConfigError, clean_params, clean_preset, load_config, load_words, mora_count, parse_rule,
                        parse_word, save_rules, save_words, terms_for, to_katakana)


def test_load_default_config():
    cfg = load_config(CONFIG_DIR)
    assert cfg.words and cfg.rules and cfg.presets
    assert cfg.warnings == []
    assert len(cfg.stats) >= 130
    assert cfg.terms["ずんだもん"].corporate_ok
    assert not cfg.terms["No.7"].corporate_ok
    # 初期プリセットの声は、企業利用「可」の声だけ
    by_id = {int(r["id"]): r["speaker"] for r in json.load(open(os.path.join(CONFIG_DIR, "voice_stats.json"), encoding="utf-8"))}
    for p in cfg.presets:
        assert terms_for(cfg.terms, by_id[p["style_id"]]).corporate_ok, p["name"]


def test_unknown_speaker_is_restricted():
    t = terms_for({}, "知らない人")
    assert not t.corporate_ok and t.credit == "VOICEVOX:知らない人"


def test_kana_helpers():
    assert to_katakana("きゃりー") == "キャリー"
    assert mora_count("キャリー") == 3
    assert mora_count("ミツビシジューコー") == 8


def test_parse_word_ok_and_errors():
    w = parse_word({"表記": "MHI", "読み": "えむえいちあい", "アクセント": "", "品詞": "固有名詞", "優先度": ""})
    assert (w.reading, w.accent, w.word_type, w.priority) == ("エムエイチアイ", 0, "PROPER_NOUN", 8)
    for bad, msg in [({"表記": "", "読み": "ア"}, "表記"), ({"表記": "a", "読み": "abc"}, "読み"),
                     ({"表記": "a", "読み": "アイ", "アクセント": "3"}, "0〜2"), ({"表記": "a", "読み": "ア", "品詞": "副詞"}, "品詞"),
                     ({"表記": "a", "読み": "ア", "優先度": "11"}, "優先度"), ({"表記": "a", "読み": "ア", "アクセント": "x"}, "数字")]:
        with pytest.raises(ConfigError, match=msg):
            parse_word(bad, 3)


def test_words_roundtrip_excel_formats(tmp_path):
    p = tmp_path / "dictionary.csv"
    p.write_bytes("表記,読み,アクセント,品詞,優先度,メモ\r\n吸込,スイコミ,0,名詞,5,\r\n#コメント,ア,0,,,\r\n,,,,,\r\n".encode("cp932"))
    warn = []
    words = load_words(str(p), warn)
    assert [w.surface for w in words] == ["吸込"]
    save_words(str(p), words)
    assert p.read_bytes().startswith(b"\xef\xbb\xbf")
    assert [w.surface for w in load_words(str(p), [])] == ["吸込"]


def test_duplicate_word_warns_and_last_wins(tmp_path):
    p = tmp_path / "dictionary.csv"
    p.write_text("表記,読み\nA,エー\nA,エイ\n", encoding="utf-8")
    warn = []
    words = load_words(str(p), warn)
    assert len(words) == 1 and words[0].reading == "エイ" and warn


def test_rules_roundtrip(tmp_path):
    rules = [parse_rule({"置換前": "℃", "置換後": "度"}), parse_rule({"置換前": r"(\d)～", "置換後": r"\1から", "種類": "正規表現"})]
    p = tmp_path / "replace.csv"
    save_rules(str(p), rules)
    cfg_dir = copy_config(tmp_path)
    os.replace(p, os.path.join(cfg_dir, "replace.csv"))
    cfg = load_config(cfg_dir)
    assert [r.regex for r in cfg.rules] == [False, True]
    with pytest.raises(ConfigError, match="正規表現"):
        parse_rule({"置換前": "(", "置換後": "", "種類": "正規表現"})
    with pytest.raises(ConfigError, match="種類"):
        parse_rule({"置換前": "a", "置換後": "", "種類": "x"})


def test_clean_params_and_preset():
    p = clean_params({"speed": 9, "pitch": -1, "volume": "x", "pause": float("nan"), "unknown": 1})
    assert p["speed"] == 2.0 and p["pitch"] == -0.15 and p["volume"] == 1.0 and p["pause"] == 1.0 and "unknown" not in p
    assert clean_preset({"name": "", "style_id": 1}) is None
    assert clean_preset({"name": "a", "style_id": "x"}) is None
    assert clean_preset({"name": " a ", "style_id": "3"})["style_id"] == 3


def test_broken_settings_json(tmp_path):
    d = copy_config(tmp_path)
    with open(os.path.join(d, "settings.json"), "w", encoding="utf-8") as f:
        f.write("{ broken")
    with pytest.raises(ConfigError, match="settings.json"):
        load_config(d)


def test_missing_optional_files_ok(tmp_path):
    d = copy_config(tmp_path)
    for f in ("dictionary.csv", "replace.csv", "my_presets.json"):
        if os.path.exists(os.path.join(d, f)):
            os.remove(os.path.join(d, f))
    cfg = load_config(d)
    assert cfg.words == [] and cfg.rules == [] and cfg.my_presets == []
