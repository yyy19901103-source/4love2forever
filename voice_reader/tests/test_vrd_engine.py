"""実際の VOICEVOX CORE を使う試験（engine フォルダと voicevox_core がある環境だけで実行）。"""

import os

import pytest
from vrd_testutil import APP_DIR, CONFIG_DIR, engine_available

from vrd.engine import ascii_safe_dict, find_runtime, find_vvms, missing_parts

needs_engine = pytest.mark.skipif(not engine_available(), reason="VOICEVOX の部品が無い環境")


def test_missing_parts_on_empty_dir(tmp_path):
    miss = missing_parts(str(tmp_path))
    assert len(miss) == 3
    assert find_runtime(str(tmp_path)) is None and find_vvms(str(tmp_path)) == []


def test_find_vvms_order(tmp_path):
    d = tmp_path / "vvms"
    d.mkdir()
    for n in ["10", "2", "n0", "0", "s0.vvm.001"]:
        (d / (n + ".vvm" if not n.startswith("s0") else n)).write_bytes(b"x")
    assert [os.path.basename(p) for p in find_vvms(str(tmp_path))] == ["0.vvm", "2.vvm", "10.vvm", "n0.vvm"]


def test_ascii_safe_dict_noop_on_ascii(tmp_path):
    assert ascii_safe_dict(str(tmp_path)) == str(tmp_path)


@pytest.fixture(scope="module")
def eng():
    from vrd.config import load_config
    from vrd.engine import Engine

    cfg = load_config(CONFIG_DIR)
    e = Engine(cfg.settings, cfg.words, cfg.rules, os.path.join(APP_DIR, "engine"))
    e.start()
    assert e.wait_ready(300), e.error
    return e


@needs_engine
def test_readings_with_dictionary_and_rules(eng):
    _, kana = eng.phrases(2, "吸込側の圧力は10.5MPa、温度は80℃です")
    assert "スイコミ" in kana and "メガパ" in kana and "ハチジュウ'ド" in kana


@needs_engine
def test_synth_params_change_length(eng):
    w1, k1, s1 = eng.synth(8, "本日の作業内容を説明します。")
    w2, k2, s2 = eng.synth(8, "本日の作業内容を説明します。", params={"speed": 0.5})
    assert w1[:4] == b"RIFF" and k1 == k2 and s2 > s1 * 1.6


@needs_engine
def test_kana_edit_and_offsets(eng):
    w, k, s = eng.synth(8, kana="きょ'ーわ/いい'てんき？", offsets=[0.1, -0.1])
    assert k == "キョ'オワ/イイ'テンキ？" and s > 0.5
    from vrd.engine import EngineError
    with pytest.raises(EngineError):
        eng.synth(8, kana="キョオワ/イイテンキ")  # アクセント記号が無い


@needs_engine
def test_symbols_only_is_silence(eng):
    w, k, s = eng.synth(8, "・・・→", params={"pre": 0.1, "post": 0.1})
    assert k == "" and abs(s - 0.2) < 0.01


@needs_engine
def test_lru_unload(eng):
    eng.settings["max_loaded_models"] = 2
    for sid in (8, 14, 16, 9):  # 0.vvm, 1.vvm, 2.vvm, 3.vvm
        eng.synth(sid, "テスト")
    assert len(eng._loaded) == 2
    eng.settings["max_loaded_models"] = 4


@needs_engine
def test_dictionary_replace_and_errors(eng):
    from vrd.config import DictWord
    words = list(eng.words)
    try:
        assert eng.set_dictionary(words + [DictWord("試運転", "シウンテンチュウ", 2, priority=5)]) == []
        assert [s for s, _ in eng.check_words([DictWord("試運転", "シウンテンチュウ", 2)])] == ["試運転"]  # 5 では負ける
        bad = eng.set_dictionary(words + [DictWord("試運転", "シウンテンチュウ", 2)])  # 初期値 8
        assert bad == [] and eng.check_words([DictWord("試運転", "シウンテンチュウ", 2)]) == []
        _, k = eng.phrases(8, "試運転")
        assert "シウンテンチュウ" in k.replace("'", "").replace("_", "")
    finally:
        eng.set_dictionary(words)
    _, k = eng.phrases(8, "試運転")
    assert "チュウ" not in k


@needs_engine
def test_pause_scale_changes_length(eng):
    # pause_mora が dict で返る版でも動くこと（0.17.1 で実測）
    _w, _k, s0 = eng.synth(16, "今日は、晴れです", params={"pause": 0.0})
    _w, _k, s2 = eng.synth(16, "今日は、晴れです", params={"pause": 2.0})
    _w, _k, sk = eng.synth(16, kana="キョ'オワ、ハ'レデス", params={"pause": 2.0}, offsets=[0.05, 0])
    assert s2 - s0 > 1.0 and sk > s0
    assert eng.phrases_json(16, "今日は、晴れ")["phrases"][0]["pause_mora"]["vowel"] == "pau"
