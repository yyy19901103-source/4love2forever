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
