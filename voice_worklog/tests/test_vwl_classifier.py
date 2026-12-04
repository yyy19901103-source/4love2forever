import pytest

from vwl import reading
from vwl.classifier import Classifier, kanji_to_int, normalize


@pytest.fixture
def clf(cfg):
    return Classifier(cfg)


def test_normalize():
    assert normalize("クレーン　待ち。") == "くれーん待ち"
    assert normalize("Ａ作業") == "a作業"
    assert normalize("三十分") == "30分"
    assert kanji_to_int("百二十五") == 125
    assert kanji_to_int("二〇") == 20
    assert kanji_to_int("十八") == 18


# (発話, イベント, 区分キー or None, 作業コード or None)
CASES = [
    ("A作業開始", "START", None, "A"),
    ("エー作業を始めます", "START", None, "A"),
    ("ビー作業", "START", None, "B"),
    ("ケーシング組立スタート", "START", None, "B"),
    ("試運転準備に取り掛かります", "START", None, "C"),
    ("試運転開始", "START", None, "D"),
    ("クレーン待ちで作業中断", "PAUSE", "05-01-0A", None),
    ("クレーン待ち", "PAUSE", "05-01-0A", None),
    ("くれーんまち", "PAUSE", "05-01-0A", None),
    ("部品が来ないので一旦止めます", "PAUSE", "05-01-0B", None),
    ("欠品で中断", "PAUSE", "05-01-0B", None),
    ("十時から指示待ち", "PAUSE", "05-01-0C", None),
    ("検査待ちです", "PAUSE", "05-01-0D", None),
    ("治具がないので中断", "PAUSE", "05-01-0E", None),
    ("設備が動かないので中断", "PAUSE", "05-02-0A", None),
    ("アラームで停止", "PAUSE", "05-02-0B", None),
    ("手直しします", None, "05-03-0A", None),
    ("打ち合わせで抜けます", "PAUSE", "05-04-0A", None),
    ("トイレで離れます", "PAUSE", "05-04-0B", None),
    ("段取りで中断", "PAUSE", "03-01-0A", None),
    ("クレーン空いたので作業再開", "RESUME", "05-01-0A", None),
    ("部品が届いたので再開", "RESUME", "05-01-0B", None),
    ("中断していた作業を再開", "RESUME", None, None),
    ("作業終了", "END", None, None),
    ("A作業完了しました", "END", None, "A"),
    ("今日はいい天気です", "UNKNOWN", None, None),
]


@pytest.mark.parametrize("text,event,cat,task", CASES)
def test_cases(clf, text, event, cat, task):
    c = clf.classify(text)
    if event is not None:
        assert c.event == event, c.to_dict()
    if cat is None:
        assert c.category is None or c.category_fuzzy, c.to_dict()
    else:
        assert c.category is not None and c.category.key == cat, c.to_dict()
        assert c.category_confidence >= 0.6
    if task is None:
        assert c.task is None
    else:
        assert c.task is not None and c.task.code == task


def test_last_event_word_wins(clf):
    assert clf.classify("再開したけどまた中断").event == "PAUSE"
    assert clf.classify("中断していたけど再開").event == "RESUME"


def test_fuzzy_needs_review(clf):
    c = clf.classify("クレーム待ちで中断")
    assert c.event == "PAUSE"
    assert c.category is not None and c.category.key == "05-01-0A"
    assert c.category_fuzzy and c.category_confidence < 0.6


def test_kana_output_matched_by_reading(clf):
    # 音声認識がひらがなで出した場合（漢字辞書が無くても動く）
    c = clf.classify("しじまちでちゅうだんします")
    assert c.event == "PAUSE" and c.category.key == "05-01-0C" and c.category_method == "読み"
    c = clf.classify("だんどりでちゅうだん")
    assert c.event == "PAUSE" and c.category.key == "03-01-0A"
    c = clf.classify("クレーンが空いたのでさいかい")
    assert c.event == "RESUME"


needs_g2p = pytest.mark.skipif(not reading.available(), reason="pyopenjtalk なし（漢字の読み照合なし）")


@needs_g2p
def test_homophone_by_reading(clf):
    # 同音の誤変換（全校てい ← 前工程）、アルファベットの聞き違い（えい ← A）
    c = clf.classify("全校てい待ちで中断")
    assert c.category.key == "05-01-0F" and c.category_method == "読み"
    assert c.category_confidence >= 0.6
    assert clf.classify("えい作業開始").task.code == "A"


def test_generic_word_not_fuzzy_matched(clf):
    # 「作業」が「再作業（手直し）」にあいまい一致しないこと
    for t in ("A作業開始", "作業終了", "中断していた作業を再開"):
        assert clf.classify(t).category is None


def test_longer_keyword_wins(clf):
    # 「試運転準備」は D作業(試運転) ではなく C作業
    assert clf.classify("試運転準備開始").task.code == "C"


def test_hotwords(clf):
    hw = clf.hotwords()
    assert "クレーン待ち" in hw and "A作業" in hw
    assert len(hw) == len(set(hw))
