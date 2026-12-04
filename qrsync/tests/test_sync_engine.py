"""P3: 差分検出・再起動後の照合。受入テスト T1〜T9 をシート模擬（FakeSheet）で再現する。

※ 実 Excel での確認は tools/acceptance_com.py（Windows 上で実行）。
"""
import copy
import time

import pytest

from qrsync import qrgen
from qrsync.config import DEFAULT_CONFIG, validate
from qrsync.sync_engine import ALT_PREFIX, NOTE_MARKER, SyncEngine

from fake_sheet import FakeShape, FakeSheet

try:
    import io

    import zxingcpp
    from PIL import Image
except ImportError:  # pragma: no cover
    zxingcpp = None


def make(cfg_over=None, sheet=None):
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg.update(cfg_over or {})
    cfg = validate(cfg)
    sh = sheet or FakeSheet()
    return sh, SyncEngine(sh, cfg), cfg


def consistent(sh, cfg):
    """全行で『C列の値のハッシュ』と『その行にある QR 画像』が1対1で一致しているか。"""
    rows = sh.read_rows(cfg["source_columns"], cfg["start_row"])
    for r, vals in rows.items():
        text = qrgen.join_values(vals, cfg["join_separator"], cfg["strip_whitespace"])
        at = [s for s in sh.qr_shapes() if s.row == r]
        if text == "":
            assert at == [], f"row {r}: 空欄なのに QR がある"
        else:
            assert len(at) == 1, f"row {r}: QR が {len(at)} 枚"
            assert at[0].alt == ALT_PREFIX + qrgen.content_hash(text, cfg["qr"]), f"row {r}: 内容不一致"
            assert at[0].name == f"QRSync_Sheet1_L{r}"
    for s in sh.qr_shapes():
        assert s.row in rows, f"データ範囲外に QR が残っている row={s.row}"


def decode_shape(s):
    return [r.text for r in zxingcpp.read_barcodes(Image.open(io.BytesIO(s.png)))]


def test_T1_input_creates_qr():
    sh, eng, cfg = make()
    eng.poll_once()                       # 起動時照合（空）
    sh.set("C2", "ABC123")
    t0 = time.perf_counter()
    r = eng.poll_once()
    assert time.perf_counter() - t0 < 3
    assert r.created == 1
    [s] = sh.qr_shapes()
    assert s.row == 2 and s.name == "QRSync_Sheet1_L2"
    if zxingcpp:
        assert decode_shape(s) == ["ABC123"]


def test_T2_change_replaces_single_image():
    sh, eng, cfg = make()
    sh.set("C2", "ABC123")
    eng.poll_once()
    sh.set("C2", "ABC124")
    r = eng.poll_once()
    assert r.deleted == 1 and r.created == 1
    assert len(sh.qr_shapes()) == 1
    if zxingcpp:
        assert decode_shape(sh.qr_shapes()[0]) == ["ABC124"]


def test_T3_clear_deletes():
    sh, eng, cfg = make()
    sh.set("C2", "ABC123")
    eng.poll_once()
    sh.set("C2", None)
    eng.poll_once()
    assert sh.qr_shapes() == []


def test_T4_formula_result_change_detected():
    """数式の結果変化は Value2 の値変化として現れる。イベントではなく定期読取で検知（M3）。"""
    sh, eng, cfg = make()
    sh.set("C3", "A" + "1")         # =A3&B3 の計算結果
    eng.poll_once()
    sh.set("C3", "A" + "2")         # A3 を変えて再計算された
    r = eng.poll_once()
    assert r.created == 1 and len(sh.qr_shapes()) == 1
    consistent(sh, cfg)


def test_no_change_no_work():
    sh, eng, cfg = make()
    for i in range(2, 30):
        sh.set(f"C{i}", f"V{i}")
    eng.poll_once()
    before = dict(sh.calls)
    r = eng.poll_once()
    assert r.changed == 0 and sh.calls == before


@pytest.mark.parametrize("at", [2, 5, 9, 12])
def test_T5_insert_row(at):
    sh, eng, cfg = make()
    for i in range(2, 11):
        sh.set(f"C{i}", f"V{i}")
    eng.poll_once()
    sh.insert_row(at)
    r = eng.poll_once()
    consistent(sh, cfg)
    if at <= 10:
        assert r.mode == "full" and r.created == 0  # 画像は追従しているので改名だけ
    sh.set(f"C{at}", "NEW")
    eng.poll_once()
    consistent(sh, cfg)


@pytest.mark.parametrize("at", [2, 6, 10])
def test_T5_delete_row(at):
    sh, eng, cfg = make()
    for i in range(2, 11):
        sh.set(f"C{i}", f"V{i}")
    eng.poll_once()
    sh.delete_row(at)
    eng.poll_once()
    consistent(sh, cfg)
    assert len(sh.qr_shapes()) == 8


@pytest.mark.parametrize("move_shapes", [True, False])
def test_T5_sort(move_shapes):
    """並べ替えで画像が追従する場合・しない場合のどちらでも最終的に一致する。"""
    sh, eng, cfg = make()
    for i in range(2, 12):
        sh.set(f"C{i}", f"V{i:02d}")
    eng.poll_once()
    rows = list(range(2, 12))
    sh.sort_rows(rows, list(reversed(rows)), move_shapes=move_shapes)
    eng.poll_once()
    consistent(sh, cfg)
    eng.full_sync("全再生成")
    consistent(sh, cfg)


def test_T7_restart_keeps_existing():
    sh, eng, cfg = make()
    for i in range(2, 22):
        sh.set(f"C{i}", f"V{i}")
    eng.poll_once()
    ids = {s.id for s in sh.shapes}
    sh.set("C5", "CHANGED")               # ツール停止中に変更された
    eng2 = SyncEngine(sh, cfg)            # 再起動（メモリ状態なし）
    r = eng2.poll_once()
    assert r.mode == "full"
    assert r.created == 1 and r.deleted == 1 and r.kept == 19
    assert len(ids & {s.id for s in sh.shapes}) == 19
    consistent(sh, cfg)


def test_settings_change_regenerates():
    sh, eng, cfg = make()
    sh.set("C2", "A")
    eng.poll_once()
    cfg2 = validate(dict(copy.deepcopy(DEFAULT_CONFIG), qr=dict(DEFAULT_CONFIG["qr"], error="H")))
    r = SyncEngine(sh, cfg2).poll_once()
    assert r.created == 1 and r.deleted == 1


def test_T9_user_shapes_untouched():
    sh, eng, cfg = make()
    user1 = FakeShape("図 1", "", 2, 12, user=True)
    user2 = FakeShape("QRSync_memo", "", 3, 12, user=True)       # 似た名前でも行番号が無いので対象外
    user3 = FakeShape("QRSync_Sheet1_M2", "", 2, 13, user=True)  # 別の列
    sh.shapes += [user1, user2, user3]
    sh.set("C2", "X")
    sh.set("C3", "Y")
    eng.poll_once()
    sh.set("C2", None)
    eng.poll_once()
    eng.full_sync()
    eng.delete_all()
    assert user1 in sh.shapes and user2 in sh.shapes and user3 in sh.shapes
    assert sh.qr_shapes() == []


def test_user_shape_added_triggers_full_but_untouched():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    sh.shapes.append(FakeShape("図 9", "", 2, 12, user=True))
    r = eng.poll_once()
    assert r.mode == "full" and r.created == 0 and r.deleted == 0
    assert len(sh.shapes) == 2


def test_user_deleted_qr_is_recreated():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    sh.shapes.clear()
    eng.poll_once()
    consistent(sh, cfg)


def test_M11_protected_sheet_no_change():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    sh.protected = True
    sh.set("C2", "Y")
    r = eng.poll_once()
    assert r.skipped_protected and r.changed == 0
    sh.protected = False
    eng.poll_once()
    consistent(sh, cfg)


def test_too_long_sets_note_and_clears_later():
    sh, eng, cfg = make()
    sh.set("C2", "A" * 5000)
    sh.set("C3", "OK")
    r = eng.poll_once()
    assert r.errors == 1 and r.error_rows == [2]
    assert sh.notes[(2, 12)].startswith(NOTE_MARKER)
    r = eng.poll_once()                  # 変化なしなら毎回やり直さない
    assert r.errors == 0 and r.changed == 0
    sh.set("C2", "SHORT")
    eng.poll_once()
    assert (2, 12) not in sh.notes
    consistent(sh, cfg)


def test_user_note_not_overwritten():
    sh, eng, cfg = make()
    sh.notes[(2, 12)] = "利用者のメモ"
    sh.set("C2", "A" * 5000)
    eng.poll_once()
    assert sh.notes[(2, 12)] == "利用者のメモ"
    eng.full_sync()
    assert sh.notes[(2, 12)] == "利用者のメモ"


def test_S1_multi_column_join():
    sh, eng, cfg = make({"source_columns": ["C", "D", "E"], "join_separator": "|"})
    sh.set("C2", "ORD1")
    sh.set("D2", 12.0)
    sh.set("E2", "票A")
    eng.poll_once()
    [s] = sh.qr_shapes()
    if zxingcpp:
        assert decode_shape(s) == ["ORD1|12|票A"]
    sh.set("E2", "票B")
    r = eng.poll_once()
    assert r.created == 1


def test_start_row_respected():
    sh, eng, cfg = make({"start_row": 3})
    sh.set("C1", "TITLE")
    sh.set("C2", "見出し")
    sh.set("C3", "X")
    eng.poll_once()
    assert [s.row for s in sh.qr_shapes()] == [3]


def test_delete_all_then_resume():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    eng.delete_all()
    assert sh.qr_shapes() == []
    eng.poll_once()
    consistent(sh, cfg)


def test_auto_row_height():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    assert sh.row_height[2] == pytest.approx(15 * 72 / 25.4 + 4)


def test_screen_update_balanced():
    sh, eng, cfg = make()
    sh.set("C2", "X")
    eng.poll_once()
    assert sh.updating == 0


def test_T10_2000_rows_engine_time():
    """2,000行の全再生成（エンジン＋QR生成のみ。COM の貼付時間は含まない）。"""
    sh, eng, cfg = make()
    for i in range(2, 2002):
        sh.set(f"C{i}", f"ORDER-{i:06d}")
    t0 = time.perf_counter()
    r = eng.full_sync("T10")
    dt = time.perf_counter() - t0
    print(f"\nT10 engine 2000 rows: {dt:.2f}s")
    assert r.created == 2000
    assert dt < 60
    consistent(sh, cfg)


def test_paste_failure_isolated_and_retried():
    """実機 T10 で AddPicture 周辺が 0x800A01A8 を返した。1行の失敗で全体を止めず、次の周期で再試行する。"""
    sh, eng, cfg = make()
    for i in range(2, 12):
        sh.set(f"C{i}", f"V{i}")
    orig = sh.add_qr
    fail_rows = {5, 7}

    def flaky(row, *a, **k):
        if row in fail_rows:
            raise RuntimeError("com_error -2146827864")
        return orig(row, *a, **k)
    sh.add_qr = flaky
    r = eng.poll_once()
    assert r.created == 8 and r.errors == 2 and r.error_rows == [5, 7]
    assert sh.updating == 0
    sh.add_qr = orig
    r = eng.poll_once()
    assert r.created == 2 and r.errors == 0
    consistent(sh, cfg)


def test_busy_during_paste_propagates():
    sh, eng, cfg = make()
    sh.set("C2", "X")

    class ExcelBusyError(RuntimeError):
        pass

    def busy(*a, **k):
        raise ExcelBusyError()
    sh.add_qr = busy
    with pytest.raises(ExcelBusyError):
        eng.poll_once()
    assert sh.updating == 0
