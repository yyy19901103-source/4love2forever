"""音声合成の部品（VOICEVOX CORE・ONNX Runtime・読みの辞書・音声モデル）を準備する。

使い方:
    python tools/setup_engine.py              … 自動で取得。ネットに直接出られなければブラウザ方式に切り替え
    python tools/setup_engine.py --browser    … 最初からブラウザ方式（ブラウザでダウンロード → 自動で回収）
    python tools/setup_engine.py --models 0,2,n0  … 音声モデルを選んで準備（番号は README 参照）
    python tools/setup_engine.py --urls       … ダウンロード先の一覧を表示するだけ

ブラウザ方式:
    downloads\\download_links.html をブラウザで開き、ファイルをダウンロードしてもらう。
    ダウンロードフォルダ（と downloads フォルダ）を見張り、名前と大きさが合うファイルを自動で回収する。
    社内プロキシ（自動構成スクリプト）で Python からは出られないが、ブラウザなら出られる PC 向け。
"""

from __future__ import annotations

import argparse
import html
import os
import re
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
DICT_TGZ = f"{DICT_NAME}.tar.gz"
FILES = {
    WHEEL: (f"{GH}/VOICEVOX/voicevox_core/releases/download/{CORE_VERSION}/{WHEEL}",
            2022868 if WIN else 1864660),
    ORT: (f"{GH}/VOICEVOX/onnxruntime-builder/releases/download/voicevox_onnxruntime-{ORT_VERSION}/{ORT}",
          5414881 if WIN else 8214849),
    DICT_TGZ: (f"{GH}/r9y9/open_jtalk/releases/download/v1.11.1/{DICT_TGZ}", 23646843),
}
VVM_SIZES = {
    "0": 59308488, "1": 60571189, "2": 59308683, "3": 63346737, "4": 59304904, "5": 57611312, "6": 59304854,
    "7": 58326212, "8": 59304782, "9": 58328935, "10": 58327087, "11": 61687324, "12": 59305189, "13": 61686018,
    "14": 66281498, "15": 67265793, "16": 59303880, "17": 59304258, "18": 62519486, "19": 60021787,
    "20": 60535324, "21": 63195138, "22": 63409684, "23": 60022581, "24": 60024319, "25": 60022590,
    "n0": 75175864,
}
VVM_DOCS = {"README.txt": 27621, "TERMS.txt": 15990}
LIB = "voicevox_onnxruntime.dll" if WIN else f"libvoicevox_onnxruntime.so.{ORT_VERSION}"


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


# ---------------------------------------------------------------- 何が必要か
def wheel_installed() -> bool:
    try:
        from importlib.metadata import version

        return version("voicevox_core") == CORE_VERSION
    except Exception:
        return False


def needed_files(names: list, skip_wheel: bool = False) -> list:
    """まだ用意できていないファイル [(名前, URL, 大きさ)]。downloads に正しい大きさで置いてあれば済みとみなす。"""
    out = []
    if not skip_wheel and not wheel_installed():
        out.append((WHEEL,) + FILES[WHEEL])
    if not os.path.exists(os.path.join(ENGINE, "runtime", "lib", LIB)):
        out.append((ORT,) + FILES[ORT])
    if not os.path.exists(os.path.join(ENGINE, DICT_NAME, "sys.dic")):
        out.append((DICT_TGZ,) + FILES[DICT_TGZ])
    vdir = os.path.join(ENGINE, "vvms")
    for doc, size in VVM_DOCS.items():
        if not _ok(os.path.join(vdir, doc), size):
            out.append((doc, vvm_url(doc), size))
    for n in names:
        f = f"{n}.vvm"
        if not _ok(os.path.join(vdir, f), VVM_SIZES[n]):
            out.append((f, vvm_url(f), VVM_SIZES[n]))
    return [x for x in out if not _ok(os.path.join(DOWNLOADS, x[0]), x[2])]


def _ok(path: str, size: int) -> bool:
    return os.path.isfile(path) and os.path.getsize(path) == size


# ---------------------------------------------------------------- 直接ダウンロード（Python から）
def can_reach(url: str, timeout: float = 10) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout):
            return True
    except Exception:
        return False


def download(url: str, dst: str, size: int | None, tries: int = 3):
    if os.path.exists(dst) and (size is None or os.path.getsize(dst) == size):
        print(f"  済: {os.path.basename(dst)}")
        return
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    last_err = None
    for attempt in range(1, tries + 1):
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
    try:
        os.remove(tmp)
    except OSError:
        pass
    raise RuntimeError(f"{os.path.basename(dst)} をダウンロードできませんでした: {last_err}")


# ---------------------------------------------------------------- ブラウザ方式
def user_download_dirs() -> list:
    """ブラウザの保存先になりやすいフォルダ。VRD_WATCH_DIR（; 区切り）で上書きできる（テスト用）。"""
    env = os.environ.get("VRD_WATCH_DIR")
    if env:
        return [d for d in env.split(os.pathsep) if d]
    dirs = []
    if WIN:
        try:
            import winreg

            key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                v, _ = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")
                dirs.append(os.path.expandvars(v))
        except Exception:
            pass
    dirs.append(os.path.join(os.path.expanduser("~"), "Downloads"))
    out = []
    for d in dirs:
        d = os.path.normpath(d)
        if os.path.isdir(d) and d not in out:
            out.append(d)
    return out


def _variants(name: str):
    """ブラウザが付ける重複番号（README (1).txt など）も同じファイルとみなす。"""
    stem, ext = (name[:-7], ".tar.gz") if name.endswith(".tar.gz") else os.path.splitext(name)
    return re.compile(r"^" + re.escape(stem) + r"(?: ?\(\d+\))?" + re.escape(ext) + r"$", re.IGNORECASE)


def collect(needed: list, dirs: list) -> list:
    """dirs から名前と大きさが合うファイルを downloads へ移す。まだ無いものを返す。"""
    os.makedirs(DOWNLOADS, exist_ok=True)
    rest = []
    listing = {}
    for d in dirs:
        try:
            listing[d] = os.listdir(d)
        except OSError:
            listing[d] = []
    for name, url, size in needed:
        dst = os.path.join(DOWNLOADS, name)
        if _ok(dst, size):
            continue
        pat = _variants(name)
        found = False
        for d in dirs:
            for fn in listing[d]:
                p = os.path.join(d, fn)
                if pat.match(fn) and _ok(p, size) and os.path.normpath(p) != os.path.normpath(dst):
                    try:
                        shutil.move(p, dst)
                        found = True
                    except OSError:
                        pass  # ブラウザがまだ掴んでいる → 次回
                    break
            if found:
                break
        if not found and not _ok(dst, size):
            rest.append((name, url, size))
    return rest


def write_links_html(needed: list, path: str):
    total = sum(s for _, _, s in needed)
    rows = "\n".join(
        f'<tr><td><input type="checkbox" id="c{i}"></td>'
        f'<td><a href="{html.escape(u)}" data-i="{i}">{html.escape(n)}</a></td>'
        f'<td class="r">{s / 1e6:,.1f} MB</td></tr>'
        for i, (n, u, s) in enumerate(needed))
    body = f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"><title>音声部品のダウンロード</title>
<style>
body{{font-family:"Meiryo UI","Yu Gothic UI",sans-serif;margin:24px;color:#333;max-width:900px}}
h1{{font-size:20px}} .r{{text-align:right}} table{{border-collapse:collapse;margin-top:12px}}
td,th{{border-bottom:1px solid #ddd;padding:4px 10px}} a.done{{color:#999}}
button{{font-size:16px;padding:8px 18px;margin-right:8px}} .note{{background:#fff7e0;padding:10px 14px;border-radius:6px}}
</style></head><body>
<h1>音声部品のダウンロード（{len(needed)} 個・合計 約 {total / 1e9:.2f} GB）</h1>
<div class="note">
<b>手順</b>：<br>
1. 下の「全部ダウンロード」を押します（ブラウザが「複数ファイルのダウンロード」の許可を求めたら<b>許可</b>）。<br>
　うまく始まらないファイルは、名前をクリックすると 1 個ずつダウンロードできます。<br>
2. 保存先は<b>いつもの「ダウンロード」フォルダのままで構いません</b>。<br>
3. 黒い画面が、ダウンロードできたファイルを自動で回収して先に進みます（このページは閉じて構いません）。<br>
※ 「一般的にダウンロードされていません」等の警告が出たら「保存」を選んでください（VOICEVOX 公式の配布物です）。
</div>
<p><button id="all">全部ダウンロード</button><span id="msg"></span></p>
<table><tr><th>済</th><th>ファイル</th><th>大きさ</th></tr>
{rows}
</table>
<script>
const links=[...document.querySelectorAll('a[data-i]')];
function mark(a){{a.classList.add('done');document.getElementById('c'+a.dataset.i).checked=true;}}
links.forEach(a=>a.addEventListener('click',()=>mark(a)));
document.getElementById('all').onclick=async()=>{{
  for(let k=0;k<links.length;k++){{
    document.getElementById('msg').textContent=' 開始中… '+(k+1)+' / '+links.length;
    links[k].click();
    await new Promise(r=>setTimeout(r,1500));
  }}
  document.getElementById('msg').textContent=' すべて開始しました。黒い画面で進み具合を確認できます。';
}};
</script></body></html>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)


def open_in_browser(path: str):
    if os.environ.get("VRD_NO_OPEN"):
        return
    try:
        if WIN:
            os.startfile(path)  # noqa
        else:
            import webbrowser

            webbrowser.open("file://" + path)
    except Exception as e:  # noqa
        print(f"  ブラウザを開けませんでした（{e}）。次のファイルを手で開いてください: {path}")


def browser_mode(needed: list, poll: float = 2.0, timeout: float | None = None) -> bool:
    dirs = user_download_dirs() + [DOWNLOADS]
    page = os.path.join(DOWNLOADS, "download_links.html")
    rest = collect(needed, dirs)
    if not rest:
        return True
    write_links_html(rest, page)
    print("\n===== ブラウザ方式に切り替えます =====")
    print(f"  ブラウザでダウンロード用のページを開きます: {page}")
    print("  ページの「全部ダウンロード」を押してください（保存先はいつものダウンロードフォルダで可）。")
    print("  見張っているフォルダ:")
    for d in dirs:
        print(f"    {d}")
    print("  ダウンロードできたファイルから自動で回収します。やめるときは Ctrl+C。\n")
    open_in_browser(page)
    total = len(needed)
    t0 = time.time()
    last = None
    try:
        while rest:
            rest = collect(rest, dirs)
            msg = f"  回収済み {total - len(rest)} / {total}"
            if rest:
                msg += f"（待ち: {rest[0][0]}{' ほか' if len(rest) > 1 else ''}）"
            if msg != last:
                print("\r" + msg.ljust(70), end="", flush=True)
                last = msg
            if not rest:
                break
            if timeout is not None and time.time() - t0 > timeout:
                print()
                return False
            time.sleep(poll)
    except KeyboardInterrupt:
        print("\n  中断しました。続きは setup.bat の再実行で再開できます（回収済みのファイルは残ります）。")
        return False
    print("\n  すべてそろいました。")
    return True


# ---------------------------------------------------------------- 取得（自動 → ブラウザ）
def acquire(needed: list, force_browser: bool = False) -> bool:
    if not needed:
        return True
    rest = collect(needed, user_download_dirs())  # 先に手で落としたファイルがあれば使う
    if not rest:
        return True
    if not force_browser:
        print("  インターネットへの直接接続を確認中…")
        if can_reach(rest[0][1]):
            try:
                for name, url, size in list(rest):
                    download(url, os.path.join(DOWNLOADS, name), size)
                return True
            except Exception as e:  # noqa
                print(f"  直接ダウンロードできませんでした: {e}")
        else:
            print("  直接は接続できません（社内プロキシ等）。")
        rest = [x for x in rest if not _ok(os.path.join(DOWNLOADS, x[0]), x[2])]
    return browser_mode(rest)


# ---------------------------------------------------------------- 展開・配置（downloads からのみ）
def _safe_members(tf: tarfile.TarFile, prefix: str):
    for m in tf.getmembers():
        name = m.name.replace("\\", "/")
        if name.startswith("/") or ".." in name.split("/") or not (m.isfile() or m.isdir()):
            continue
        if name.startswith(prefix):
            yield m


def _local(name: str) -> str:
    p = os.path.join(DOWNLOADS, name)
    size = FILES[name][1]
    if not _ok(p, size):
        raise RuntimeError(f"{name} がありません（{DOWNLOADS} に置いてください）")
    return p


def install_wheel():
    if wheel_installed():
        print(f"  済: voicevox_core {CORE_VERSION}")
        return
    r = subprocess.call([sys.executable, "-m", "pip", "install", "--no-index", "--force-reinstall", _local(WHEEL)])
    if r != 0:
        raise RuntimeError("voicevox_core のインストールに失敗しました。")


def install_runtime():
    out = os.path.join(ENGINE, "runtime")
    if os.path.exists(os.path.join(out, "lib", LIB)):
        print("  済: ONNX Runtime")
        return
    path = _local(ORT)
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
    path = _local(DICT_TGZ)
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
    items = list(VVM_DOCS.items()) + [(f"{n}.vvm", VVM_SIZES[n]) for n in names]
    for f, size in items:
        dst = os.path.join(out, f)
        if _ok(dst, size):
            continue
        src = os.path.join(DOWNLOADS, f)
        if not _ok(src, size):
            raise RuntimeError(f"{f} がありません（{DOWNLOADS} に置いてください）")
        shutil.move(src, dst)
    print(f"  済: 音声モデル {len(names)}個（{out}）")


def url_list(names: list) -> list:
    lines = [f"{FILES[k][0]}" for k in FILES]
    lines += [vvm_url(d) for d in VVM_DOCS] + [vvm_url(f"{n}.vvm") for n in names]
    return lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="音声合成の部品を準備します")
    ap.add_argument("--models", default="all", help="音声モデルの番号（例: 0,2,n0）。all = 全部")
    ap.add_argument("--urls", action="store_true", help="ダウンロード先の一覧を表示するだけ")
    ap.add_argument("--browser", action="store_true", help="最初からブラウザでダウンロードする")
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
        need = needed_files(names, a.skip_wheel)
        if need:
            print(f"[0/4] ファイルの取得（{len(need)}個・約 {sum(s for _, _, s in need) / 1e9:.2f} GB）")
            if not acquire(need, a.browser):
                print("\n[エラー] ファイルがそろいませんでした。setup.bat を再実行すると続きから再開します。")
                return 1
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
        print(f"  {os.path.join(DOWNLOADS, 'URLS.txt')} の各URLをブラウザで取得し、")
        print(f"  {DOWNLOADS} に置いてから setup.bat を再実行してください。")
        return 1
    # 展開済みの圧縮ファイルは消して容量を節約（.whl は残す）
    for k in (ORT, DICT_TGZ):
        p = os.path.join(DOWNLOADS, k)
        if os.path.exists(p):
            os.remove(p)
    print(f"\n準備が完了しました: {ENGINE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
