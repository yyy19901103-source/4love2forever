"""音声認識モデル（ReazonSpeech Zipformer 日本語, int8）を models/ に準備する。

使い方:
    python tools/setup_model.py                 … ダウンロードして展開（約713MB取得→必要な約160MBだけ残す）
    python tools/setup_model.py <tar.bz2のパス>   … 手元のファイルから展開（ネットに出られないPC向け）

インターネットに出られない PC では、別の PC のブラウザで下記 URL からダウンロードし、
ファイルを models フォルダに置いてから setup.bat を実行してください。
"""

from __future__ import annotations

import os
import shutil
import sys
import tarfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)

from vwl.asr import MODEL_FILES, MODEL_NAME, missing_model_files  # noqa: E402

URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL_NAME}.tar.bz2"
MODELS_DIR = os.path.join(BASE, "models")
TARGET = os.path.join(MODELS_DIR, MODEL_NAME)
TAR_NAME = f"{MODEL_NAME}.tar.bz2"
EXPECTED_SIZE = 713_097_333  # 2026-12-04 時点で取得したファイルの大きさ（実測）
KEEP = set(MODEL_FILES.values()) | {"README.md"}


def _use_os_certificates():
    """社内プロキシのSSL検査（独自証明書）に対応するため、Windowsの証明書ストアを使う。"""
    try:
        import truststore

        truststore.inject_into_ssl()
        return
    except Exception:
        pass
    try:
        from pip._vendor import truststore  # pip に同梱

        truststore.inject_into_ssl()
    except Exception:
        pass


def download(dst: str):
    _use_os_certificates()
    print(f"ダウンロード: {URL}")
    print("（約713MB。社内プロキシがある場合は環境変数 HTTPS_PROXY を設定してください）")
    tmp = dst + ".part"
    with urllib.request.urlopen(URL, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, t0, last = 0, time.time(), 0.0
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if time.time() - last > 1:
                last = time.time()
                pct = f"{done / total * 100:5.1f}%" if total else ""
                speed = done / max(1e-6, time.time() - t0) / 1e6
                print(f"\r  {done / 1e6:7.1f} MB {pct}  {speed:5.1f} MB/s", end="", flush=True)
    print()
    os.replace(tmp, dst)


def extract(tar_path: str):
    size = os.path.getsize(tar_path)
    if size != EXPECTED_SIZE:
        print(f"[注意] ファイルサイズ {size:,} バイト（想定 {EXPECTED_SIZE:,}）。版が違う可能性があります。続行します。")
    print(f"展開: {tar_path}")
    os.makedirs(TARGET, exist_ok=True)
    found = set()
    with tarfile.open(tar_path, "r:bz2") as tf:
        for m in tf:
            name = os.path.basename(m.name)
            if m.isfile() and name in KEEP and os.path.dirname(m.name).endswith(MODEL_NAME):
                src = tf.extractfile(m)
                with open(os.path.join(TARGET, name), "wb") as out:
                    shutil.copyfileobj(src, out)
                found.add(name)
                print(f"  {name}  {m.size / 1e6:.1f} MB")
    miss = missing_model_files(TARGET)
    if miss:
        raise SystemExit(f"[エラー] 必要なファイルが見つかりません: {miss}")


def main():
    if not missing_model_files(TARGET):
        print(f"モデルは準備済みです: {TARGET}")
        return 0
    os.makedirs(MODELS_DIR, exist_ok=True)
    if len(sys.argv) > 1:
        tar_path = sys.argv[1]
    else:
        tar_path = os.path.join(MODELS_DIR, TAR_NAME)
        if not os.path.exists(tar_path):
            try:
                download(tar_path)
            except Exception as e:
                print(f"\n[エラー] ダウンロードできませんでした: {e}")
                print("  別のPCのブラウザで次のURLからダウンロードし、models フォルダに置いてから再実行してください:")
                print(f"  {URL}")
                return 1
    extract(tar_path)
    if len(sys.argv) <= 1:
        try:
            os.remove(tar_path)  # 展開後は不要（容量節約）
        except OSError:
            pass
    print(f"モデルの準備が完了しました: {TARGET}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
