"""監視スレッド。COM はこのスレッド内でだけ使い、GUI スレッドと COM オブジェクトを共有しない（6.2）。

GUI / CLI とは queue でやり取りする。
- commands（→監視）: "stop" / "full" / "delete_all" / "pause" / "resume"
- events（監視→）: {"type": "status"|"result"|"busy"|"disconnected"|"error"|"stopped", ...}
"""
from __future__ import annotations

import logging
import queue
import threading
import time

MAX_CONSECUTIVE_ERRORS = 5


class Monitor(threading.Thread):
    def __init__(self, cfg: dict, workbook_name: str, sheet_name: str,
                 events: "queue.Queue[dict]", logger: logging.Logger | None = None):
        super().__init__(daemon=True, name="qrsync-monitor")
        self.cfg = cfg
        self.workbook_name = workbook_name
        self.sheet_name = sheet_name
        self.events = events
        self.commands: "queue.Queue[str]" = queue.Queue()
        self.log = logger or logging.getLogger("qrsync")
        self.paused = False

    def send(self, cmd: str) -> None:
        self.commands.put(cmd)

    def _emit(self, **ev) -> None:
        ev.setdefault("time", time.strftime("%H:%M:%S"))
        self.events.put(ev)

    def run(self) -> None:  # noqa: C901
        import pythoncom  # type: ignore

        from . import excel_com
        from .sync_engine import SyncEngine

        pythoncom.CoInitialize()
        try:
            try:
                sheet, wb = excel_com.open_sheet(self.cfg, self.workbook_name, self.sheet_name)
            except Exception as e:
                self.log.error(f"接続失敗: {e}")
                self._emit(type="error", message=f"接続失敗: {e}", fatal=True)
                return
            if excel_com.autosave_on(wb, self.cfg):
                msg = "このブックは自動保存ON（共同編集の可能性）です。QRSync の対象外の運用です"
                self.log.warning(msg)
                self._emit(type="error", message=msg, fatal=self.cfg["block_autosave_workbook"])
                if self.cfg["block_autosave_workbook"]:
                    return
            engine = SyncEngine(sheet, self.cfg, self.log)
            self.log.info(f"監視開始: {sheet.wb_name} / {sheet.sheet_name}")
            self._emit(type="status", connected=True, workbook=sheet.wb_name, sheet=sheet.sheet_name)
            consecutive = 0
            pending: str | None = None
            while True:
                # コマンド処理（待ち時間を兼ねる）
                try:
                    cmd = pending or self.commands.get(timeout=self.cfg["poll_interval_sec"])
                except queue.Empty:
                    cmd = None
                pending = None
                if cmd == "stop":
                    break
                if cmd == "pause":
                    self.paused = True
                    self._emit(type="status", paused=True)
                    continue
                if cmd == "resume":
                    self.paused = False
                    self._emit(type="status", paused=False)
                if self.paused and cmd not in ("full", "delete_all"):
                    continue
                try:
                    sheet.ensure_alive()
                    if cmd == "full":
                        res = engine.full_sync("手動の全再生成")
                    elif cmd == "delete_all":
                        res = engine.delete_all()
                        self.paused = True  # 消した直後に再生成しないよう一時停止
                        self._emit(type="status", paused=True)
                    else:
                        res = engine.poll_once()
                    consecutive = 0
                    if res.changed or res.errors or res.mode != "poll" or res.skipped_protected:
                        self._emit(type="result", result=res)
                except excel_com.ExcelBusyError:
                    self._emit(type="busy")
                    if cmd in ("full", "delete_all"):
                        pending = cmd  # 編集確定後にやり直す
                        time.sleep(self.cfg["poll_interval_sec"])
                except excel_com.ExcelDisconnectedError as e:
                    self.log.warning(f"監視停止: {e}")
                    self._emit(type="disconnected", message=str(e))
                    return
                except Exception as e:  # 想定外の COM エラー等。落ちずに継続（M9）
                    consecutive += 1
                    self.log.exception(f"処理エラー（{consecutive}回連続）: {e}")
                    self._emit(type="error", message=str(e), fatal=False)
                    if consecutive >= MAX_CONSECUTIVE_ERRORS:
                        self._emit(type="error", message="エラーが続いたため監視を停止しました", fatal=True)
                        return
                    time.sleep(1.0)
        finally:
            self.log.info("監視スレッド終了")
            self._emit(type="stopped")
            pythoncom.CoUninitialize()
