import pytest

from vwl.config import ConfigError, fix_code, load_config, split_keywords


def test_load_default(cfg):
    assert len(cfg.categories) >= 10
    assert cfg.category_by_key("05-01-0A").minor_name == "クレーン待ち"
    assert cfg.task_by_code("A") is not None


def test_fix_code_excel_zero_drop():
    assert fix_code("1") == "01"
    assert fix_code("01") == "01"
    assert fix_code("0A") == "0A"
    assert fix_code(5) == "05"


def test_split_keywords():
    assert split_keywords("a|b｜c、d,e ,a") == ("a", "b", "c", "d", "e")


def _write(p, text, enc="utf-8-sig"):
    p.write_bytes(text.encode(enc))


def test_cp932_csv_and_excel_codes(tmp_config):
    # Excel で「CSV（コンマ区切り）」保存 → Shift_JIS・先頭0消え
    _write(tmp_config / "categories.csv",
           "大区分コード,大区分名,中区分コード,中区分名,小区分コード,小区分名,キーワード\r\n"
           "5,ロス時間,1,待ち時間,0A,クレーン待ち,クレーン待ち|クレーン\r\n,,,,,,\r\n", "cp932")
    cfg = load_config(str(tmp_config))
    assert cfg.categories[0].key == "05-01-0A"


def test_duplicate_code_error(tmp_config):
    _write(tmp_config / "categories.csv",
           "大区分コード,大区分名,中区分コード,中区分名,小区分コード,小区分名,キーワード\n"
           "05,ロス,01,待ち,0A,a,あ\n05,ロス,01,待ち,0A,b,い\n")
    with pytest.raises(ConfigError, match="3行目"):
        load_config(str(tmp_config))


def test_missing_column_error(tmp_config):
    _write(tmp_config / "tasks.csv", "作業コード,作業名\nA,A作業\n")
    with pytest.raises(ConfigError, match="キーワード"):
        load_config(str(tmp_config))


def test_bad_event_type(tmp_config):
    _write(tmp_config / "events.csv", "種別,キーワード\n開始,開始\n中断,中断\n再開,再開\n終了,終了\n休憩,休憩\n")
    with pytest.raises(ConfigError, match="休憩"):
        load_config(str(tmp_config))


def test_bad_settings_json(tmp_config):
    (tmp_config / "settings.json").write_text("{ bad json", encoding="utf-8")
    with pytest.raises(ConfigError, match="settings.json"):
        load_config(str(tmp_config))


def test_empty_keywords_warning(tmp_config):
    _write(tmp_config / "categories.csv",
           "大区分コード,大区分名,中区分コード,中区分名,小区分コード,小区分名,キーワード\n"
           "05,ロス,01,待ち,0A,a,\n05,ロス,01,待ち,0B,b,いい\n")
    cfg = load_config(str(tmp_config))
    assert any("キーワードがありません" in w for w in cfg.warnings)
