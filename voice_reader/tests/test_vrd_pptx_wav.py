import pytest
from vrd_testutil import make_pptx

from vrd.pptx import PptxError, extract_notes
from vrd.wavutil import concat, duration, make_wav, read_wav


def test_extract_notes_order_title_and_breaks():
    data = make_pptx([
        ("はじめに", [["本日は", "ご参加ありがとうございます。"], ["よろしくお願いします。"]], False),
        ("手順", None, False),
        ("まとめ", [["一行目", "<br/>", "二行目"]], True),
    ])
    s = extract_notes(data)
    assert [x["index"] for x in s] == [1, 2, 3]
    assert [x["title"] for x in s] == ["はじめに", "手順", "まとめ"]
    assert s[0]["notes"] == "本日はご参加ありがとうございます。\nよろしくお願いします。"
    assert s[1]["notes"] == ""
    assert s[2]["notes"] == "一行目\n二行目" and s[2]["hidden"]


def test_not_pptx():
    with pytest.raises(PptxError):
        extract_notes(b"not a zip")
    import io
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<x/>")
    with pytest.raises(PptxError):
        extract_notes(b.getvalue())


def test_wav_concat_with_gaps():
    a = make_wav(b"\x01\x00" * 2400, 24000)  # 0.1秒
    b = make_wav(b"\x02\x00" * 4800, 24000)  # 0.2秒
    out = concat([a, b], [0.5, 9])  # 最後の無音は付く（呼ぶ側で 0 にする）
    assert abs(duration(out) - (0.1 + 0.5 + 0.2 + 9)) < 1e-6
    pcm, rate = read_wav(out)
    assert rate == 24000 and pcm[:2] == b"\x01\x00"
    with pytest.raises(ValueError):
        concat([a, make_wav(b"\x00\x00", 16000)])
