"""音声作業記録 起動スクリプト（EXE の入口）。

使い方:
    python app.py            … 起動してブラウザを開く
    python app.py --no-browser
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
    # EXE をダブルクリックで起動した場合、エラー表示がすぐ消えないようにする
    if "--self-test" in sys.argv:
        sys.exit(code)  # build_exe.bat から呼ばれるので止めない
    if getattr(sys, "frozen", False) or os.environ.get("VWL_PAUSE_ON_ERROR"):
        try:
            input("\nEnter キーで終了します...")
        except EOFError:
            pass
    sys.exit(code)


def _already_running(host: str, port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=1.5) as r:
            return "asr" in json.loads(r.read().decode("utf-8"))
    except Exception:
        return False


def self_test() -> int:
    """EXE が配布先で動くかの確認。成功なら 0。"""
    import numpy as np

    from vwl import paths
    from vwl.asr import Recognizer
    from vwl.classifier import Classifier
    from vwl.config import load_config

    print(f"[self-test] フォルダ: {paths.base_dir()}")
    cfg = load_config()
    print(f"[self-test] 設定OK: 区分{len(cfg.categories)}件 / 作業{len(cfg.tasks)}件")
    clf = Classifier(cfg)
    c = clf.classify("クレーン待ちで作業中断")
    assert c.event == "PAUSE" and c.category is not None, "判定テスト失敗"
    print(f"[self-test] 判定OK: 「クレーン待ちで作業中断」→ {c.category.label}")
    from vwl import reading

    print(f"[self-test] {reading.status()}")
    c2 = clf.classify("しじまちでちゅうだん")
    assert c2.category is not None and c2.category.minor_name == "指示待ち", "読み照合テスト失敗"
    print("[self-test] 読み照合OK: 「しじまちでちゅうだん」→ 指示待ち")
    import tempfile

    rec = Recognizer(cfg.settings, clf.hotwords(), tempfile.mkdtemp(prefix="vwl_"))
    rec.start()
    if not rec.wait_ready(600):
        print(f"[self-test] 音声認識NG: {rec.error}")
        return 1
    t = np.linspace(0, 1, 16000, dtype=np.float32)
    rec.recognize((0.05 * np.sin(2 * np.pi * 440 * t)).astype(np.float32), 16000)
    print(f"[self-test] 音声認識OK（読込 {rec.load_sec:.1f}秒, ホットワード {rec.hotwords_used}語）")
    if not os.path.isfile(paths.path("web", "index.html")):
        print("[self-test] web/index.html がありません")
        return 1
    print("[self-test] すべてOK")
    return 0


def main(argv=None) -> int:
    # Windows のコンソールで日本語が化けないように
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass

    ap = argparse.ArgumentParser(description="音声作業記録（オフライン）")
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--self-test", action="store_true", help="設定・モデル・判定の動作確認だけして終了（EXE作成時に使用）")
    args = ap.parse_args(argv)
    if args.self_test:
        return self_test()

    from vwl import __version__, paths
    from vwl.asr import Recognizer
    from vwl.classifier import Classifier
    from vwl.config import ConfigError, load_config
    from vwl.server import App, serve
    from vwl.worklog import WorkLog

    print(f"音声作業記録 v{__version__}")
    print(f"フォルダ: {paths.base_dir()}")
    try:
        cfg = load_config()
    except ConfigError as e:
        print(f"\n[設定エラー] {e}")
        _pause_exit(2)
    for w in cfg.warnings:
        print(f"[注意] {w}")
    from vwl import reading

    print(reading.init())

    s = cfg.settings
    host = s["host"]
    port = args.port or int(s["port"])
    url_main = f"http://127.0.0.1:{port}/"
    if _already_running(host, port):
        print(f"すでに起動しています。ブラウザで開きます: {url_main}")
        if s.get("open_browser", True) and not args.no_browser:
            webbrowser.open(url_main)
        return 0

    out_dir = s["output_dir"]
    if not os.path.isabs(out_dir):
        out_dir = paths.path(out_dir)
    classifier = Classifier(cfg)
    worklog = WorkLog(cfg, out_dir)
    recognizer = Recognizer(s, classifier.hotwords(), out_dir)
    recognizer.start()
    app = App(cfg, classifier, worklog, recognizer, paths.path("web"))

    try:
        httpd, url = serve(app, host, port)
    except OSError as e:
        print(f"\n[起動エラー] {e}")
        _pause_exit(3)

    print(f"画面: {url}")
    print(f"記録の保存先: {out_dir}")
    print("音声認識モデルを読み込み中...（初回は数十秒かかることがあります）")

    def report_ready():
        recognizer.wait_ready(timeout=600)
        if recognizer.status == "ready":
            print(f"音声認識 準備完了（{recognizer.load_sec:.1f}秒, ホットワード {recognizer.hotwords_used}語）")
        else:
            print(f"[音声認識エラー] {recognizer.error}")
            print("  → 文字入力・ボタン操作は使えます。setup.bat を実行してモデルを準備してください。")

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
