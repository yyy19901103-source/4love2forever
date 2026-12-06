"""ローカル Web サーバー（標準ライブラリのみ。127.0.0.1 だけで待ち受け、外部通信なし）。"""

from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlparse

from . import __version__
from .config import (DEFAULT_PARAMS, PARAM_RANGES, ConfigError, clean_params, clean_preset, parse_rule, parse_word,
                     save_json, save_rules, save_words)
from .engine import EngineError
from .pptx import PptxError, extract_notes
from .textproc import split_sentences
from .voices import build_catalog, style_index
from .wavutil import concat

MAX_JSON = 20 * 1024 * 1024
MAX_PPTX = 300 * 1024 * 1024
MAX_ITEMS = 3000

VOICEVOX_NOTICE = ("この音声は VOICEVOX（https://voicevox.hiroshiba.jp/）で作成しました。"
                   "音声を使うときは、下記のクレジットを表記し、各キャラクターの利用規約に従ってください。")


class App:
    def __init__(self, cfg, engine, web_dir: str):
        self.cfg = cfg
        self.engine = engine
        self.web_dir = web_dir
        self._cat_lock = threading.Lock()
        self._catalog = None

    # ------------------------------------------------------------ 声
    def catalog(self) -> list:
        if self.engine.status != "ready":
            return []
        with self._cat_lock:
            if self._catalog is None:
                self._catalog = build_catalog(self.engine.speakers, self.cfg.terms, self.cfg.stats,
                                              bool(self.cfg.settings.get("corporate_use", True)))
            return self._catalog

    def check_style(self, style_id) -> int:
        try:
            sid = int(style_id)
        except (TypeError, ValueError):
            raise EngineError("声が選ばれていません。")
        idx = style_index(self.catalog())
        if sid not in idx:
            raise EngineError(f"声（番号 {sid}）が見つかりません。")
        sp, _st = idx[sid]
        if not sp["usable"]:
            raise EngineError(f"「{sp['name']}」は企業での利用に事前確認が必要な声のため、使えない設定です"
                              "（settings.json の corporate_use）。")
        return sid

    def credits_for(self, style_ids) -> list:
        idx = style_index(self.catalog())
        out = []
        for sid in style_ids:
            if sid in idx and idx[sid][0]["credit"] not in out:
                out.append(idx[sid][0]["credit"])
        return out

    # ------------------------------------------------------------ 状態
    def state(self) -> dict:
        e = self.engine
        s = self.cfg.settings
        return {
            "version": __version__,
            "engine": {"status": e.status, "error": e.error, "load_sec": round(e.load_sec, 1), "threads": e.threads,
                       "dict_errors": e.dict_errors},
            "voices": self.catalog(),
            "presets": self.cfg.presets,
            "my_presets": self.cfg.my_presets,
            "default_params": DEFAULT_PARAMS,
            "param_ranges": PARAM_RANGES,
            "settings": {"corporate_use": bool(s.get("corporate_use", True)),
                         "max_sentence_chars": int(s.get("max_sentence_chars", 120)),
                         "max_text_chars": int(s.get("max_text_chars", 50000)),
                         "sample_text": s.get("sample_text", "")},
            "dictionary": [w.to_row() for w in self.cfg.words],
            "replace": [r.to_row() for r in self.cfg.rules],
            "warnings": self.cfg.warnings,
        }

    # ------------------------------------------------------------ 合成
    def synth_item(self, it: dict) -> tuple:
        sid = self.check_style(it.get("style_id"))
        text = str(it.get("text", ""))[:2000]
        kana = str(it.get("kana", "") or "")[:2000]
        offsets = it.get("offsets") if isinstance(it.get("offsets"), list) else None
        return self.engine.synth(sid, text=text, kana=kana, params=it.get("params"), offsets=offsets)

    def export_block(self, items: list) -> tuple:
        if len(items) > MAX_ITEMS:
            raise EngineError(f"文が多すぎます（{MAX_ITEMS}文まで）。")
        wavs, gaps, used = [], [], []
        for it in items:
            wav, _k, _sec = self.synth_item(it)
            wavs.append(wav)
            p = clean_params(it.get("params"))
            g = it.get("gap", p["gap"])
            try:
                g = max(0.0, min(10.0, float(g)))
            except (TypeError, ValueError):
                g = p["gap"]
            gaps.append(g)
            used.append(int(it.get("style_id")))
        if gaps:
            gaps[-1] = 0.0
        return concat(wavs, gaps) if wavs else b"", used

    # ------------------------------------------------------------ 保存
    def save_dictionary(self, rows: list) -> dict:
        words, errors, seen = [], [], set()
        for i, r in enumerate(rows, start=1):
            if not isinstance(r, dict) or not (str(r.get("表記", "")).strip() or str(r.get("読み", "")).strip()):
                continue  # 空の行
            try:
                w = parse_word({k: str(v) for k, v in r.items()}, i, "読み辞書")
            except ConfigError as e:
                errors.append(str(e).replace("読み辞書 ", ""))
                continue
            if w.surface in seen:
                errors.append(f"{i}行目: 「{w.surface}」が重複しています")
                continue
            seen.add(w.surface)
            words.append(w)
        if errors:
            return {"ok": False, "message": "保存できません:\n" + "\n".join(errors)}
        save_words(self.cfg.file("dictionary.csv"), words)
        self.cfg.words = words
        bad = self.engine.set_dictionary(words)
        msg = f"読み辞書を保存しました（{len(words)}語）。"
        if bad:
            msg += "\n次の語は登録できませんでした: " + "、".join(f"{s}（{why}）" for s, why in bad)
        weak = self.engine.check_words([w for w in words if w.surface not in {b[0] for b in bad}])
        if weak:
            msg += ("\n次の語は、登録どおりに読まれていません。「優先度」を上げてください（最大10）: "
                    + "、".join(f"{s}（今は「{got}」）" for s, got in weak))
        return {"ok": not bad and not weak, "message": msg, "dictionary": [w.to_row() for w in words],
                "weak": [s for s, _ in weak]}

    def save_replace(self, rows: list) -> dict:
        rules, errors = [], []
        for i, r in enumerate(rows, start=1):
            if not isinstance(r, dict) or not str(r.get("置換前", "")):
                continue
            try:
                rules.append(parse_rule({k: str(v) for k, v in r.items()}, i, "置換ルール"))
            except ConfigError as e:
                errors.append(str(e).replace("置換ルール ", ""))
        if errors:
            return {"ok": False, "message": "保存できません:\n" + "\n".join(errors)}
        save_rules(self.cfg.file("replace.csv"), rules)
        self.cfg.rules = rules
        self.engine.set_rules(rules)
        return {"ok": True, "message": f"置換ルールを保存しました（{len(rules)}件）。",
                "replace": [r.to_row() for r in rules]}

    def save_presets(self, presets: list) -> dict:
        clean = [x for x in (clean_preset(p) for p in presets[:200]) if x]
        save_json(self.cfg.file("my_presets.json"), clean)
        self.cfg.my_presets = clean
        return {"ok": True, "message": f"マイプリセットを保存しました（{len(clean)}件）。", "my_presets": clean}


def safe_name(s: str, default: str) -> str:
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", str(s or "")).strip(" ._")
    return (s or default)[:60]


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "VoiceReader/" + __version__

        def log_message(self, fmt, *args):
            pass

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

        def _read_body(self, limit: int) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > limit:
                raise ValueError(f"データが大きすぎます（{limit // 1024 // 1024}MBまで）")
            return self.rfile.read(n) if n > 0 else b""

        def _download(self, data: bytes, ctype: str, name: str):
            ascii_name = re.sub(r"[^A-Za-z0-9_.-]", "_", name)
            self._send(200, data, ctype, {"Content-Disposition": f"attachment; filename=\"{ascii_name}\""})

        def do_GET(self):
            p = urlparse(self.path).path
            try:
                if p == "/api/state":
                    return self._json(app.state())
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

        def do_POST(self):
            p = urlparse(self.path).path
            try:
                if p == "/api/pptx":
                    slides = extract_notes(self._read_body(MAX_PPTX))
                    return self._json({"ok": True, "slides": slides})
                data = json.loads(self._read_body(MAX_JSON).decode("utf-8") or "{}")
                if p == "/api/split":
                    text = str(data.get("text", ""))
                    limit = int(app.cfg.settings.get("max_text_chars", 50000))
                    if len(text) > limit:
                        return self._json({"ok": False, "message": f"文章が長すぎます（{limit}文字まで）。"})
                    return self._json({"ok": True, "sentences": split_sentences(
                        text, int(app.cfg.settings.get("max_sentence_chars", 120)))})
                if p == "/api/synth":
                    t0 = time.time()
                    wav, kana, sec = app.synth_item(data)
                    return self._send(200, wav, "audio/wav", {"X-Kana": quote(kana), "X-Sec": f"{sec:.3f}",
                                                              "X-Synth-Sec": f"{time.time() - t0:.3f}"})
                if p == "/api/phrases":
                    sid = app.check_style(data.get("style_id"))
                    res = app.engine.phrases_json(sid, str(data.get("text", ""))[:2000], str(data.get("kana", ""))[:2000])
                    res["ok"] = True
                    return self._json(res)
                if p == "/api/export":
                    wav, _used = app.export_block(list(data.get("items") or []))
                    if not wav:
                        return self._json({"ok": False, "message": "読み上げる文がありません。"})
                    return self._download(wav, "audio/wav", safe_name(data.get("file"), "yomiage") + ".wav")
                if p == "/api/export_zip":
                    buf = io.BytesIO()
                    used_all = []
                    blocks = list(data.get("blocks") or [])
                    index = ["番号\tファイル\tスライド"]
                    # ZIP 内のファイル名は英数字だけにする（古い Windows の展開で日本語名が化けないように）
                    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                        for i, b in enumerate(blocks, start=1):
                            wav, used = app.export_block(list(b.get("items") or []))
                            used_all += used
                            fname = f"slide{i:02d}.wav"
                            if wav:
                                z.writestr(fname, wav)
                            index.append(f"{i}\t{fname if wav else '（ノートなし）'}\t{str(b.get('name') or '')[:80]}")
                        credits = app.credits_for(used_all)
                        z.writestr("credits.txt", (VOICEVOX_NOTICE + "\r\n\r\n" + "\r\n".join(credits) + "\r\n")
                                   .encode("utf-8-sig"))
                        z.writestr("slides.txt", ("\r\n".join(index) + "\r\n").encode("utf-8-sig"))
                    return self._download(buf.getvalue(), "application/zip", safe_name(data.get("file"), "slides") + ".zip")
                if p == "/api/dictionary":
                    return self._json(app.save_dictionary(list(data.get("rows") or [])))
                if p == "/api/replace":
                    return self._json(app.save_replace(list(data.get("rows") or [])))
                if p == "/api/presets":
                    return self._json(app.save_presets(list(data.get("presets") or [])))
                return self._json({"ok": False, "message": "不明な要求です。"}, 404)
            except (EngineError, ConfigError, PptxError, ValueError) as e:
                return self._json({"ok": False, "message": str(e)}, 400)
            except Exception as e:  # noqa
                return self._json({"ok": False, "message": f"内部エラー: {type(e).__name__}: {e}"}, 500)

    return Handler


def serve(app: App, host: str, port: int):
    last = None
    for p in range(port, port + 20):
        try:
            httpd = ThreadingHTTPServer((host, p), make_handler(app))
            httpd.daemon_threads = True
            return httpd, f"http://127.0.0.1:{p}/"
        except OSError as e:
            last = e
    raise OSError(f"ポート {port}〜{port + 19} がすべて使用中です: {last}")
