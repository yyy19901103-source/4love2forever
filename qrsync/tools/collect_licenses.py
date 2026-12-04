"""ビルド時に同梱ライブラリのライセンス文を集めて THIRD_PARTY_LICENSES.txt を作る（オフライン）。

使い方: py tools\\collect_licenses.py <出力ファイル>
インストール済みパッケージの dist-info からライセンスファイルを読むだけで、通信はしない。
"""
import importlib.metadata as md
import platform
import sys
from pathlib import Path

PACKAGES = ["segno", "pywin32", "pyinstaller"]
HEADER = """QRSync 同梱ソフトウェアのライセンス一覧
========================================
このフォルダには以下の第三者ソフトウェアが含まれます。
- Python {py}（PSF License）: Python 本体のライセンスは python.org の LICENSE を参照
- Tcl/Tk（tkinter が使用、BSD 系ライセンス）: tcl/ tk/ フォルダ内の license.terms を参照
- PyInstaller ブートローダ: GPLv2 以降＋例外条項（生成した実行ファイルは任意の条件で配布可）

以下は各パッケージの配布物（dist-info）に含まれるライセンス文です。
"""


def main(out: str) -> int:
    lines = [HEADER.format(py=platform.python_version())]
    for name in PACKAGES:
        try:
            d = md.distribution(name)
        except md.PackageNotFoundError:
            lines.append(f"\n## {name}: 未インストール（同梱されていなければ問題なし）\n")
            continue
        meta = d.metadata
        lines.append(f"\n{'=' * 70}\n## {name} {d.version}\nLicense: {meta.get('License') or '-'}\n")
        for c in meta.get_all("Classifier") or []:
            if c.startswith("License"):
                lines.append(f"Classifier: {c}\n")
        files = [f for f in (d.files or []) if any(k in f.name.upper() for k in ("LICENSE", "COPYING"))]
        for f in files:
            try:
                text = Path(d.locate_file(f)).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            lines.append(f"\n--- {f} ---\n{text}\n")
    Path(out).write_text("".join(lines), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "THIRD_PARTY_LICENSES.txt"))
