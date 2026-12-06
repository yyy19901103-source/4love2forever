"""作業状態の管理（状態遷移）と CSV 出力。

状態: idle（待機） / work（作業中） / loss（ロス中）
- 開始 START  : 開いている区間を閉じ、作業区間を開く
- 中断 PAUSE  : 作業区間を閉じ、ロス区間を開く（区分が無ければ「未分類（要確認）」）
- 再開 RESUME : ロス区間を閉じ、作業区間を開く
- 終了 END    : 開いている区間を閉じて待機
区間が閉じるたびに 1 行の記録（row）ができる。

出力（output/ フォルダ）:
- worklog_YYYYMMDD.csv : 区間の記録（修正・取消のたびに全体を書き直す）
- events_YYYYMMDD.csv  : 発話ごとの判定ログ（精度検証用・追記のみ）
- state.json           : 再起動しても続きから記録するための状態
"""

from __future__ import annotations

import copy
import csv
import datetime as dt
import json
import os
import threading
import time

ROW_COLUMNS = [
    ("id", "記録ID"),
    ("date", "日付"),
    ("worker", "作業者"),
    ("task_code", "作業コード"),
    ("task_name", "作業名"),
    ("major_code", "大区分コード"),
    ("major_name", "大区分名"),
    ("middle_code", "中区分コード"),
    ("middle_name", "中区分名"),
    ("minor_code", "小区分コード"),
    ("minor_name", "小区分名"),
    ("path", "区分パス"),
    ("start", "開始時刻"),
    ("end", "終了時刻"),
    ("minutes", "時間_分"),
    ("start_text", "開始発話"),
    ("end_text", "終了発話"),
    ("confidence", "判定信頼度"),
    ("needs_review", "要確認"),
    ("corrected", "修正済"),
]

EVENT_COLUMNS = [
    ("time", "時刻"),
    ("worker", "作業者"),
    ("source", "入力"),
    ("text", "発話"),
    ("event", "判定イベント"),
    ("category", "判定区分"),
    ("confidence", "区分信頼度"),
    ("task", "判定作業"),
    ("action", "処理結果"),
    ("asr_sec", "認識時間_秒"),
    ("audio_sec", "音声長_秒"),
]

EVENT_JP = {"START": "開始", "PAUSE": "中断", "RESUME": "再開", "END": "終了", "UNKNOWN": "不明"}
TIME_FMT = "%Y-%m-%d %H:%M:%S"


def fmt_time(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime(TIME_FMT)


def parse_time(s: str) -> float:
    return dt.datetime.strptime(s, TIME_FMT).timestamp()


def day_of(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%Y%m%d")


class FileLockedError(Exception):
    """CSV が Excel などで開かれていて書き込めない。"""


class WorkLog:
    def __init__(self, config, output_dir: str, clock=time.time):
        self.config = config
        self.output_dir = output_dir
        self.clock = clock
        self.lock = threading.RLock()
        os.makedirs(output_dir, exist_ok=True)
        self.state = {
            "worker": "",
            "task": None,  # {"code","name"}
            "mode": "idle",
            "open": None,  # 開いている区間
            "next_id": 1,
            "day": day_of(clock()),
        }
        self.rows: list = []  # 当日の記録
        self.undo_stack: list = []
        self.pending_write = False  # Excel で開かれて書けなかった
        self.last_error = ""
        self._load()

    # ------------------------------------------------------------------ 永続化
    def _state_path(self):
        return os.path.join(self.output_dir, "state.json")

    def _rows_path(self, day: str):
        return os.path.join(self.output_dir, f"worklog_{day}.csv")

    def _events_path(self, day: str):
        return os.path.join(self.output_dir, f"events_{day}.csv")

    def _load(self):
        p = self._state_path()
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as f:
                    saved = json.load(f)
                self.state.update(saved)
            except (OSError, ValueError):
                pass  # 壊れていたら新規
        today = day_of(self.clock())
        self.state["day"] = today
        self.rows = self._read_rows(today)
        if self.rows:
            self.state["next_id"] = max(self.state["next_id"], max(int(r["id"]) for r in self.rows) + 1)

    def _read_rows(self, day: str) -> list:
        p = self._rows_path(day)
        if not os.path.exists(p):
            return []
        rows = []
        with open(p, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                rows.append({k: r.get(jp, "") for k, jp in ROW_COLUMNS})
        return rows

    def _save_state(self):
        p = self._state_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)

    def _write_rows(self):
        """当日分の CSV を書き直す。Excel で開いていて書けなければ保留して次回再試行。"""
        day = self.state["day"]
        p = self._rows_path(day)
        tmp = p + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow([jp for _, jp in ROW_COLUMNS])
                for r in self.rows:
                    w.writerow([r.get(k, "") for k, _ in ROW_COLUMNS])
            os.replace(tmp, p)
            self.pending_write = False
            self.last_error = ""
        except PermissionError:
            self.pending_write = True
            self.last_error = (
                f"{os.path.basename(p)} が他のアプリ（Excel等）で開かれているため保存できません。"
                "閉じると次の記録時に自動で保存されます（記録はアプリ内に保持しています）。"
            )
            try:
                os.remove(tmp)
            except OSError:
                pass

    def _append_event(self, ev: dict):
        p = self._events_path(day_of(self.clock()))
        new = not os.path.exists(p)
        try:
            with open(p, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
                w = csv.writer(f)
                if new:
                    w.writerow([jp for _, jp in EVENT_COLUMNS])
                w.writerow([ev.get(k, "") for k, _ in EVENT_COLUMNS])
        except PermissionError:
            self.last_error = f"{os.path.basename(p)} が開かれているため判定ログを書けませんでした。"

    def _rollover(self, now: float):
        """日付が変わったら当日の記録を切り替える（開いている区間は継続）。"""
        today = day_of(now)
        if today != self.state["day"]:
            if self.pending_write:
                self._write_rows()
            self.state["day"] = today
            self.rows = self._read_rows(today)
            self.undo_stack.clear()

    # ------------------------------------------------------------------ 区間
    def _open(self, kind: str, category, ts: float, text: str, confidence: float, needs_review: bool):
        task = self.state["task"]
        self.state["open"] = {
            "kind": kind,
            "category": category.to_dict(),
            "start": ts,
            "start_text": text,
            "confidence": confidence,
            "needs_review": needs_review,
            "task": copy.deepcopy(task),
        }
        self.state["mode"] = kind

    def _close(self, ts: float, text: str):
        o = self.state["open"]
        if not o:
            return None
        start = o["start"]
        end = max(ts, start)
        minutes = round((end - start) / 60.0, 1)
        task = o.get("task") or {"code": "", "name": "(作業未選択)"}
        c = o["category"]
        path = (
            f"{task['name']}/{c['major_code']}.{c['major_name']}/"
            f"{c['middle_code']}：{c['middle_name']}/{c['minor_code']}：{c['minor_name']}/{minutes:g}分"
        )
        row = {
            "id": str(self.state["next_id"]),
            "date": dt.datetime.fromtimestamp(start).strftime("%Y-%m-%d"),
            "worker": self.state["worker"],
            "task_code": task["code"],
            "task_name": task["name"],
            "major_code": c["major_code"],
            "major_name": c["major_name"],
            "middle_code": c["middle_code"],
            "middle_name": c["middle_name"],
            "minor_code": c["minor_code"],
            "minor_name": c["minor_name"],
            "path": path,
            "start": fmt_time(start),
            "end": fmt_time(end),
            "minutes": f"{minutes:g}",
            "start_text": o["start_text"],
            "end_text": text,
            "confidence": f"{o['confidence']:.2f}",
            "needs_review": "1" if o["needs_review"] else "",
            "corrected": "1" if o.get("corrected") else "",
        }
        self.state["next_id"] += 1
        self.state["open"] = None
        self.state["mode"] = "idle"
        if day_of(start) == self.state["day"]:
            self.rows.append(row)
        else:
            # 日をまたいだ区間は開始日のファイルへ追記
            old = self._read_rows(day_of(start))
            old.append(row)
            saved_rows, saved_day = self.rows, self.state["day"]
            self.rows, self.state["day"] = old, day_of(start)
            self._write_rows()
            self.rows, self.state["day"] = saved_rows, saved_day
        return row

    def _snapshot(self):
        self.undo_stack.append((copy.deepcopy(self.state), copy.deepcopy(self.rows)))
        del self.undo_stack[:-30]

    # ------------------------------------------------------------------ 操作
    def set_worker(self, name: str):
        with self.lock:
            self.state["worker"] = (name or "").strip()[:40]
            self._save_state()

    def apply(self, cls, ts: float | None = None, source: str = "voice", asr_sec=None, audio_sec=None,
              forced_event: str | None = None, forced_category=None, forced_task=None) -> dict:
        """判定結果（Classification）を状態に反映する。戻り値は画面表示用の dict。"""
        with self.lock:
            now = self.clock()
            ts = now if ts is None else ts
            self._rollover(now)
            self._snapshot()
            cfg = self.config
            min_conf = float(cfg.settings["min_confidence"])

            event = forced_event or cls.event
            category = forced_category or cls.category
            conf = 1.0 if forced_category else cls.category_confidence
            task = forced_task or cls.task
            mode = self.state["mode"]
            closed = []
            msg = ""
            changed = True

            # 状態を見た補正: ロス中に「待ちが終わった」→ 終了ではなく再開
            if event == "END" and mode == "loss" and category is not None and not forced_event:
                event = "RESUME"

            if event == "START":
                if task is not None:
                    self.state["task"] = {"code": task.code, "name": task.name}
                if self.state["task"] is None:
                    msg = "作業が分かりません。「A作業開始」のように作業名を言うか、作業ボタンを押してください。"
                    changed = False
                else:
                    r = self._close(ts, cls.text)
                    if r:
                        closed.append(r)
                    self._open("work", cfg.work_category, ts, cls.text, 1.0, False)
                    msg = f"{self.state['task']['name']} を開始しました。"

            elif event == "PAUSE":
                if task is not None and self.state["task"] is None:
                    self.state["task"] = {"code": task.code, "name": task.name}
                r = self._close(ts, cls.text)
                if r:
                    closed.append(r)
                if category is None:
                    category, conf = cfg.unclassified_category, 0.0
                review = conf < min_conf or (cls.category_fuzzy and not forced_category)
                self._open("loss", category, ts, cls.text, conf, review)
                msg = f"中断：{category.minor_name}" + ("（要確認）" if review else "")

            elif event == "RESUME":
                if mode == "loss":
                    o = self.state["open"]
                    # 中断時は理由不明 → 再開時の発話から区分を補う（例: 「クレーン空いたので再開」）
                    if (o["category"]["middle_code"] == cfg.unclassified_category.middle_code
                            and o["category"]["major_code"] == cfg.unclassified_category.major_code
                            and category is not None):
                        o["category"] = category.to_dict()
                        o["confidence"] = conf
                        o["needs_review"] = conf < min_conf or bool(cls.category_fuzzy)
                    r = self._close(ts, cls.text)
                    closed.append(r)
                    if self.state["task"] is not None:
                        self._open("work", cfg.work_category, ts, cls.text, 1.0, False)
                    msg = f"再開しました（{r['minor_name']} {r['minutes']}分）。"
                elif mode == "idle" and self.state["task"] is not None:
                    self._open("work", cfg.work_category, ts, cls.text, 1.0, False)
                    msg = f"{self.state['task']['name']} を再開しました。"
                else:
                    msg = "作業中のため変更はありません。"
                    changed = False

            elif event == "END":
                r = self._close(ts, cls.text)
                if r:
                    closed.append(r)
                name = self.state["task"]["name"] if self.state["task"] else "作業"
                self.state["task"] = None
                msg = f"{name} を終了しました。" if r else "記録中の作業はありません。"
                changed = bool(r)

            else:
                msg = "区分を判定できませんでした。もう一度、言い方を変えて話すか、ボタンで入力してください。"
                changed = False

            if not changed:
                self.undo_stack.pop()
            else:
                self._save_state()
                if closed or self.pending_write:
                    self._write_rows()

            ev = {
                "time": fmt_time(ts),
                "worker": self.state["worker"],
                "source": source,
                "text": cls.text,
                "event": EVENT_JP.get(event, event),
                "category": category.label if category is not None else "",
                "confidence": f"{conf:.2f}" if category is not None else "",
                "task": task.name if task is not None else "",
                "action": msg,
                "asr_sec": "" if asr_sec is None else f"{asr_sec:.2f}",
                "audio_sec": "" if audio_sec is None else f"{audio_sec:.2f}",
            }
            self._append_event(ev)
            return {
                "ok": changed,
                "event": event,
                "event_jp": EVENT_JP.get(event, event),
                "message": msg,
                "closed_rows": closed,
                "classification": cls.to_dict(),
            }

    def undo(self) -> dict:
        with self.lock:
            if not self.undo_stack:
                return {"ok": False, "message": "取り消せる操作がありません。"}
            state, rows = self.undo_stack.pop()
            self.state, self.rows = state, rows
            self.state["day"] = day_of(self.clock())
            self._save_state()
            self._write_rows()
            self._append_event({"time": fmt_time(self.clock()), "worker": self.state["worker"],
                                "source": "操作", "action": "直前の操作を取り消しました"})
            return {"ok": True, "message": "直前の操作を取り消しました。"}

    def correct(self, row_id: str, category) -> dict:
        """記録済みの行（または記録中の区間 row_id="open"）の区分を修正する。"""
        with self.lock:
            self._snapshot()
            if row_id == "open":
                o = self.state["open"]
                if not o:
                    self.undo_stack.pop()
                    return {"ok": False, "message": "記録中の区間がありません。"}
                o["category"] = category.to_dict()
                o["confidence"] = 1.0
                o["needs_review"] = False
                o["corrected"] = True
                self._save_state()
                return {"ok": True, "message": f"記録中の区分を「{category.minor_name}」に修正しました。"}
            for r in self.rows:
                if r["id"] == str(row_id):
                    r.update({
                        "major_code": category.major_code, "major_name": category.major_name,
                        "middle_code": category.middle_code, "middle_name": category.middle_name,
                        "minor_code": category.minor_code, "minor_name": category.minor_name,
                        "needs_review": "", "corrected": "1",
                    })
                    r["path"] = (
                        f"{r['task_name']}/{category.label}/{r['minutes']}分"
                    )
                    self._write_rows()
                    self._save_state()
                    return {"ok": True, "message": f"記録 {row_id} を「{category.minor_name}」に修正しました。"}
            self.undo_stack.pop()
            return {"ok": False, "message": f"記録 {row_id} が見つかりません。"}

    def snapshot(self) -> dict:
        with self.lock:
            self._rollover(self.clock())
            o = self.state["open"]
            return {
                "worker": self.state["worker"],
                "task": self.state["task"],
                "mode": self.state["mode"],
                "open": o,
                "now": self.clock(),
                "rows": self.rows,
                "pending_write": self.pending_write,
                "error": self.last_error,
                "can_undo": bool(self.undo_stack),
                "day": self.state["day"],
            }

    def rows_csv_path(self) -> str:
        return self._rows_path(self.state["day"])
