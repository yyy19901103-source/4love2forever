import json

import pytest

from qrsync.config import ConfigError, DEFAULT_CONFIG, column_to_index, load_config


def test_default_when_missing(tmp_path):
    cfg = load_config(tmp_path / "none.json")
    assert cfg["source_columns"] == ["C"] and cfg["target_column"] == "L"


def test_repo_config_json_equals_default():
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "config.json"
    assert load_config(p) == load_config(p.parent / "missing.json")


def test_merge_and_normalize(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"source_columns": ["c", "d"], "target_column": "m",
                             "qr": {"encoding": "Shift-JIS", "error": "h"}, "_comment": "x"}), encoding="utf-8")
    cfg = load_config(p)
    assert cfg["source_columns"] == ["C", "D"]
    assert cfg["target_column"] == "M"
    assert cfg["qr"]["encoding"] == "shift_jis" and cfg["qr"]["error"] == "H"
    assert cfg["qr"]["border"] == DEFAULT_CONFIG["qr"]["border"]


@pytest.mark.parametrize("bad", [
    {"target_column": "C"}, {"source_columns": []}, {"target_column": "1A"},
    {"start_row": 0}, {"poll_interval_sec": 0.01}, {"qr": {"error": "X"}},
    {"qr": {"encoding": "euc-jp"}}, {"unknown": 1}, {"auto_row_height": "yes"},
    {"qr": {"max_version": 41}},
])
def test_invalid(tmp_path, bad):
    p = tmp_path / "c.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_broken_json(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{ broken", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(p)


def test_column_index():
    assert column_to_index("A") == 1 and column_to_index("L") == 12
    assert column_to_index("AA") == 27 and column_to_index("XFD") == 16384
    with pytest.raises(ConfigError):
        column_to_index("XFE")


from qrsync.config import apply_layout, parse_columns, save_config, validate  # noqa: E402


@pytest.mark.parametrize("text, cols", [
    ("C", ["C"]), ("e", ["E"]), ("Ｅ", ["E"]), ("C,D,E", ["C", "D", "E"]),
    ("ｃ，ｄ", ["C", "D"]), ("C + D", ["C", "D"]), ("C、D", ["C", "D"]), (" aa ", ["AA"]),
])
def test_parse_columns(text, cols):
    assert parse_columns(text) == cols


@pytest.mark.parametrize("text", ["", "  ", "1", "C,C", "C,1A"])
def test_parse_columns_invalid(text):
    with pytest.raises(ConfigError):
        parse_columns(text)


def test_apply_layout_and_save_roundtrip(tmp_path):
    base = validate(DEFAULT_CONFIG)
    cfg = apply_layout(base, "E", "ｍ", "３")
    assert cfg["source_columns"] == ["E"] and cfg["target_column"] == "M" and cfg["start_row"] == 3
    assert base["source_columns"] == ["C"]  # 元の設定は変えない
    p = save_config(cfg, tmp_path / "config.json")
    assert load_config(p) == cfg
    assert "\\u" not in p.read_text(encoding="utf-8")


@pytest.mark.parametrize("src, tgt, row", [("E", "E", "2"), ("E", "L,M", "2"), ("E", "L", "x"), ("E", "L", "0")])
def test_apply_layout_invalid(src, tgt, row):
    with pytest.raises(ConfigError):
        apply_layout(validate(DEFAULT_CONFIG), src, tgt, row)
