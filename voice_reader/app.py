"""やさしい読み上げ 起動スクリプト（EXE の入口）。

使い方:
    python app.py               … 起動してブラウザを開く
    python app.py --no-browser
    python app.py --self-test   … 部品・声・画面の動作確認（EXE 作成時に使用）
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import traceback
import urllib.request
import webbrowser


def _pause_exit(code: int):
    if "--self-test" in sys.argv:
        sys.exit(code)
    if getattr(sys, "frozen", False) or os.environ.get("VRD_PAUSE_ON_ERROR"):
        try:
            input("\nEnter キーで終了します...")
        except EOFError:
            pass
    sys.exit(code)


def _already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1.5) as r:
            return "engine" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def self_test() -> int:
    from vrd import paths
    from vrd.config import load_config
    from vrd.engine import Engine
    from vrd.server import App
    from vrd.wavutil import duration

    print(f"[self-test] フォルダ: {paths.base_dir()}")
    cfg = load_config()
    print(f"[self-test] 設定OK: 読み辞書{len(cfg.words)}語 / 置換{len(cfg.rules)}件 / プリセット{len(cfg.presets)}件")
    eng = Engine(cfg.settings, cfg.words, cfg.rules)
    eng.start()
    if not eng.wait_ready(600):
        print(f"[self-test] 音声合成NG: {eng.error}")
        return 1
    n_styles = sum(len(s["styles"]) for s in eng.speakers)
    print(f"[self-test] 音声合成OK（準備 {eng.load_sec:.1f}秒, 声 {len(eng.speakers)}人 {n_styles}種類, {eng.threads}スレッド）")
    if eng.dict_errors:
        print(f"[self-test] 読み辞書の登録エラー: {eng.dict_errors}")
        return 1
    app = App(cfg, eng, paths.path("web"))
    cat = app.catalog()
    usable = [st["id"] for sp in cat if sp["usable"] for st in sp["styles"]]
    sid = cfg.presets[0]["style_id"] if cfg.presets else usable[0]
    wav, kana, sec = app.synth_item({"style_id": sid, "text": "遠心圧縮機の吐出圧力は10.5MPaです。"})
    print(f"[self-test] 読み上げOK: {kana}（{duration(wav):.1f}秒）")
    bad = [p["name"] for p in cfg.presets if p["style_id"] not in usable]
    if bad:
        print(f"[self-test] 使えない声のプリセットがあります: {bad}")
        return 1
    if not os.path.isfile(paths.path("web", "index.html")):
        print("[self-test] web/index.html がありません")
        return 1
    print("[self-test] すべてOK")
    return 0


def main(argv=None) -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="やさしい読み上げ（オフライン）")
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--self-test", action="store_true", help="動作確認だけして終了（EXE作成時に使用）")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    from vrd import __version__, paths
    from vrd.config import ConfigError, load_config
    from vrd.engine import Engine
    from vrd.server import App, serve

    print(f"やさしい読み上げ v{__version__}")
    print(f"フォルダ: {paths.base_dir()}")
    try:
        cfg = load_config()
    except ConfigError as e:
        print(f"\n[設定エラー] {e}")
        _pause_exit(2)
    for w in cfg.warnings:
        print(f"[注意] {w}")
    s = cfg.settings
    port = args.port or int(s["port"])
    url_main = f"http://127.0.0.1:{port}/"
    if _already_running(port):
        print(f"すでに起動しています。ブラウザで開きます: {url_main}")
        if s.get("open_browser", True) and not args.no_browser:
            webbrowser.open(url_main)
        return 0

    engine = Engine(s, cfg.words, cfg.rules)
    engine.start()
    app = App(cfg, engine, paths.path("web"))
    try:
        httpd, url = serve(app, s["host"], port)
    except OSError as e:
        print(f"\n[起動エラー] {e}")
        _pause_exit(3)
    print(f"画面: {url}")
    print("音声合成の準備中...（数秒〜数十秒）")

    def report_ready():
        engine.wait_ready(timeout=600)
        if engine.status == "ready":
            n = sum(len(x["styles"]) for x in engine.speakers)
            print(f"音声合成 準備完了（{engine.load_sec:.1f}秒, 声 {len(engine.speakers)}人 {n}種類）")
            for surf, why in engine.dict_errors:
                print(f"[注意] 読み辞書「{surf}」を登録できませんでした: {why}")
        else:
            print(f"[音声合成エラー] {engine.error}")

    threading.Thread(target=report_ready, daemon=True).start()
    if s.get("open_browser", True) and not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    print("終了するときは、この黒い画面を閉じるか Ctrl+C を押してください。\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        _pause_exit(1)
