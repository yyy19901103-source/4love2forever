"""PowerPoint（.pptx）からスライドごとの「ノート」を取り出す。標準ライブラリのみ。

ノート欄に書いた原稿を、スライドのナレーションとして読み上げるために使う。
"""

from __future__ import annotations

import io
import posixpath
import zipfile
import xml.etree.ElementTree as ET

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
NOTES_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide"
MAX_XML = 20 * 1024 * 1024


class PptxError(Exception):
    pass


def _read_xml(z: zipfile.ZipFile, name: str):
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_XML:
        raise PptxError(f"{name} が大きすぎます")
    return ET.fromstring(z.read(name))


def _rels(z: zipfile.ZipFile, part: str) -> dict:
    d, b = posixpath.split(part)
    root = _read_xml(z, posixpath.join(d, "_rels", b + ".rels"))
    out = {}
    if root is None:
        return out
    for r in root.findall("rel:Relationship", NS):
        target = r.get("Target", "")
        if r.get("TargetMode") == "External":
            continue
        full = posixpath.normpath(posixpath.join(d, target)) if not target.startswith("/") else target.lstrip("/")
        out[r.get("Id")] = (r.get("Type", ""), full)
    return out


def _paragraphs(shape) -> list:
    out = []
    t_tag, br_tag = f"{{{NS['a']}}}t", f"{{{NS['a']}}}br"
    for p in shape.iter(f"{{{NS['a']}}}p"):
        buf = []
        for child in p:
            if child.tag == br_tag:
                buf.append("\n")  # 段落内の改行
            else:
                buf.extend(x.text or "" for x in child.iter(t_tag))
        out.append("".join(buf))
    return out


def _ph_type(sp) -> str | None:
    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", NS)
    if ph is None:
        return None
    return ph.get("type", "body")


def extract_notes(data: bytes) -> list:
    """[{"index": 1始まり, "title": タイトル, "notes": ノートの文章}] をスライド順に返す。"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise PptxError("PowerPoint（.pptx）ファイルではありません。古い .ppt の場合は .pptx で保存し直してください。")
    with z:
        pres = _read_xml(z, "ppt/presentation.xml")
        if pres is None:
            raise PptxError("PowerPoint（.pptx）ファイルではありません。")
        rels = _rels(z, "ppt/presentation.xml")
        slides = []
        for i, sid in enumerate(pres.findall("p:sldIdLst/p:sldId", NS), start=1):
            rid = sid.get(f"{{{NS['r']}}}id")
            if rid not in rels:
                continue
            part = rels[rid][1]
            sld = _read_xml(z, part)
            title = ""
            if sld is not None:
                for sp in sld.iter(f"{{{NS['p']}}}sp"):
                    if _ph_type(sp) in ("title", "ctrTitle"):
                        title = " ".join(t for t in _paragraphs(sp) if t).strip()
                        break
            notes = ""
            for typ, target in _rels(z, part).values():
                if typ == NOTES_REL:
                    nroot = _read_xml(z, target)
                    if nroot is not None:
                        texts = []
                        for sp in nroot.iter(f"{{{NS['p']}}}sp"):
                            if _ph_type(sp) == "body":
                                texts.extend(_paragraphs(sp))
                        notes = "\n".join(texts).strip()
                    break
            hidden = sld is not None and sld.get("show") == "0"
            slides.append({"index": i, "title": title, "notes": notes, "hidden": hidden})
        return slides
