import vrd_testutil  # noqa: F401  (パス設定)
from vrd.config import ReplaceRule, parse_rule
from vrd.textproc import apply_rules, normalize_kana, speakable, split_sentences


def texts(r):
    return [x["text"] for x in r]


def test_split_basic_and_brackets():
    r = split_sentences("おはようございます。「今日は晴れ！」と言った。本当？　はい")
    assert texts(r) == ["おはようございます。", "「今日は晴れ！」", "と言った。", "本当？", "はい"]


def test_split_closing_bracket_attached():
    assert texts(split_sentences("彼は「行く。」と言った")) == ["彼は「行く。」", "と言った"]


def test_split_newlines_and_paragraphs():
    r = split_sentences("一行目\n二行目。三文目\n\n次の段落です。")
    assert texts(r) == ["一行目", "二行目。", "三文目", "次の段落です。"]
    assert [x["para_end"] for x in r] == [False, False, True, True]


def test_split_crlf_and_blank():
    assert split_sentences("") == []
    assert texts(split_sentences("あ。\r\n\r\nい。")) == ["あ。", "い。"]


def test_split_long_sentence_at_comma():
    s = "、".join(["これは長い文の一部です"] * 10) + "。"
    r = split_sentences(s, max_len=40)
    assert len(r) > 1 and all(len(x["text"]) <= 40 for x in r)
    assert "".join(texts(r)) == s


def test_rules():
    rules = [parse_rule({"置換前": "℃", "置換後": "度", "種類": "文字"}),
             parse_rule({"置換前": r"(\d)\s*[～〜~]\s*(\d)", "置換後": r"\1から\2", "種類": "正規表現"}),
             parse_rule({"置換前": r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])", "置換後": r"\1時\2分", "種類": "正規表現"})]
    assert apply_rules("80℃で3～5分、10:30に開始。12:00:00は時刻", rules) == "80度で3から5分、10時30分に開始。12:00:00は時刻"
    assert apply_rules("abc", [ReplaceRule("b", "B")]) == "aBc"


def test_speakable():
    assert speakable("あ") and speakable("漢") and speakable("A1")
    assert not speakable("・・・") and not speakable("→") and not speakable("")


def test_normalize_kana():
    assert normalize_kana("きょ'ーわ/いい'てんき") == "キョ'オワ/イイ'テンキ"
    assert normalize_kana("ケーキ'") == "ケエキ'"
    assert normalize_kana("コンピューター'") == "コンピュウタア'"
    assert normalize_kana("ラーメン'?") == "ラアメン'？"
    assert normalize_kana("ンー'") == "ン'"  # 伸ばす母音が無い「ー」は無視
    assert normalize_kana("ア'。") == "ア'"
