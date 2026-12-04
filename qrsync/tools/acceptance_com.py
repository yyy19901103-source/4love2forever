"""実 Excel を使った受入テスト（Windows 上で実行。P2/P3/P5 の確認用）。

使い方（開発PC。Excel デスクトップ版が必要）:
    py -m pip install -r requirements-dev.txt
    py tools\\acceptance_com.py            # 新規ブックで T1〜T5, T7, T9, T10, M11 を自動確認
    py tools\\acceptance_com.py --rows 500 # T10 の行数を変える
    py tools\\acceptance_com.py --keep     # 終了後もブックを閉じない（目視確認・スマホで読取確認用）

T6（セル編集中の放置）・T8（ネットワーク切断）は手動で確認する（README の手順）。
このスクリプトは利用者の既存ブックには触れず、新しいブックを作って使う。
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pythoncom  # noqa: E402
import win32com.client  # noqa: E402

from qrsync import qrgen  # noqa: E402
from qrsync.config import load_config  # noqa: E402
from qrsync.excel_com import ComSheet  # noqa: E402
from qrsync.sync_engine import ALT_PREFIX, SyncEngine  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")


def tool_shapes(ws, prefix):
    out = []
    for i in range(1, ws.Shapes.Count + 1):
        s = ws.Shapes.Item(i)
        if s.Name.startswith(prefix):
            out.append((s.Name, s.AlternativeText, s.TopLeftCell.Row, s.Placement))
    return out


def consistent(ws, cfg, prefix) -> tuple[bool, str]:
    last = ws.Cells(ws.Rows.Count, 3).End(-4162).Row
    shapes = tool_shapes(ws, prefix)
    for r in range(cfg["start_row"], last + 1):
        text = qrgen.normalize_value(ws.Cells(r, 3).Value2)
        at = [s for s in shapes if s[2] == r]
        if not text:
            if at:
                return False, f"row {r}: 空欄なのに QR あり"
            continue
        if len(at) != 1:
            return False, f"row {r}: QR {len(at)} 枚"
        if at[0][1] != ALT_PREFIX + qrgen.content_hash(text, cfg["qr"]):
            return False, f"row {r}: 内容不一致"
    return True, f"QR {len(shapes)} 枚"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rows", type=int, default=2000)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    log = logging.getLogger("qrsync")
    cfg = load_config()
    pythoncom.CoInitialize()
    app = win32com.client.Dispatch("Excel.Application")
    app.Visible = True
    wb = app.Workbooks.Add()
    ws = wb.Worksheets(1)
    ws.Name = "Sheet1"
    ws.Range("C1").Value = "値"
    ws.Range("L1").Value = "QR"
    sheet = ComSheet(app, wb, ws, cfg)
    eng = SyncEngine(sheet, cfg, log)
    prefix = eng.prefix
    try:
        eng.poll_once()

        # T1
        ws.Range("C2").Value = "ABC123"
        t0 = time.perf_counter()
        eng.poll_once()
        dt = time.perf_counter() - t0
        s = tool_shapes(ws, prefix)
        check("T1 入力→QR", len(s) == 1 and s[0][2] == 2 and dt < 3, f"{dt:.2f}s")
        check("M6 Placement=xlMoveAndSize", s and s[0][3] == 1)

        # T2
        ws.Range("C2").Value = "ABC124"
        eng.poll_once()
        check("T2 変更→差替・1枚", len(tool_shapes(ws, prefix)) == 1 and consistent(ws, cfg, prefix)[0])

        # T3
        ws.Range("C2").ClearContents()
        eng.poll_once()
        check("T3 削除→QR削除", len(tool_shapes(ws, prefix)) == 0)

        # T4
        ws.Range("A3").Value = "X"
        ws.Range("B3").Value = "1"
        ws.Range("C3").Formula = "=A3&B3"
        eng.poll_once()
        ws.Range("A3").Value = "Y"
        eng.poll_once()
        check("T4 数式結果の変化", consistent(ws, cfg, prefix)[0])

        # T9 準備（手貼り図形）
        user = ws.Shapes.AddShape(1, ws.Range("L5").Left, ws.Range("L5").Top, 20, 20)
        user.Name = "利用者の図形"

        # T5
        for r in range(2, 12):
            ws.Cells(r, 3).Value = f"V{r:02d}"
        eng.poll_once()
        ws.Rows(5).Insert()
        eng.poll_once()
        ok1 = consistent(ws, cfg, prefix)
        ws.Rows(8).Delete()
        eng.poll_once()
        ok2 = consistent(ws, cfg, prefix)
        ws.Range("C2:C12").Sort(Key1=ws.Range("C2"), Order1=2, Header=2)
        eng.poll_once()
        ok3 = consistent(ws, cfg, prefix)
        eng.full_sync("T5 全再生成")
        ok4 = consistent(ws, cfg, prefix)
        check("T5 挿入/削除/並べ替え", all(x[0] for x in (ok1, ok2, ok3, ok4)), str([ok1, ok2, ok3, ok4]))

        # T7（再起動相当：新しいエンジンで照合）
        ws.Range("C4").Value = "CHANGED"
        eng2 = SyncEngine(sheet, cfg, log)
        r = eng2.poll_once()
        check("T7 再起動後は変化行のみ", r.created == 1 and consistent(ws, cfg, prefix)[0],
              f"created={r.created} kept={r.kept}")

        # T9
        names = [ws.Shapes.Item(i).Name for i in range(1, ws.Shapes.Count + 1)]
        check("T9 手貼り図形は残る", "利用者の図形" in names)

        # M11
        ws.Range("C2").Value = "PROTECT-TEST"   # 変更してから保護
        ws.Protect()
        before = len(tool_shapes(ws, prefix))
        r = eng2.poll_once()
        ws.Unprotect()
        check("M11 保護中は変更しない", len(tool_shapes(ws, prefix)) == before)

        # T10
        n = args.rows
        data = [[f"ORDER-{i:06d}"] for i in range(n)]
        ws.Range(f"C2:C{n + 1}").Value = data
        t0 = time.perf_counter()
        r = eng2.full_sync("T10")
        dt = time.perf_counter() - t0
        check(f"T10 {n}行 全再生成", dt < 60 and r.errors == 0 and consistent(ws, cfg, prefix)[0],
              f"{dt:.1f}s（実測） 作成={r.created} 貼付失敗={r.errors} 失敗行={r.error_rows[:10]}")
        if r.errors:
            t0 = time.perf_counter()
            r2 = eng2.poll_once()  # 失敗行は次の周期で再試行される
            check("T10b 失敗行の再試行", r2.errors == 0 and consistent(ws, cfg, prefix)[0],
                  f"{time.perf_counter() - t0:.1f}s 作成={r2.created} 失敗={r2.errors}")
    except Exception as e:
        check("例外で中断", False, repr(e))
        import traceback
        traceback.print_exc()
    finally:
        print("\n=== 結果 ===")
        for name, ok, d in RESULTS:
            print(f"{'PASS' if ok else 'FAIL'}\t{name}\t{d}")
        if not args.keep:
            wb.Close(False)
        pythoncom.CoUninitialize()
    return 0 if all(ok for _, ok, _ in RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
