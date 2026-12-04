"""tkinter 画面（6.6）。"""
from __future__ import annotations

import logging
import os
import queue
import subprocess
import tkinter as tk
from collections import deque
from tkinter import messagebox, ttk

from .config import (APP_NAME, APP_VERSION, ConfigError, app_base_dir, apply_layout, load_config,
                     save_config)

LOG_LINES = 100


class _QueueLogHandler(logging.Handler):
    def __init__(self, q: "queue.Queue[str]"):
        super().__init__()
        self.q = q

    def emit(self, record):
        try:
            self.q.put(self.format(record))
        except Exception:
            pass


class App:
    def __init__(self, root: tk.Tk, cfg: dict, logger: logging.Logger, config_path=None):
        self.root = root
        self.cfg = cfg
        self.log = logger
        self.config_path = config_path or (app_base_dir() / "config.json")
        self.monitor = None
        self.events: "queue.Queue[dict]" = queue.Queue()
        self.log_q: "queue.Queue[str]" = queue.Queue()
        self.log_lines: deque[str] = deque(maxlen=LOG_LINES)
        self.n_done = 0
        self.n_err = 0

        h = _QueueLogHandler(self.log_q)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
        logger.addHandler(h)

        root.title(f"{APP_NAME} {APP_VERSION}  - Excel QR 自動生成（オフライン）")
        root.geometry("780x600")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._build()
        self.refresh_workbooks()
        self.root.after(200, self._pump)

    # ---------- 画面 ----------
    def _build(self):
        pad = {"padx": 6, "pady": 4}
        f = ttk.Frame(self.root)
        f.pack(fill="x", **pad)
        ttk.Label(f, text="ブック").grid(row=0, column=0, sticky="w")
        self.wb_var = tk.StringVar()
        self.wb_cb = ttk.Combobox(f, textvariable=self.wb_var, width=48, state="readonly")
        self.wb_cb.grid(row=0, column=1, sticky="we")
        self.wb_cb.bind("<<ComboboxSelected>>", lambda e: self.refresh_sheets())
        ttk.Button(f, text="一覧更新", command=self.refresh_workbooks).grid(row=0, column=2, **pad)
        ttk.Label(f, text="シート").grid(row=1, column=0, sticky="w")
        self.ws_var = tk.StringVar()
        self.ws_cb = ttk.Combobox(f, textvariable=self.ws_var, width=48, state="readonly")
        self.ws_cb.grid(row=1, column=1, sticky="we")
        f.columnconfigure(1, weight=1)

        # どこを監視するか・どこに QR を入れるか（監視開始時に config.json へ保存）
        lay = ttk.LabelFrame(self.root, text="列の設定（監視開始で保存されます）")
        lay.pack(fill="x", padx=6, pady=4)
        self.src_var = tk.StringVar(value=",".join(self.cfg["source_columns"]))
        self.tgt_var = tk.StringVar(value=self.cfg["target_column"])
        self.row_var = tk.StringVar(value=str(self.cfg["start_row"]))
        ttk.Label(lay, text="監視する列").grid(row=0, column=0, sticky="w", padx=4)
        self.src_entry = ttk.Entry(lay, textvariable=self.src_var, width=12)
        self.src_entry.grid(row=0, column=1, sticky="w")
        ttk.Label(lay, text="→  QRを入れる列").grid(row=0, column=2, sticky="w", padx=4)
        self.tgt_entry = ttk.Entry(lay, textvariable=self.tgt_var, width=6)
        self.tgt_entry.grid(row=0, column=3, sticky="w")
        ttk.Label(lay, text="開始行").grid(row=0, column=4, sticky="w", padx=(12, 4))
        self.row_entry = ttk.Spinbox(lay, from_=1, to=1048576, textvariable=self.row_var, width=6)
        self.row_entry.grid(row=0, column=5, sticky="w")
        ttk.Label(
            lay, text="例: 監視する列 C → QRを入れる列 L。複数の列をつなげて1つのQRにするときは C,D,E",
            foreground="#555").grid(row=1, column=0, columnspan=6, sticky="w", padx=4)
        self.qr_info = ttk.Label(
            lay, text=f"QRサイズ: {self.cfg['qr']['size_mm']}mm　誤り訂正: {self.cfg['qr']['error']}"
                      f"　文字コード: {self.cfg['qr']['encoding']}（変更は「設定を開く」）",
            foreground="#555")
        self.qr_info.grid(row=2, column=0, columnspan=6, sticky="w", padx=4)

        b = ttk.Frame(self.root)
        b.pack(fill="x", **pad)
        self.btn_start = ttk.Button(b, text="監視開始", command=self.start)
        self.btn_stop = ttk.Button(b, text="停止", command=self.stop, state="disabled")
        self.btn_pause = ttk.Button(b, text="一時停止", command=self.toggle_pause, state="disabled")
        self.btn_full = ttk.Button(b, text="全再生成", command=lambda: self._cmd("full"), state="disabled")
        self.btn_del = ttk.Button(b, text="QR全削除", command=self.delete_all, state="disabled")
        self.btn_cfg = ttk.Button(b, text="設定を開く", command=self.open_config)
        for w in (self.btn_start, self.btn_stop, self.btn_pause, self.btn_full, self.btn_del, self.btn_cfg):
            w.pack(side="left", padx=3)

        s = ttk.Frame(self.root)
        s.pack(fill="x", **pad)
        self.st_conn = tk.StringVar(value="未接続")
        self.st_last = tk.StringVar(value="最終更新: -")
        self.st_cnt = tk.StringVar(value="処理件数: 0　エラー件数: 0")
        ttk.Label(s, textvariable=self.st_conn, foreground="#444").pack(side="left", padx=4)
        ttk.Label(s, textvariable=self.st_last).pack(side="left", padx=12)
        ttk.Label(s, textvariable=self.st_cnt).pack(side="left", padx=12)

        ttk.Label(self.root, text="※ 監視中はツールが画像を更新するため、Excel の「元に戻す」履歴が消えることがあります。"
                                  "手作業の前は「一時停止」を押してください。", foreground="#a33").pack(anchor="w", padx=8)
        self.txt = tk.Text(self.root, height=18, state="disabled", wrap="none")
        self.txt.pack(fill="both", expand=True, **pad)

    # ---------- Excel 一覧（GUI スレッド専用の短い COM 接続。オブジェクトは保持しない） ----------
    def refresh_workbooks(self):
        try:
            import pythoncom  # type: ignore

            from .excel_com import ExcelApp
            pythoncom.CoInitialize()
            try:
                names = ExcelApp(self.cfg).workbook_names()
            finally:
                pythoncom.CoUninitialize()
        except Exception as e:
            names = []
            self.st_conn.set(f"Excel 未検出: {e}")
        self.wb_cb["values"] = names
        want = self.cfg["workbook_name_contains"]
        pick = next((n for n in names if want and want.lower() in n.lower()), names[0] if names else "")
        self.wb_var.set(pick)
        self.refresh_sheets()

    def refresh_sheets(self):
        names = []
        if self.wb_var.get():
            try:
                import pythoncom  # type: ignore

                from .excel_com import ExcelApp
                pythoncom.CoInitialize()
                try:
                    xa = ExcelApp(self.cfg)
                    names = xa.sheet_names(xa.find_workbook(self.wb_var.get()))
                finally:
                    pythoncom.CoUninitialize()
            except Exception as e:
                self.st_conn.set(f"シート取得失敗: {e}")
        self.ws_cb["values"] = names
        want = self.cfg["sheet_name"]
        self.ws_var.set(want if want in names else (names[0] if names else ""))

    # ---------- 操作 ----------
    def _set_running(self, running: bool):
        self.btn_start["state"] = "disabled" if running else "normal"
        for w in (self.btn_stop, self.btn_pause, self.btn_full, self.btn_del):
            w["state"] = "normal" if running else "disabled"
        self.wb_cb["state"] = "disabled" if running else "readonly"
        self.ws_cb["state"] = "disabled" if running else "readonly"
        for w in (self.src_entry, self.tgt_entry, self.row_entry):
            w["state"] = "disabled" if running else "normal"

    def start(self):
        from .monitor import Monitor

        if not self.wb_var.get() or not self.ws_var.get():
            messagebox.showwarning(APP_NAME, "ブックとシートを選んでください。")
            return
        try:
            new_cfg = apply_layout(self.cfg, self.src_var.get(), self.tgt_var.get(), self.row_var.get())
        except ConfigError as e:
            messagebox.showwarning(APP_NAME, f"列の設定を確認してください。\n{e}")
            return
        changed = {k: (self.cfg[k], new_cfg[k]) for k in ("source_columns", "target_column", "start_row")
                   if self.cfg[k] != new_cfg[k]}
        if changed:
            if self.cfg["target_column"] != new_cfg["target_column"] and not messagebox.askyesno(
                    APP_NAME, f"QRを入れる列を {self.cfg['target_column']} → {new_cfg['target_column']} に変えます。\n"
                              f"{self.cfg['target_column']}列に作成済みのQRは残ります（不要なら、元の列のまま"
                              f"「QR全削除」をしてから変更してください）。\n続けますか？"):
                return
            try:
                save_config(new_cfg, self.config_path)
            except OSError as e:
                messagebox.showwarning(APP_NAME, f"設定を保存できませんでした（今回だけ有効）: {e}")
            self.log.info("列の設定を変更: " + ", ".join(f"{k}: {a} -> {b}" for k, (a, b) in changed.items()))
            self.cfg = new_cfg
        # 画面の表記をそろえる（例: ｅ → E）
        self.src_var.set(",".join(self.cfg["source_columns"]))
        self.tgt_var.set(self.cfg["target_column"])
        self.row_var.set(str(self.cfg["start_row"]))
        self.n_done = self.n_err = 0
        self.monitor = Monitor(self.cfg, self.wb_var.get(), self.ws_var.get(), self.events, self.log)
        self.monitor.start()
        self.btn_pause["text"] = "一時停止"
        self._set_running(True)
        self.st_conn.set("接続中…")

    def stop(self):
        if self.monitor:
            self.monitor.send("stop")

    def _cmd(self, c: str):
        if self.monitor:
            self.monitor.send(c)

    def toggle_pause(self):
        if not self.monitor:
            return
        self._cmd("resume" if self.monitor.paused else "pause")

    def delete_all(self):
        if messagebox.askyesno(APP_NAME, "このシートの QRSync が作った QR をすべて削除します。\n"
                                         "（手で貼った図形は削除しません）\n監視は一時停止します。よろしいですか？"):
            self._cmd("delete_all")

    def open_config(self):
        p = self.config_path
        if not os.path.exists(p):
            messagebox.showinfo(APP_NAME, f"{p} がありません。")
            return
        try:
            os.startfile(p)  # type: ignore[attr-defined]  # Windows 既定のエディタで開く
        except AttributeError:
            subprocess.Popen(["xdg-open", str(p)])
        messagebox.showinfo(APP_NAME, "設定の変更は QRSync を再起動すると反映されます。")

    def on_close(self):
        if self.monitor and self.monitor.is_alive():
            self.monitor.send("stop")
            self.monitor.join(timeout=5)
        self.root.destroy()

    # ---------- イベント受信 ----------
    def _pump(self):
        while True:
            try:
                line = self.log_q.get_nowait()
            except queue.Empty:
                break
            self.log_lines.append(line)
            self._render_log = True
        if getattr(self, "_render_log", False):
            self.txt["state"] = "normal"
            self.txt.delete("1.0", "end")
            self.txt.insert("end", "\n".join(self.log_lines))
            self.txt.see("end")
            self.txt["state"] = "disabled"
            self._render_log = False
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            self._on_event(ev)
        self.root.after(200, self._pump)

    def _on_event(self, ev: dict):
        t = ev.get("type")
        if t == "status":
            if ev.get("connected"):
                self.st_conn.set(f"監視中: {ev['workbook']} / {ev['sheet']}")
            if "paused" in ev:
                self.btn_pause["text"] = "再開" if ev["paused"] else "一時停止"
                base = self.st_conn.get().replace("（一時停止中）", "")
                self.st_conn.set(base + ("（一時停止中）" if ev["paused"] else ""))
        elif t == "result":
            r = ev["result"]
            self.n_done += r.changed
            self.n_err += r.errors
            self.st_last.set(f"最終更新: {ev['time']}")
            self.st_cnt.set(f"処理件数: {self.n_done}　エラー件数: {self.n_err}")
            if r.skipped_protected:
                self.st_conn.set("シート保護中のため更新していません")
        elif t == "busy":
            self.st_last.set(f"Excel 入力中のため待機: {ev['time']}")
        elif t == "disconnected":
            self.st_conn.set(f"停止: {ev['message']}（ブックを開き直して「監視開始」で再接続）")
        elif t == "error":
            self.n_err += 1
            self.st_cnt.set(f"処理件数: {self.n_done}　エラー件数: {self.n_err}")
            if ev.get("fatal"):
                messagebox.showerror(APP_NAME, ev["message"])
        elif t == "stopped":
            self._set_running(False)
            if not self.st_conn.get().startswith("停止"):
                self.st_conn.set("停止中")
            self.monitor = None


def run_gui(cfg: dict, logger: logging.Logger, config_path=None) -> int:
    root = tk.Tk()
    App(root, cfg, logger, config_path)
    root.mainloop()
    return 0


def show_fatal(msg: str) -> None:
    try:
        r = tk.Tk()
        r.withdraw()
        messagebox.showerror(APP_NAME, msg)
        r.destroy()
    except Exception:
        pass


if __name__ == "__main__":  # pragma: no cover
    run_gui(load_config(), logging.getLogger("qrsync"))
