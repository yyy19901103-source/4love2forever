"""テスト共通の部品（conftest.py は使わない: リポジトリ内の他アプリのテストと衝突させないため）。"""

import io
import os
import shutil
import sys
import zipfile

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

CONFIG_DIR = os.path.join(APP_DIR, "config")


def copy_config(tmp_path):
    d = tmp_path / "config"
    shutil.copytree(CONFIG_DIR, d)
    return str(d)


def engine_available() -> bool:
    try:
        import voicevox_core  # noqa
    except Exception:
        return False
    from vrd.engine import missing_parts

    return not missing_parts(os.path.join(APP_DIR, "engine"))


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def _sp(ph_type, paragraphs):
    ph = f'<p:ph type="{ph_type}"/>' if ph_type != "body-default" else '<p:ph idx="1"/>'
    paras = "".join(
        "<a:p>" + "".join(f"<a:r><a:t>{t}</a:t></a:r>" if t != "<br/>" else "<a:br/>" for t in p) + "</a:p>"
        for p in paragraphs)
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="2" name="x"/><p:cNvSpPr/><p:nvPr>{ph}</p:nvPr></p:nvSpPr>'
            f'<p:txBody><a:bodyPr/>{paras}</p:txBody></p:sp>')


def make_pptx(slides):
    """slides: [(title, [notes の段落（run のリスト）] or None, hidden)] から最小限の .pptx を作る。
    スライドの並びは presentation.xml の順（ファイル名の順とは逆にして、順序の扱いを試す）。"""
    buf = io.BytesIO()
    n = len(slides)
    with zipfile.ZipFile(buf, "w") as z:
        ids = "".join(f'<p:sldId id="{256 + i}" r:id="rId{i + 1}"/>' for i in range(n))
        z.writestr("ppt/presentation.xml", f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>')
        rels = "".join(f'<Relationship Id="rId{i + 1}" Type="{R}/slide" Target="slides/slide{n - i}.xml"/>' for i in range(n))
        z.writestr("ppt/_rels/presentation.xml.rels", f'<Relationships xmlns="{REL}">{rels}</Relationships>')
        for i, (title, notes, hidden) in enumerate(slides):
            k = n - i
            show = ' show="0"' if hidden else ""
            z.writestr(f"ppt/slides/slide{k}.xml",
                       f'<p:sld xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"{show}><p:cSld><p:spTree>'
                       f'{_sp("title", [[title]]) if title else ""}</p:spTree></p:cSld></p:sld>')
            if notes is not None:
                z.writestr(f"ppt/slides/_rels/slide{k}.xml.rels",
                           f'<Relationships xmlns="{REL}"><Relationship Id="rId9" Type="{R}/notesSlide" '
                           f'Target="../notesSlides/notesSlide{k}.xml"/></Relationships>')
                z.writestr(f"ppt/notesSlides/notesSlide{k}.xml",
                           f'<p:notes xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>'
                           f'{_sp("sldImg", [[""]])}{_sp("body", notes)}{_sp("sldNum", [["9"]])}'
                           f'</p:spTree></p:cSld></p:notes>')
    return buf.getvalue()
