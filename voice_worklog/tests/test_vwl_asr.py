"""実モデルでの音声認識テスト（モデルが無い環境ではスキップ）。"""
import math
import os

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("sherpa_onnx")

from vwl import asr  # noqa: E402

pytestmark = pytest.mark.skipif(bool(asr.missing_model_files()), reason="音声認識モデル未準備（setup.bat）")

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


@pytest.fixture(scope="module")
def rec(tmp_path_factory):
    from vwl.classifier import Classifier
    from vwl.config import load_config

    cfg = load_config()
    r = asr.Recognizer(cfg.settings, Classifier(cfg).hotwords(), str(tmp_path_factory.mktemp("w")))
    r.start()
    assert r.wait_ready(300), r.error
    return r


def test_hotwords_loaded(rec):
    assert rec.hotwords_used > 20


def test_silence_returns_short(rec):
    text = rec.recognize(np.zeros(16000, dtype=np.float32), 16000)
    assert len(text) <= 2  # サーバー側で 2 文字未満は破棄


@pytest.mark.skipif(not os.path.isdir(DATA), reason="tests/data なし")
def test_work_phrases(rec, tmp_path):
    """合成音声（作業発話）を認識→区分判定まで通す。"""
    import sys

    sys.path.insert(0, os.path.normpath(os.path.join(os.path.dirname(DATA), "..", "tools")))
    from evaluate import main as evaluate

    hit, _, stat = evaluate([os.path.join(DATA, "eval_list.csv"), "--out-dir", str(tmp_path)])
    ev_ok, ev_n = hit["event"]
    cat_ok, cat_n = hit["category"]
    assert ev_ok / ev_n >= 0.9
    assert cat_ok / cat_n >= 0.9
    assert stat["誤り(見逃し)"] == 0
