"""Excel COM 操作（Windows 専用。pywin32 を使用）。

- ActiveX コントロール（ブックに埋め込む部品）は使わない。外部プロセスから
  COM オートメーションで起動中の Excel を操作する。
- Excel 全体の設定（Interactive, EnableEvents 等）は変更しない（6.2）。
  ScreenUpdating のみ一括反映中に False にし、finally で必ず元に戻す。
- すべての COM 呼び出しを com_call() で包み、Excel が応答拒否したら待って再試行（M9）。
- ネットワーク通信は行わない（M8）。
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable, TypeVar

from .config import column_to_index
from .sync_engine import ShapeInfo

T = TypeVar("T")

# HRESULT（pywin32 では符号付き32bit整数で返る）
RPC_E_CALL_REJECTED = -2147418111      # 0x80010001 Excel がセル編集中・ダイアログ表示中
RPC_E_SERVERCALL_RETRYLATER = -2147417846  # 0x8001010A Excel が応答待ち
VBA_E_IGNORE = -2146777998             # 0x800AC472 Excel が一時的に処理不可
RETRYABLE = {RPC_E_CALL_REJECTED, RPC_E_SERVERCALL_RETRYLATER, VBA_E_IGNORE}
# 接続が切れた（Excel終了・ブックを閉じた）
DISCONNECTED = {
    -2147417848,  # 0x80010108 RPC_E_DISCONNECTED
    -2147023174,  # 0x800706BA RPC サーバーを利用できません
    -2147023170,  # 0x800706BE リモートプロシージャコールに失敗
    -2147221080,  # 0x800401E8 MK_E_UNAVAILABLE (GetActiveObject 失敗)
    -2147221021,  # 0x800401E3 MK_E_UNAVAILABLE 操作を利用できません
}

XL_UP = -4162
XL_MOVE_AND_SIZE = 1
MSO_FALSE = 0
MSO_TRUE = -1
MAX_ROW_HEIGHT_PT = 409.0
# 0x800A01A8「オブジェクトが必要です」: Excel が一時的に Range を返せないことがある（実機 T10 で発生）
VBA_E_OBJECT_REQUIRED = -2146827864
RETRY_WITH_REFETCH = {VBA_E_OBJECT_REQUIRED}
ADD_QR_ATTEMPTS = 3


class ExcelBusyError(RuntimeError):
    """再試行しても Excel が応答しない（セル編集中など）。次の周期で再試行すればよい。"""


class ExcelDisconnectedError(RuntimeError):
    """Excel またはブックが閉じられた（M10）。"""


class ExcelNotFoundError(RuntimeError):
    pass


def _hresult(exc: BaseException) -> int | None:
    args = getattr(exc, "args", ())
    if args and isinstance(args[0], int):
        hr = args[0]
        # DISP_E_EXCEPTION の場合は excepinfo の scode が本当の原因
        if hr == -2147352567 and len(args) > 2 and args[2] and len(args[2]) > 5:
            scode = args[2][5]
            if isinstance(scode, int) and scode:
                return scode
        return hr
    return None


def com_call(func: Callable[[], T], retries: int = 10, wait: float = 0.5) -> T:
    """COM 呼び出しを再試行付きで実行する（6.2）。"""
    import pywintypes  # type: ignore

    attempt = 0
    while True:
        try:
            return func()
        except pywintypes.com_error as e:
            hr = _hresult(e)
            if hr in DISCONNECTED:
                raise ExcelDisconnectedError(str(e)) from e
            if hr in RETRYABLE and attempt < retries:
                attempt += 1
                time.sleep(wait)
                continue
            if hr in RETRYABLE:
                raise ExcelBusyError("Excel が応答しません（セル編集中・ダイアログ表示中の可能性）") from e
            raise


class ExcelApp:
    """起動中の Excel への接続。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.app = None

    def _c(self, f: Callable[[], T]) -> T:
        return com_call(f, self.cfg["com_retries"], self.cfg["com_retry_wait_sec"])

    def connect(self) -> None:
        import win32com.client  # type: ignore
        import pywintypes  # type: ignore

        try:
            self.app = win32com.client.GetActiveObject("Excel.Application")
        except pywintypes.com_error as e:
            raise ExcelNotFoundError("起動中の Excel が見つかりません。先に Excel で対象ブックを開いてください") from e

    def workbook_names(self) -> list[str]:
        if self.app is None:
            self.connect()
        wbs = self._c(lambda: self.app.Workbooks)
        n = self._c(lambda: wbs.Count)
        return [self._c(lambda i=i: wbs.Item(i).Name) for i in range(1, n + 1)]

    def find_workbook(self, name_contains: str):
        if self.app is None:
            self.connect()
        wbs = self._c(lambda: self.app.Workbooks)
        n = self._c(lambda: wbs.Count)
        hits = []
        for i in range(1, n + 1):
            wb = self._c(lambda i=i: wbs.Item(i))
            name = self._c(lambda: wb.Name)
            if name == name_contains:
                return wb
            if name_contains.lower() in name.lower():
                hits.append(wb)
        if not hits:
            raise ExcelDisconnectedError(f"ブック「{name_contains}」が開かれていません")
        if len(hits) > 1:
            names = [self._c(lambda w=w: w.Name) for w in hits]
            raise ValueError(f"ブック名「{name_contains}」に複数一致します: {names}")
        return hits[0]

    def sheet_names(self, wb) -> list[str]:
        wss = self._c(lambda: wb.Worksheets)
        n = self._c(lambda: wss.Count)
        return [self._c(lambda i=i: wss.Item(i).Name) for i in range(1, n + 1)]


def autosave_on(wb, cfg: dict) -> bool:
    """自動保存ON（OneDrive/SharePoint 上・共同編集の可能性）か。古い Excel には属性が無い。"""
    try:
        return bool(com_call(lambda: wb.AutoSaveOn, cfg["com_retries"], cfg["com_retry_wait_sec"]))
    except Exception:
        return False


class ComSheet:
    """sync_engine.SheetAdapter の COM 実装。"""

    def __init__(self, app, wb, ws, cfg: dict):
        self.app = app
        self.wb = wb
        self.ws = ws
        self.cfg = cfg
        self.wb_name = self._c(lambda: wb.Name)
        self.sheet_name = self._c(lambda: ws.Name)
        self._screen_prev: bool | None = None
        self._tmpdir = Path(tempfile.gettempdir()) / "qrsync"

    def _c(self, f: Callable[[], T]) -> T:
        return com_call(f, self.cfg["com_retries"], self.cfg["com_retry_wait_sec"])

    # --- 接続確認（M10） ---
    def ensure_alive(self) -> None:
        """ブックが閉じられていないか確認する。閉じていれば ExcelDisconnectedError。"""
        wbs = self._c(lambda: self.app.Workbooks)
        n = self._c(lambda: wbs.Count)
        for i in range(1, n + 1):
            if self._c(lambda i=i: wbs.Item(i).Name) == self.wb_name:
                return
        raise ExcelDisconnectedError(f"ブック「{self.wb_name}」が閉じられました")

    # --- 読取（列ごとに Range.Value2 で一括取得） ---
    def _last_row(self, col: str) -> int:
        rows = self._c(lambda: self.ws.Rows.Count)
        return int(self._c(lambda: self.ws.Cells(rows, column_to_index(col)).End(XL_UP).Row))

    def read_rows(self, columns: list[str], start_row: int) -> dict[int, tuple]:
        last = max(self._last_row(c) for c in columns)
        if last < start_row:
            return {}
        per_col = []
        for c in columns:
            v = self._c(lambda c=c: self.ws.Range(f"{c}{start_row}:{c}{last}").Value2)
            if last == start_row:          # 1セルだとスカラーで返る
                per_col.append([v])
            else:
                per_col.append([r[0] for r in v])
        return {start_row + i: tuple(col[i] for col in per_col) for i in range(last - start_row + 1)}

    def is_protected(self) -> bool:
        return bool(self._c(lambda: self.ws.ProtectContents)) or bool(
            self._c(lambda: self.ws.ProtectDrawingObjects))

    # --- 図形 ---
    def shape_count(self) -> int:
        return int(self._c(lambda: self.ws.Shapes.Count))

    def _info(self, shp) -> ShapeInfo:
        name = self._c(lambda: shp.Name)
        try:
            alt = self._c(lambda: shp.AlternativeText) or ""
        except Exception:
            alt = ""
        row = int(self._c(lambda: shp.TopLeftCell.Row))
        return ShapeInfo(handle=shp, name=name, alt=alt, row=row)

    def list_tool_shapes(self, name_prefix: str) -> list[ShapeInfo]:
        shapes = self._c(lambda: self.ws.Shapes)
        n = self._c(lambda: shapes.Count)
        out = []
        for i in range(1, n + 1):
            shp = self._c(lambda i=i: shapes.Item(i))
            name = self._c(lambda: shp.Name)
            if name.startswith(name_prefix) and name[len(name_prefix):].split("__")[0].isdigit():
                out.append(self._info(shp))
        return out

    def get_shape(self, name: str) -> ShapeInfo | None:
        import pywintypes  # type: ignore

        try:
            shp = self._c(lambda: self.ws.Shapes.Item(name))
        except pywintypes.com_error:
            return None
        return self._info(shp)

    def delete_shape(self, handle: Any) -> None:
        self._c(lambda: handle.Delete())

    def rename_shape(self, handle: Any, name: str) -> None:
        def _set():
            handle.Name = name
        self._c(_set)

    def add_qr(self, row: int, column: str, png: bytes, name: str, alt: str,
               size_pt: float, margin_pt: float, auto_row_height: bool) -> Any:
        """QR を貼る。Excel が一時的に「オブジェクトが必要です」(0x800A01A8) を返すことがあるため、
        セルを取り直して最大 ADD_QR_ATTEMPTS 回やり直す。途中まで貼れた図形は消してからやり直す。"""
        import pywintypes  # type: ignore

        last_exc: Exception | None = None
        for attempt in range(ADD_QR_ATTEMPTS):
            shp = None
            try:
                shp = self._add_qr_once(row, column, png, name, alt, size_pt, margin_pt, auto_row_height)
                return shp
            except pywintypes.com_error as e:
                last_exc = e
                if _hresult(e) not in RETRY_WITH_REFETCH or attempt == ADD_QR_ATTEMPTS - 1:
                    raise
                time.sleep(self.cfg["com_retry_wait_sec"])
        raise last_exc  # pragma: no cover

    def _add_qr_once(self, row, column, png, name, alt, size_pt, margin_pt, auto_row_height):
        ci = column_to_index(column)
        cell = lambda: self.ws.Cells(row, ci)  # noqa: E731  毎回取り直す
        need = size_pt + 2 * margin_pt
        row_h = float(self._c(lambda: cell().RowHeight))
        col_w = float(self._c(lambda: cell().Width))
        if auto_row_height and row_h < need:
            new_h = min(need, MAX_ROW_HEIGHT_PT)

            def _set_h():
                cell().EntireRow.RowHeight = new_h
            self._c(_set_h)
            row_h = new_h
        size = min(size_pt, row_h - 2 * margin_pt, col_w - 2 * margin_pt)
        size = max(size, 1.0)
        left = float(self._c(lambda: cell().Left)) + margin_pt
        top = float(self._c(lambda: cell().Top)) + margin_pt

        self._tmpdir.mkdir(parents=True, exist_ok=True)
        path = self._tmpdir / f"{uuid.uuid4().hex}.png"
        path.write_bytes(png)
        try:
            shp = self._c(lambda: self.ws.Shapes.AddPicture(
                str(path), MSO_FALSE, MSO_TRUE, left, top, size, size))
        finally:
            try:
                path.unlink()
            except OSError:
                pass

        def _props():
            shp.LockAspectRatio = MSO_TRUE
            shp.Placement = XL_MOVE_AND_SIZE
            shp.Name = name
            shp.AlternativeText = alt
        try:
            self._c(_props)
        except Exception:
            try:  # 名前の付いていない図形を残さない
                self._c(lambda: shp.Delete())
            except Exception:
                pass
            raise
        return shp

    # --- エラー表示（セルのメモ。ツールが付けたものだけ操作） ---
    def set_note(self, row: int, column: str, text: str) -> None:
        cell = self._c(lambda: self.ws.Cells(row, column_to_index(column)))
        cm = self._c(lambda: cell.Comment)
        if cm is not None:
            cur = self._c(lambda: cm.Text())
            if not cur.startswith("[QRSync]"):
                return  # 利用者のメモは上書きしない（ログには記録済み）
            self._c(lambda: cm.Delete())
        self._c(lambda: cell.AddComment(text))

    def clear_note(self, row: int, column: str, marker: str) -> None:
        cell = self._c(lambda: self.ws.Cells(row, column_to_index(column)))
        cm = self._c(lambda: cell.Comment)
        if cm is not None and self._c(lambda: cm.Text()).startswith(marker):
            self._c(lambda: cm.Delete())

    def list_note_rows(self, column: str, marker: str) -> set[int]:
        col = column_to_index(column)
        cms = self._c(lambda: self.ws.Comments)
        n = self._c(lambda: cms.Count)
        rows = set()
        for i in range(1, n + 1):
            cm = self._c(lambda i=i: cms.Item(i))
            parent = self._c(lambda: cm.Parent)
            if int(self._c(lambda: parent.Column)) == col and self._c(lambda: cm.Text()).startswith(marker):
                rows.add(int(self._c(lambda: parent.Row)))
        return rows

    # --- 画面更新の一時停止 ---
    def begin_update(self) -> None:
        self._screen_prev = bool(self._c(lambda: self.app.ScreenUpdating))

        def _off():
            self.app.ScreenUpdating = False
        self._c(_off)

    def end_update(self) -> None:
        if self._screen_prev is None:
            return
        prev = self._screen_prev
        self._screen_prev = None

        def _restore():
            self.app.ScreenUpdating = prev
        try:
            self._c(_restore)
        except Exception:
            pass


def open_sheet(cfg: dict, workbook_name: str, sheet_name: str) -> tuple[ComSheet, Any]:
    """起動中 Excel のブック・シートに接続する（監視モード）。"""
    xa = ExcelApp(cfg)
    xa.connect()
    wb = xa.find_workbook(workbook_name)
    ws = _get_ws(wb, sheet_name, cfg)
    return ComSheet(xa.app, wb, ws, cfg), wb


def _get_ws(wb, sheet_name: str, cfg: dict):
    c = lambda f: com_call(f, cfg["com_retries"], cfg["com_retry_wait_sec"])  # noqa: E731
    if sheet_name:
        try:
            return c(lambda: wb.Worksheets.Item(sheet_name))
        except Exception as e:
            raise ValueError(f"シート「{sheet_name}」が見つかりません") from e
    return c(lambda: wb.ActiveSheet)


def backup_file(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    dst = path.with_name(f"{path.stem}.bak_{stamp}{path.suffix}")
    shutil.copy2(path, dst)
    return dst


def run_batch(path: str | os.PathLike, sheet_name: str, cfg: dict, logger) -> int:
    """一括モード：別の Excel を非表示で起動して開き、全行生成して上書き保存。戻り値=エラー件数。"""
    import pythoncom  # type: ignore
    import win32com.client  # type: ignore

    from .sync_engine import SyncEngine

    p = Path(path).resolve()
    if not p.exists():
        raise FileNotFoundError(str(p))
    pythoncom.CoInitialize()
    app = None
    wb = None
    try:
        app = win32com.client.DispatchEx("Excel.Application")  # 利用者の Excel とは別インスタンス
        app.Visible = False
        app.DisplayAlerts = False
        wb = app.Workbooks.Open(str(p), 0, False)  # UpdateLinks=0（外部リンク更新しない）
        if bool(com_call(lambda: wb.ReadOnly)):
            raise PermissionError(f"{p.name} は読み取り専用で開かれました（他の人が開いている可能性）")
        ws = _get_ws(wb, sheet_name, cfg)
        if cfg["backup_before_batch_save"]:
            bak = backup_file(p)
            logger.info(f"バックアップ作成: {bak.name}")
        sheet = ComSheet(app, wb, ws, cfg)
        engine = SyncEngine(sheet, cfg, logger)
        res = engine.full_sync("一括モード")
        if res.skipped_protected:
            raise PermissionError("シートが保護されているため処理できません")
        wb.Save()
        logger.info(f"一括モード 保存完了: {p.name} 作成={res.created} 削除={res.deleted} エラー={res.errors}")
        return res.errors
    finally:
        if wb is not None:
            try:
                wb.Close(False)
            except Exception:
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()
