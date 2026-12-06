"""ローカル Web サーバー（標準ライブラリのみ。外部通信なし）。

画面（web/index.html）はブラウザで http://127.0.0.1:<port>/ を開いて使う。
マイクはブラウザから取得し、音声データだけをこのサーバーへ送る（PC 内で完結）。
"""

from __future__ import annotations

import json
import mimetypes
import os
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import numpy as np

from . import __version__, paths
from .worklog import fmt_time

MAX_BODY = 16000 * 4 * 120  # 48kHz float32 でも 40 秒程度は入る余裕（約7.7MB）


class App:
    """サーバーが使う部品の入れ物。"""

    def __init__(self, config, classifier, worklog, recognizer, web_dir: str):
        self.config = config
        self.classifier = classifier
        self.worklog = worklog
        self.recognizer = recognizer
        self.web_dir = web_dir

    # --------------------------------------------------------------- 処理本体
    def process_text(self, text: str, ts=None, source="text", asr_sec=None, audio_sec=None) -> dict:
        cls = self.classifier.classify(text)
        return self.worklog.apply(cls, ts=ts, source=source, asr_sec=asr_sec, audio_sec=audio_sec)

    def process_audio(self, samples: np.ndarray, sample_rate: int, ts=None) -> dict:
        s = self.config.settings
        audio_sec = len(samples) / float(sample_rate) if sample_rate else 0.0
        if audio_sec < float(s["min_audio_sec"]):
            return {"ok": False, "message": "録音が短すぎます。ボタンを押したまま話してください。", "text": ""}
        rms = float(np.sqrt(np.mean(np.square(samples)))) if len(samples) else 0.0
        if rms < float(s["min_audio_rms"]):
            return {"ok": False, "message": "音が小さすぎます。マイクの接続・音量を確認してください。", "text": "",
                    "rms": rms}
        max_n = int(float(s["max_audio_sec"]) * sample_rate)
        samples = samples[:max_n]
        t0 = time.time()
        text = self.recognizer.recognize(samples, sample_rate)
        asr_sec = time.time() - t0
        if s.get("save_audio"):
            self._save_wav(samples, sample_rate, ts)
        if len(text) < 2:
            return {"ok": False, "message": f"聞き取れませんでした（認識結果: 「{text}」）。もう一度話してください。",
                    "text": text, "asr_sec": asr_sec}
        res = self.process_text(text, ts=ts, source="voice", asr_sec=asr_sec, audio_sec=audio_sec)
        res["text"] = text
        res["asr_sec"] = round(asr_sec, 3)
        res["audio_sec"] = round(audio_sec, 2)
        return res

    def _save_wav(self, samples, sr, ts):
        d = os.path.join(self.worklog.output_dir, "audio")
        os.makedirs(d, exist_ok=True)
        name = time.strftime("%Y%m%d_%H%M%S", time.localtime(ts or time.time())) + ".wav"
        pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        with wave.open(os.path.join(d, name), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(int(sr))
            w.writeframes(pcm)

    def state(self) -> dict:
        snap = self.worklog.snapshot()
        r = self.recognizer
        snap.update({
            "version": __version__,
            "asr": {"status": r.status, "error": r.error, "hotwords": r.hotwords_used, "load_sec": round(r.load_sec, 1)},
            "tasks": [t.to_dict() for t in self.config.tasks],
            "categories": [c.to_dict() for c in self.config.categories] + [self.config.unclassified_category.to_dict()],
            "work_category_key": self.config.work_category.key,
            "warnings": self.config.warnings,
            "ptt_key": self.config.settings.get("ptt_key", "Space"),
            "min_confidence": self.config.settings["min_confidence"],
        })
        return snap


def _client_ts(headers) -> float | None:
    """ブラウザが送る録音開始時刻（ms）。サーバー時刻と 10 分以上ずれていたら使わない。"""
    v = headers.get("X-Start-Time")
    if not v:
        return None
    try:
        ts = float(v) / 1000.0
    except ValueError:
        return None
    return ts if abs(ts - time.time()) < 600 else None


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "VoiceWorkLog/" + __version__

        def log_message(self, fmt, *args):  # コンソールを静かに保つ
            pass

        # ------------------------------------------------------------ 応答
        def _send(self, code: int, body: bytes, ctype: str, extra=None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _read_body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("データが大きすぎます")
            return self.rfile.read(n) if n > 0 else b""

        def _read_json(self) -> dict:
            b = self._read_body()
            return json.loads(b.decode("utf-8")) if b else {}

        # ------------------------------------------------------------ GET
        def do_GET(self):
            p = urlparse(self.path).path
            try:
                if p == "/api/state":
                    return self._json(app.state())
                if p == "/api/download":
                    path = app.worklog.rows_csv_path()
                    if not os.path.exists(path):
                        return self._json({"ok": False, "message": "まだ記録がありません。"}, 404)
                    with open(path, "rb") as f:
                        data = f.read()
                    name = os.path.basename(path)
                    return self._send(200, data, "text/csv; charset=utf-8",
                                      {"Content-Disposition": f'attachment; filename="{name}"'})
                if p == "/":
                    p = "/index.html"
                full = os.path.normpath(os.path.join(app.web_dir, p.lstrip("/")))
                if not full.startswith(os.path.normpath(app.web_dir) + os.sep) or not os.path.isfile(full):
                    return self._send(404, b"not found", "text/plain")
                ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                with open(full, "rb") as f:
                    return self._send(200, f.read(), ctype)
            except Exception as e:  # noqa
                return self._json({"ok": False, "message": f"内部エラー: {e}"}, 500)

        # ------------------------------------------------------------ POST
        def do_POST(self):
            p = urlparse(self.path).path
            try:
                if p == "/api/audio":
                    sr = int(self.headers.get("X-Sample-Rate") or 0)
                    if not 8000 <= sr <= 192000:
                        return self._json({"ok": False, "message": "サンプリング周波数が不正です"}, 400)
                    body = self._read_body()
                    samples = np.frombuffer(body[: len(body) // 4 * 4], dtype="<f4").astype(np.float32)
                    if app.recognizer.status != "ready":
                        return self._json({"ok": False, "message": "音声認識の準備中です。少し待ってから話してください。"
                                           if app.recognizer.status == "loading" else
                                           "音声認識が使えません: " + app.recognizer.error})
                    return self._json(app.process_audio(samples, sr, ts=_client_ts(self.headers)))

                data = self._read_json()
                if p == "/api/text":
                    text = str(data.get("text", "")).strip()
                    if not text:
                        return self._json({"ok": False, "message": "文字が空です。"})
                    res = app.process_text(text, source="text")
                    res["text"] = text
                    return self._json(res)
                if p == "/api/action":
                    return self._json(_action(app, data))
                if p == "/api/worker":
                    app.worklog.set_worker(str(data.get("name", "")))
                    return self._json({"ok": True})
                if p == "/api/undo":
                    return self._json(app.worklog.undo())
                if p == "/api/correct":
                    cat = app.config.category_by_key(str(data.get("key", "")))
                    if cat is None:
                        return self._json({"ok": False, "message": "区分が見つかりません。"})
                    return self._json(app.worklog.correct(str(data.get("id", "")), cat))
                return self._json({"ok": False, "message": "不明な要求です。"}, 404)
            except Exception as e:  # noqa
                return self._json({"ok": False, "message": f"内部エラー: {type(e).__name__}: {e}"}, 500)

    return Handler


def _action(app: App, data: dict) -> dict:
    """画面のボタン操作（音声と同じ状態遷移を通す）。"""
    from .classifier import Classification

    kind = data.get("event")
    if kind not in ("START", "PAUSE", "RESUME", "END"):
        return {"ok": False, "message": "操作が不正です。"}
    task = app.config.task_by_code(str(data.get("task", ""))) if data.get("task") else None
    cat = app.config.category_by_key(str(data.get("category", ""))) if data.get("category") else None
    label = {"START": "開始", "PAUSE": "中断", "RESUME": "再開", "END": "終了"}[kind]
    text = f"[ボタン] {task.name + ' ' if task else ''}{cat.minor_name + ' ' if cat else ''}{label}"
    cls = Classification(text, "", kind, [], None, 0.0, [], False, None, [], [])
    return app.worklog.apply(cls, source="button", forced_event=kind, forced_category=cat, forced_task=task)


def serve(app: App, host: str, port: int):
    """空いているポートを探して起動し、(server, url) を返す。"""
    last = None
    for p in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer((host, p), make_handler(app))
            httpd.daemon_threads = True
            return httpd, f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{p}/"
        except OSError as e:
            last = e
    raise OSError(f"ポート {port}〜{port + 19} がすべて使用中です: {last}")


__all__ = ["App", "serve", "make_handler", "fmt_time", "paths"]
