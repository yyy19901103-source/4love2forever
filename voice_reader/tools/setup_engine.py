"""音声合成の部品（VOICEVOX CORE・ONNX Runtime・読みの辞書・音声モデル）を準備する。

使い方:
    python tools/setup_engine.py              … 全部をダウンロードして engine/ に置く（約1.7GB）
    python tools/setup_engine.py --models 0,2,n0  … 音声モデルを選んで準備（番号は README 参照）
    python tools/setup_engine.py --urls       … ダウンロード先の一覧を表示するだけ

インターネットに出られない PC では、別の PC のブラウザで --urls の一覧（downloads\\URLS.txt）から
ファイルを取得し、downloads フォルダに置いてから setup.bat を再実行してください。
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
DOWNLOADS = os.path.join(BASE, "downloads")
ENGINE = os.path.join(BASE, "engine")
GH = "https://github.com"

CORE_VERSION = "0.17.1"
ORT_VERSION = "1.23.2"
VVM_VERSION = "0.17.1"
DICT_NAME = "open_jtalk_dic_utf_8-1.11"

# 2026-12-06 に取得したファイルの大きさ（バイト、実測）。違う場合は版が変わった可能性がある
WIN = sys.platform.startswith("win")
PLAT = "win-x64" if WIN else "linux-x64"
WHEEL = (f"voicevox_core-{CORE_VERSION}-cp310-abi3-win_amd64.whl" if WIN else
         f"voicevox_core-{CORE_VERSION}-cp310-abi3-manylinux_2_34_x86_64.whl")
ORT = f"voicevox_onnxruntime-{PLAT}-{ORT_VERSION}.tgz"
FILES = {
    WHEEL: (f"{GH}/VOICEVOX/voicevox_core/releases/download/{CORE_VERSION}/{WHEEL}",
            2022868 if WIN else 1864660),
    ORT: (f"{GH}/VOICEVOX/onnxruntime-builder/releases/download/voicevox_onnxruntime-{ORT_VERSION}/{ORT}",
          5414881 if WIN else 8214849),
    f"{DICT_NAME}.tar.gz": (f"{GH}/r9y9/open_jtalk/releases/download/v1.11.1/{DICT_NAME}.tar.gz", 23646843),
}
VVM_SIZES = {
    "0": 59308488, "1": 60571189, "2": 59308683, "3": 63346737, "4": 59304904, "5": 57611312, "6": 59304854,
    "7": 58326212, "8": 59304782, "9": 58328935, "10": 58327087, "11": 61687324, "12": 59305189, "13": 61686018,
    "14": 66281498, "15": 67265793, "16": 59303880, "17": 59304258, "18": 62519486, "19": 60021787,
    "20": 60535324, "21": 63195138, "22": 63409684, "23": 60022581, "24": 60024319, "25": 60022590,
    "n0": 75175864,
}
VVM_DOCS = {"README.txt": 27621, "TERMS.txt": 15990}


def vvm_url(name: str) -> str:
    return f"{GH}/VOICEVOX/voicevox_vvm/releases/download/{VVM_VERSION}/{name}"


def _use_os_certificates():
    """社内プロキシの SSL 検査（独自証明書）に対応するため、Windows の証明書ストアを使う。"""
    for mod in ("truststore", "pip._vendor.truststore"):
        try:
            ts = __import__(mod, fromlist=["inject_into_ssl"])
            ts.inject_into_ssl()
            return
        except Exception:
            continue


def download(url: str, dst: str, size: int | None):
    """dst が正しい大きさで既にあれば何もしない。"""
    if os.path.exists(dst) and (size is None or os.path.getsize(dst) == size):
        print(f"  済: {os.path.basename(dst)}")
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    last_err = None
    for attempt in range(1, 4):
        try:
            print(f"  取得: {os.path.basename(dst)}")
            with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0) or (size or 0)
                done, t0, shown = 0, time.time(), 0.0
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if time.time() - shown > 1:
                        shown = time.time()
                        pct = f"{done / total * 100:5.1f}%" if total else ""
                        mbps = done / max(1e-6, time.time() - t0) / 1e6
                        print(f"\r    {done / 1e6:7.1f} MB {pct} {mbps:5.1f} MB/s", end="", flush=True)
            print()
            got = os.path.getsize(tmp)
            if size is not None and got != size:
                raise IOError(f"大きさが違います（{got:,} バイト、想定 {size:,}）")
            os.replace(tmp, dst)
            return
        except Exception as e:  # noqa
            last_err = e
            print(f"\n    失敗（{attempt}回目）: {e}")
            time.sleep(2 * attempt)
    raise RuntimeError(f"{os.path.basename(dst)} をダウンロードできませんでした: {last_err}")


def _safe_members(tf: tarfile.TarFile, prefix: str):
    for m in tf.getmembers():
        name = m.name.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/") or not (m.isfile() or m.isdir()):
            continue
        if name.startswith(prefix):
            yield m


def install_wheel():
    try:
        import voicevox_core  # noqa
        from importlib.metadata import version

        if version("voicevox_core") == CORE_VERSION:
            print(f"  済: voicevox_core {CORE_VERSION}")
            return
    except Exception:
        pass
    path = os.path.join(DOWNLOADS, WHEEL)
    download(FILES[WHEEL][0], path, FILES[WHEEL][1])
    r = subprocess.call([sys.executable, "-m", "pip", "install", "--no-index", "--force-reinstall", path])
    if r != 0:
        raise RuntimeError("voicevox_core のインストールに失敗しました。")


def install_runtime():
    out = os.path.join(ENGINE, "runtime")
    lib = "voicevox_onnxruntime.dll" if WIN else f"libvoicevox_onnxruntime.so.{ORT_VERSION}"
    if os.path.exists(os.path.join(out, "lib", lib)):
        print("  済: ONNX Runtime")
        return
    path = os.path.join(DOWNLOADS, ORT)
    download(FILES[ORT][0], path, FILES[ORT][1])
    top = ORT[:-4] + "/"
    tmp = out + "_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(path, "r:gz") as tf:
        for m in _safe_members(tf, top):
            rel = m.name[len(top):]
            if not rel or m.isdir():
                continue
            dst = os.path.join(tmp, *rel.split("/"))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with tf.extractfile(m) as src, open(dst, "wb") as f:
                shutil.copyfileobj(src, f)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    print("  展開: ONNX Runtime")


def install_dict():
    out = os.path.join(ENGINE, DICT_NAME)
    if os.path.exists(os.path.join(out, "sys.dic")):
        print("  済: 読みの辞書")
        return
    name = f"{DICT_NAME}.tar.gz"
    path = os.path.join(DOWNLOADS, name)
    download(FILES[name][0], path, FILES[name][1])
    tmp = out + "_tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with tarfile.open(path, "r:gz") as tf:
        for m in _safe_members(tf, DICT_NAME + "/"):
            rel = m.name[len(DICT_NAME) + 1:]
            if not rel or m.isdir() or "/" in rel:
                continue
            with tf.extractfile(m) as src, open(os.path.join(tmp, rel), "wb") as f:
                shutil.copyfileobj(src, f)
    shutil.rmtree(out, ignore_errors=True)
    os.replace(tmp, out)
    print("  展開: 読みの辞書")


def install_models(names: list):
    out = os.path.join(ENGINE, "vvms")
    os.makedirs(out, exist_ok=True)
    for doc, size in VVM_DOCS.items():
        download(vvm_url(doc), os.path.join(out, doc), size)
    total = sum(VVM_SIZES[n] for n in names)
    print(f"  音声モデル {len(names)}個（合計 約{total / 1e9:.2f}GB）")
    for n in names:
        f = f"{n}.vvm"
        dst = os.path.join(out, f)
        local = os.path.join(DOWNLOADS, f)  # 手動で置いたファイルがあれば使う
        if not os.path.exists(dst) and os.path.exists(local) and os.path.getsize(local) == VVM_SIZES[n]:
            shutil.move(local, dst)
        download(vvm_url(f), dst, VVM_SIZES[n])


def url_list(names: list) -> list:
    lines = [f"{FILES[k][0]}" for k in FILES]
    lines += [vvm_url(d) for d in VVM_DOCS] + [vvm_url(f"{n}.vvm") for n in names]
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="音声合成の部品を準備します")
    ap.add_argument("--models", default="all", help="音声モデルの番号（例: 0,2,n0）。all = 全部")
    ap.add_argument("--urls", action="store_true", help="ダウンロード先の一覧を表示するだけ")
    ap.add_argument("--skip-wheel", action="store_true", help="voicevox_core のインストールを省く")
    a = ap.parse_args(argv)
    names = list(VVM_SIZES) if a.models == "all" else [x.strip().replace(".vvm", "") for x in a.models.split(",") if x.strip()]
    bad = [n for n in names if n not in VVM_SIZES]
    if bad:
        print(f"[エラー] 不明な音声モデル番号: {bad}（使える番号: {', '.join(VVM_SIZES)}）")
        return 2
    os.makedirs(DOWNLOADS, exist_ok=True)
    urls = url_list(names)
    with open(os.path.join(DOWNLOADS, "URLS.txt"), "w", encoding="utf-8") as f:
        f.write("# 別のPCでダウンロードして、この downloads フォルダに置いてください（.vvm も同じ場所でOK）\n")
        f.write("\n".join(urls) + "\n")
    if a.urls:
        print("\n".join(urls))
        return 0
    _use_os_certificates()
    try:
        if not a.skip_wheel:
            print("[1/4] VOICEVOX CORE（Python 部品）")
            install_wheel()
        print("[2/4] ONNX Runtime（AI の計算部品）")
        install_runtime()
        print("[3/4] 読みの辞書（Open JTalk）")
        install_dict()
        print("[4/4] 音声モデル")
        install_models(names)
    except Exception as e:  # noqa
        print(f"\n[エラー] {e}")
        print("  社内プロキシがある場合は HTTPS_PROXY を設定して再実行してください。")
        print(f"  ネットに出られない場合は、{os.path.join(DOWNLOADS, 'URLS.txt')} の各URLを別のPCで取得し、")
        print(f"  {DOWNLOADS} に置いてから再実行してください。")
        return 1
    # 展開済みの圧縮ファイルは消して容量を節約（.whl/.tgz/.tar.gz）
    for k in FILES:
        p = os.path.join(DOWNLOADS, k)
        if os.path.exists(p) and k != WHEEL:
            os.remove(p)
    print(f"\n準備が完了しました: {ENGINE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
