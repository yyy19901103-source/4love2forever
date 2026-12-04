import os

from vwl import asr


def test_ascii_safe_dir_noop_on_ascii(tmp_path):
    d, w = asr.ascii_safe_dir(str(tmp_path / "m"), str(tmp_path / "w"))
    assert d == str(tmp_path / "m") and w == str(tmp_path / "w")


def test_ascii_safe_dir_copies_on_windows(tmp_path, monkeypatch):
    src = tmp_path / "日本語フォルダ"
    src.mkdir()
    for f in asr.MODEL_FILES.values():
        (src / f).write_bytes(b"x" * 10)
    monkeypatch.setattr(asr.os, "name", "nt")
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path / "pd"))
    d, w = asr.ascii_safe_dir(str(src), str(tmp_path / "出力"))
    assert d.startswith(str(tmp_path / "pd")) and all(os.path.exists(os.path.join(d, f)) for f in asr.MODEL_FILES.values())
    assert w == os.path.join(str(tmp_path / "pd"), "VoiceWorkLog", "work")
