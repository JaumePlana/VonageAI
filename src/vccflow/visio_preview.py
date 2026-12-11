"""A rough PNG of a Visio page, to check a drawing's layout where Visio is not installed.

Meant for the pages `plan-to-visio` draws: those shapes carry their outline, text block and connector paths
as values. Shapes that take them from a stencil's master (the user's own designs) are drawn only as far as
their own cells go. Text is wrapped to the shape's text block, as Visio does, but spacing is approximate.
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from PIL import Image, ImageDraw, ImageFont

from .visio import NS, REL_ID


def _num(el: ET.Element, name: str, default: float | None = None) -> float | None:
    c = el.find(f"v:Cell[@N='{name}']", NS)
    v = c.get("V") if c is not None else None
    return float(v) if v and re.fullmatch(r"-?[\d.]+(e-?\d+)?", v) else default


def _str(el: ET.Element, name: str) -> str | None:
    c = el.find(f"v:Cell[@N='{name}']", NS)
    return c.get("V") if c is not None else None


def _font(points: float, dpi: int) -> ImageFont.ImageFont:
    for name in ("calibri.ttf", "Calibri.ttf", "carlito-regular.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, max(1, round(points / 72 * dpi)))
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(dr: ImageDraw.ImageDraw, text: str, font, width: float) -> str:
    """Lines broken between words (or inside a word longer than the width) to fit that many pixels."""
    out = []
    for line in text.split("\n"):
        row = ""
        for word in line.split(" "):
            candidate = f"{row} {word}" if row else word
            if not row or dr.textlength(candidate, font=font) <= width:
                row = candidate
                continue
            out.append(row)
            row = word
        while row and dr.textlength(row, font=font) > width and len(row) > 1:  # a word too long: cut it
            cut = len(row)
            while cut > 1 and dr.textlength(row[:cut], font=font) > width:
                cut -= 1
            out.append(row[:cut])
            row = row[cut:]
        out.append(row)
    return "\n".join(out)


def _page(z: zipfile.ZipFile, name: str | None) -> tuple[str, ET.Element, float, float]:
    pages = ET.fromstring(z.read("visio/pages/pages.xml"))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("visio/pages/_rels/pages.xml.rels"))}
    found = pages.findall("v:Page", NS)
    names = [p.get("NameU") or p.get("Name") for p in found]
    for pg, n in zip(found, names):
        if name is None or name in (pg.get("NameU"), pg.get("Name")):
            sheet = pg.find("v:PageSheet", NS)
            w = _num(sheet, "PageWidth", 8.5) if sheet is not None else 8.5
            h = _num(sheet, "PageHeight", 11.0) if sheet is not None else 11.0
            xml = ET.fromstring(z.read("visio/pages/" + rels[pg.find("v:Rel", NS).get(REL_ID)]))
            return n, xml, w, h
    raise ValueError(f"No page '{name}' (pages: {', '.join(names)})")


def render(path: Path, out: Path, page: str | None = None, dpi: int = 60,
           crop: tuple[float, float, float, float] | None = None) -> tuple[str, tuple[int, int]]:
    """Draw a page (the first by default) into a PNG at that many pixels per inch. crop: left, top, right,
    bottom in inches from the page's top left corner. Returns the page's name and the image size."""
    with zipfile.ZipFile(path) as z:
        name, root, pw, ph = _page(z, page)
    x0, y0, x1, y1 = crop or (0.0, 0.0, pw, ph)
    img = Image.new("RGB", (max(1, int((x1 - x0) * dpi)), max(1, int((y1 - y0) * dpi))), "white")
    dr = ImageDraw.Draw(img)
    fonts: dict[float, ImageFont.ImageFont] = {}

    def font(size_in: float):
        points = round(size_in * 72, 1)
        if points not in fonts:
            fonts[points] = _font(points, dpi)
        return fonts[points]

    def at(x: float, y: float) -> tuple[float, float]:  # Visio's y points up
        return (x - x0) * dpi, (ph - y - y0) * dpi

    shapes = root.findall("v:Shapes/v:Shape", NS)
    connectors = [s for s in shapes if _num(s, "BeginX") is not None]
    for s in shapes:  # in the page's order: Visio's z-order
        if _num(s, "BeginX") is not None:
            continue
        px, py, w, h = (_num(s, n) for n in ("PinX", "PinY", "Width", "Height"))
        if None in (px, py, w, h):
            continue
        left, bottom = px - _num(s, "LocPinX", w / 2), py - _num(s, "LocPinY", h / 2)
        fill = _str(s, "FillForegnd") if _str(s, "FillPattern") in ("1", None) and _str(s, "FillForegnd") else None
        fill = fill if fill and fill.startswith("#") else None
        line = None if _str(s, "LinePattern") == "0" else "black"
        for i, g in enumerate(s.findall("v:Section[@N='Geometry']", NS)):
            pts = [at(left + (_num(r, "X") or 0), bottom + (_num(r, "Y") or 0)) for r in g.findall("v:Row", NS)]
            if len(pts) < 2:
                continue
            if i == 0 and len(pts) > 2:
                dr.polygon(pts, fill=fill, outline=line)
            elif line:
                dr.line(pts, fill=line)
        t = s.find("v:Text", NS)
        text = "".join(t.itertext()).strip("\n") if t is not None else ""
        if not text:
            continue
        char = s.find("v:Section[@N='Character']/v:Row", NS)
        colour = _str(char, "Color") if char is not None else None
        colour = colour if colour and colour.startswith("#") else "#000000"
        f = font(_num(char, "Size", 10 / 72) if char is not None else 10 / 72)
        tw = _num(s, "TxtWidth", w)
        tx = left + _num(s, "TxtPinX", w / 2) - _num(s, "TxtLocPinX", tw / 2)
        ty = bottom + _num(s, "TxtPinY", h / 2)
        align = s.find("v:Section[@N='Paragraph']/v:Row/v:Cell[@N='HorzAlign']", NS)
        flush_left = align is not None and align.get("V") == "0"
        margin = 4 / 72  # Visio's default text margins
        # Font sizes are whole pixels: widen the text block by as much as the font was rounded up.
        exact = (_num(char, "Size", 10 / 72) if char is not None else 10 / 72) * dpi
        text = _wrap(dr, text, f, max(1.0, (tw - 2 * margin) * dpi * max(1.0, max(1, round(exact)) / exact)))
        top_aligned = _str(s, "VerticalAlign") == "0"
        x = tx + margin if flush_left else tx + tw / 2
        y = (bottom + h - margin) if top_aligned else ty
        dr.multiline_text(at(x, y), text, fill=colour, font=f, spacing=2,
                          anchor=("l" if flush_left else "m") + ("a" if top_aligned else "m"),
                          align="left" if flush_left else "center")
    for s in connectors:
        bx, by = _num(s, "BeginX"), _num(s, "BeginY")
        pts = [at(bx + (_num(r, "X") or 0), by + (_num(r, "Y") or 0))
               for r in s.findall("v:Section[@N='Geometry']/v:Row", NS)]
        if len(pts) < 2:
            pts = [at(bx, by), at(_num(s, "EndX", bx), _num(s, "EndY", by))]
        dr.line(pts, fill="black", width=1)
        ex, ey = pts[-1]
        dr.ellipse((ex - 3, ey - 3, ex + 3, ey + 3), fill="black")  # the arrow's end
        t = s.find("v:Text", NS)
        text = "".join(t.itertext()).strip() if t is not None else ""
        if text:
            char = s.find("v:Section[@N='Character']/v:Row", NS)
            f = font(_num(char, "Size", 8 / 72) if char is not None else 8 / 72)
            pos = at(bx + _num(s, "TxtPinX", 0), by + _num(s, "TxtPinY", 0))
            dr.rectangle(dr.multiline_textbbox(pos, text, font=f, anchor="mm", align="center"), fill="white")
            dr.multiline_text(pos, text, fill="#0000c0", font=f, anchor="mm", align="center")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    return name, img.size
