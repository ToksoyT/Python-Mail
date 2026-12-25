"""Word / Excel / PowerPoint (OOXML) eklerini önizleme için dönüştürür — saf Python, Office gerekmez.

Ekler güvenilmeyen veridir: bu modül ayrı süreçte çalıştırılır (app.parsing.run_isolated). Makro çalıştırılmaz,
dış bağlantılar izlenmez; sıkıştırma bombasına karşı parça / toplam boyut ve satır / sütun / slayt sınırları vardır.

  docx / pptx -> {"html": str, "images": {cid: png_bytes}, ...}
  xlsx        -> {"sheets": [{"name", "rows": [[str]], "truncated"}], ...}
"""
from __future__ import annotations

import html
import io
import posixpath
import re
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

MAX_PART = 25 * 1024 * 1024         # tek bir XML parçasının açılmış boyutu
MAX_TOTAL = 120 * 1024 * 1024       # okunan toplam açılmış boyut
MAX_IMAGES = 40
MAX_IMAGE_W = 760
MAX_ROWS = 2000
MAX_COLS = 60
MAX_SHEETS = 30
MAX_SLIDES = 150
MAX_PARAS = 20000

OFFICE_EXT = {".docx": "docx", ".docm": "docx", ".dotx": "docx",
              ".xlsx": "xlsx", ".xlsm": "xlsx", ".xltx": "xlsx",
              ".pptx": "pptx", ".pptm": "pptx", ".ppsx": "pptx", ".potx": "pptx"}
LEGACY_EXT = {".doc": "Word", ".xls": "Excel", ".ppt": "PowerPoint", ".rtf": "Word", ".odt": "Word",
              ".ods": "Excel", ".odp": "PowerPoint"}
_MAIN = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
NAMES = {"docx": "Word belgesi", "xlsx": "Excel çalışma kitabı", "pptx": "PowerPoint sunusu"}

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
_S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def office_kind(filename: str, data: bytes = b"") -> str | None:
    """'docx' | 'xlsx' | 'pptx' | None — uzantıdan, yoksa zip içeriğinden."""
    ext = Path(filename or "").suffix.lower()
    if ext in OFFICE_EXT:
        return OFFICE_EXT[ext]
    if data[:4] == b"PK\x03\x04" and ext in ("", ".bin", ".dat"):
        try:
            names = set(zipfile.ZipFile(io.BytesIO(data)).namelist())
        except Exception:  # noqa: BLE001
            return None
        for kind, main in _MAIN.items():
            if main in names:
                return kind
    return None


def legacy_kind(filename: str) -> str | None:
    return LEGACY_EXT.get(Path(filename or "").suffix.lower())


# ---------------------------------------------------------------- güvenli zip okuma
class _Pkg:
    def __init__(self, data: bytes):
        self.z = zipfile.ZipFile(io.BytesIO(data))
        self.names = {i.filename: i for i in self.z.infolist()}
        self.read_total = 0

    def has(self, name):
        return name in self.names

    def read(self, name: str, limit: int = MAX_PART) -> bytes:
        info = self.names.get(name)
        if info is None:
            return b""
        if info.file_size > limit or self.read_total + info.file_size > MAX_TOTAL:
            raise ValueError("Belge önizleme sınırını aşıyor (çok büyük)")
        with self.z.open(info) as fh:
            raw = fh.read(limit + 1)       # bildirilen boyut yalan olabilir
        if len(raw) > limit:
            raise ValueError("Belge önizleme sınırını aşıyor (çok büyük)")
        self.read_total += len(raw)
        return raw

    def xml(self, name: str):
        raw = self.read(name)
        if not raw:
            return None
        if b"<!DOCTYPE" in raw[:2048] or b"<!ENTITY" in raw[:4096]:
            raise ValueError("Güvenli olmayan XML (DTD) içeriyor")
        from xml.etree import ElementTree as ET
        return ET.fromstring(raw)

    def rels(self, part: str) -> dict[str, tuple[str, str]]:
        """{rId: (hedef yol, tür)} — dış bağlantılar 'external' olarak işaretlenir."""
        d, b = posixpath.split(part)
        root = self.xml(posixpath.join(d, "_rels", b + ".rels"))
        out = {}
        if root is None:
            return out
        for r in root.iter(_PR + "Relationship"):
            target, mode = r.get("Target", ""), r.get("TargetMode", "")
            typ = r.get("Type", "").rsplit("/", 1)[-1]
            if mode == "External":
                out[r.get("Id")] = (target, "external:" + typ)
            else:
                path = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join(d, target))
                out[r.get("Id")] = (path, typ)
        return out


class _Images:
    """Gömülü resimleri PNG'ye çevirir (boyut sınırlı); cid -> png."""

    def __init__(self, pkg: _Pkg):
        self.pkg = pkg
        self.out: dict[str, bytes] = {}
        self.by_path: dict[str, str | None] = {}
        self.skipped = 0

    def cid(self, path: str, max_w: int = MAX_IMAGE_W) -> str | None:
        if path in self.by_path:
            return self.by_path[path]
        cid = None
        if len(self.out) < MAX_IMAGES and self.pkg.has(path):
            try:
                cid = self._convert(path, max_w)
            except Exception:  # noqa: BLE001
                cid = None
        else:
            self.skipped += 1
        self.by_path[path] = cid
        return cid

    def _convert(self, path, max_w):
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = 40_000_000
        raw = self.pkg.read(path, 20 * 1024 * 1024)
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.mode not in ("RGB", "RGBA"):
            img = img.convert("RGBA" if "A" in img.mode or "transparency" in img.info else "RGB")
        if img.width > max_w:
            img = img.resize((max_w, max(1, round(img.height * max_w / img.width))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG", compress_level=1)
        cid = f"office{len(self.out)}"
        self.out[cid] = buf.getvalue()
        return cid


def _esc(t: str) -> str:
    return html.escape(t, quote=True)


# ---------------------------------------------------------------- DOCX
def _docx_styles(pkg: _Pkg) -> dict[str, dict]:
    root = pkg.xml("word/styles.xml")
    out = {}
    if root is None:
        return out
    for s in root.iter(_W + "style"):
        sid = s.get(_W + "styleId", "")
        name_el = s.find(_W + "name")
        name = (name_el.get(_W + "val") if name_el is not None else sid or "").lower()
        level = None
        m = re.match(r"(?:heading|başlık)\s*(\d)", name)
        if m:
            level = int(m.group(1))
        elif name == "title" or name == "konu başlığı":
            level = 1
        elif name == "subtitle":
            level = 2
        out[sid] = {"heading": level, "list": "list" in name, "quote": "quote" in name}
    return out


def _docx_numbering(pkg: _Pkg) -> dict[tuple[str, int], str]:
    """(numId, ilvl) -> 'bullet' | 'decimal' ..."""
    root = pkg.xml("word/numbering.xml")
    out = {}
    if root is None:
        return out
    abstract = {}
    for an in root.iter(_W + "abstractNum"):
        aid = an.get(_W + "abstractNumId")
        levels = {}
        for lvl in an.iter(_W + "lvl"):
            fmt = lvl.find(_W + "numFmt")
            levels[int(lvl.get(_W + "ilvl", "0"))] = fmt.get(_W + "val") if fmt is not None else "bullet"
        abstract[aid] = levels
    for num in root.iter(_W + "num"):
        nid = num.get(_W + "numId")
        a = num.find(_W + "abstractNumId")
        if a is None:
            continue
        for ilvl, fmt in abstract.get(a.get(_W + "val"), {}).items():
            out[(nid, ilvl)] = fmt
    return out


def _val(el, tag, attr="val"):
    if el is None:
        return None
    x = el.find(_W + tag)
    if x is None:
        return None
    return x.get(_W + attr, "true")


def _on(v):
    return v is not None and v not in ("0", "false", "off", "none")


def _run_style(rpr) -> tuple[list[str], list[str]]:
    """(açılış etiketleri, css)"""
    tags, css = [], []
    if rpr is None:
        return tags, css
    if _on(_val(rpr, "b")):
        tags.append("b")
    if _on(_val(rpr, "i")):
        tags.append("i")
    u = _val(rpr, "u")
    if u and u != "none":
        tags.append("u")
    if _on(_val(rpr, "strike")) or _on(_val(rpr, "dstrike")):
        tags.append("s")
    va = _val(rpr, "vertAlign")
    if va == "superscript":
        tags.append("sup")
    elif va == "subscript":
        tags.append("sub")
    color = _val(rpr, "color")
    if color and re.fullmatch(r"[0-9A-Fa-f]{6}", color) and color.upper() != "000000":
        css.append(f"color:#{color}")
    hl = _val(rpr, "highlight")
    hl_map = {"yellow": "#FFFF00", "green": "#00FF00", "cyan": "#00FFFF", "magenta": "#FF00FF", "red": "#FF0000",
              "lightGray": "#D3D3D3", "darkGray": "#A9A9A9", "blue": "#0000FF"}
    if hl in hl_map:
        css.append(f"background-color:{hl_map[hl]}")
    sz = _val(rpr, "sz")
    if sz and sz.isdigit() and int(sz) != 22 and int(sz) != 24:
        css.append(f"font-size:{max(6, min(int(sz) / 2, 40)):g}pt")
    return tags, css


class _Docx:
    def __init__(self, pkg: _Pkg):
        self.pkg = pkg
        self.styles = _docx_styles(pkg)
        self.numbering = _docx_numbering(pkg)
        self.rels = pkg.rels("word/document.xml")
        self.images = _Images(pkg)
        self.paras = 0
        self.out: list[str] = []

    def convert(self) -> dict:
        root = self.pkg.xml("word/document.xml")
        if root is None:
            raise ValueError("Belge içeriği bulunamadı")
        body = root.find(_W + "body")
        self._block_children(body if body is not None else root)
        self._close_list()
        truncated = self.paras >= MAX_PARAS
        if truncated:
            self.out.append("<p><i>… belgenin geri kalanı önizlemede gösterilmiyor.</i></p>")
        return {"html": "".join(self.out), "images": self.images.out, "paragraphs": self.paras,
                "truncated": truncated}

    _list_stack: list | None = None

    def _close_list(self, depth: int = 0):
        st = self._list_stack or []
        while len(st) > depth:
            self.out.append(f"</{st.pop()}>")
        self._list_stack = st

    def _block_children(self, parent):
        for el in parent:
            if self.paras >= MAX_PARAS:
                return
            if el.tag == _W + "p":
                self._para(el)
            elif el.tag == _W + "tbl":
                self._close_list()
                self._table(el)
            elif el.tag == _W + "sdt":
                content = el.find(_W + "sdtContent")
                if content is not None:
                    self._block_children(content)

    def _para(self, p):
        self.paras += 1
        ppr = p.find(_W + "pPr")
        style = _val(ppr, "pStyle") or ""
        info = self.styles.get(style, {})
        inner = self._inline(p)
        numpr = ppr.find(_W + "numPr") if ppr is not None else None
        if numpr is not None and _val(numpr, "numId") not in (None, "0"):
            nid = _val(numpr, "numId")
            lvl = int(_val(numpr, "ilvl") or 0)
            fmt = self.numbering.get((nid, lvl), "bullet")
            tag = "ul" if fmt in ("bullet", "none") else "ol"
            st = self._list_stack or []
            self._close_list(min(len(st), lvl + 1))
            st = self._list_stack
            while len(st) < lvl + 1:
                self.out.append(f"<{tag}>")
                st.append(tag)
            self.out.append(f"<li>{inner or '&nbsp;'}</li>")
            return
        self._close_list()
        align = _val(ppr, "jc")
        css = ""
        if align in ("center", "right"):
            css = f' style="text-align:{align}"'
        elif align in ("end",):
            css = ' style="text-align:right"'
        if info.get("heading"):
            h = min(6, info["heading"])
            self.out.append(f"<h{h}{css}>{inner}</h{h}>")
        elif info.get("quote"):
            self.out.append(f"<blockquote>{inner}</blockquote>")
        else:
            self.out.append(f"<p{css}>{inner or '&nbsp;'}</p>")

    def _inline(self, parent) -> str:
        parts = []
        for el in parent:
            t = el.tag
            if t == _W + "r":
                parts.append(self._run(el))
            elif t == _W + "hyperlink":
                rid = el.get(_R + "id")
                target = self.rels.get(rid, ("", ""))[0] if rid else ""
                text = self._inline(el)
                if target.lower().startswith(("http://", "https://", "mailto:")):
                    parts.append(f'<a href="{_esc(target)}">{text}</a>')
                else:
                    parts.append(text)
            elif t in (_W + "ins", _W + "smartTag", _W + "fldSimple", _W + "customXml"):
                parts.append(self._inline(el))
            elif t == _W + "sdt":
                c = el.find(_W + "sdtContent")
                if c is not None:
                    parts.append(self._inline(c))
        return "".join(parts)

    def _run(self, r) -> str:
        rpr = r.find(_W + "rPr")
        if rpr is not None and _on(_val(rpr, "vanish")):
            return ""
        buf = []
        for el in r:
            t = el.tag
            if t == _W + "t":
                buf.append(_esc(el.text or ""))
            elif t == _W + "tab":
                buf.append("&nbsp;&nbsp;&nbsp;&nbsp;")
            elif t in (_W + "br", _W + "cr"):
                buf.append("<br>")
            elif t == _W + "noBreakHyphen":
                buf.append("-")
            elif t == _W + "sym":
                buf.append("•")
            elif t in (_W + "drawing", _W + "pict", _W + "object"):
                buf.append(self._drawing(el))
        text = "".join(buf)
        if not text:
            return ""
        tags, css = _run_style(rpr)
        if css:
            text = f'<span style="{";".join(css)}">{text}</span>'
        for tg in reversed(tags):
            text = f"<{tg}>{text}</{tg}>"
        return text

    def _drawing(self, el) -> str:
        out = []
        for blip in el.iter(_A + "blip"):
            rid = blip.get(_R + "embed")
            target = self.rels.get(rid) if rid else None
            if target and not target[1].startswith("external"):
                cid = self.images.cid(target[0])
                if cid:
                    out.append(f'<img src="cid:{cid}">')
        if not out:   # VML (eski) resimler
            for im in el.iter("{urn:schemas-microsoft-com:vml}imagedata"):
                rid = im.get(_R + "id")
                target = self.rels.get(rid) if rid else None
                if target and not target[1].startswith("external"):
                    cid = self.images.cid(target[0])
                    if cid:
                        out.append(f'<img src="cid:{cid}">')
        return "".join(out)

    def _table(self, tbl):
        rows = []
        for tr in tbl.findall(_W + "tr")[:MAX_ROWS]:
            cells = []
            for tc in tr.findall(_W + "tc")[:MAX_COLS]:
                tcpr = tc.find(_W + "tcPr")
                span = _val(tcpr, "gridSpan")
                shade = None
                if tcpr is not None:
                    sh = tcpr.find(_W + "shd")
                    if sh is not None:
                        f = sh.get(_W + "fill", "")
                        if re.fullmatch(r"[0-9A-Fa-f]{6}", f) and f.upper() != "FFFFFF":
                            shade = f
                texts = []
                for p in tc.iter(_W + "p"):
                    self.paras += 1
                    texts.append(self._inline(p))
                attrs = ""
                if span and span.isdigit() and int(span) > 1:
                    attrs += f' colspan="{min(int(span), 30)}"'
                if shade:
                    attrs += f' style="background-color:#{shade}"'
                cells.append(f"<td{attrs}>{'<br>'.join(t for t in texts if t) or '&nbsp;'}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        self.out.append('<table border="1">' + "".join(rows) + "</table>")


def convert_docx(data: bytes) -> dict:
    return _Docx(_Pkg(data)).convert()


# ---------------------------------------------------------------- PPTX
def convert_pptx(data: bytes) -> dict:
    pkg = _Pkg(data)
    pres = pkg.xml("ppt/presentation.xml")
    if pres is None:
        raise ValueError("Sunu içeriği bulunamadı")
    prels = pkg.rels("ppt/presentation.xml")
    slides = []
    lst = pres.find(_P + "sldIdLst")
    for sid in (lst if lst is not None else []):
        rid = sid.get(_R + "id")
        if rid in prels:
            slides.append(prels[rid][0])
    images = _Images(pkg)
    out = []
    total = len(slides)
    for n, path in enumerate(slides[:MAX_SLIDES], 1):
        root = pkg.xml(path)
        if root is None:
            continue
        rels = pkg.rels(path)
        title, body, pics = "", [], []
        for sp in root.iter():
            if sp.tag == _P + "sp":
                ph = sp.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
                is_title = ph is not None and ph.get("type") in ("title", "ctrTitle")
                tx = sp.find(_P + "txBody")
                if tx is None:
                    continue
                paras = []
                for p in tx.findall(_A + "p"):
                    runs = []
                    for r in p:
                        if r.tag in (_A + "r", _A + "fld"):
                            t = r.find(_A + "t")
                            if t is not None and t.text:
                                rpr = r.find(_A + "rPr")
                                s = _esc(t.text)
                                if rpr is not None and rpr.get("b") in ("1", "true"):
                                    s = f"<b>{s}</b>"
                                if rpr is not None and rpr.get("i") in ("1", "true"):
                                    s = f"<i>{s}</i>"
                                runs.append(s)
                        elif r.tag == _A + "br":
                            runs.append("<br>")
                    text = "".join(runs).strip()
                    if text:
                        ppr = p.find(_A + "pPr")
                        lvl = int(ppr.get("lvl", "0")) if ppr is not None and ppr.get("lvl", "0").isdigit() else 0
                        paras.append((lvl, text))
                if is_title and not title:
                    title = " ".join(t for _l, t in paras)
                else:
                    body.extend(paras)
            elif sp.tag == _P + "pic":
                blip = sp.find(f".//{_A}blip")
                rid = blip.get(_R + "embed") if blip is not None else None
                target = rels.get(rid) if rid else None
                if target and not target[1].startswith("external"):
                    cid = images.cid(target[0], 560)
                    if cid:
                        pics.append(cid)
            elif sp.tag == _P + "graphicFrame":
                tbl = sp.find(f".//{_A}tbl")
                if tbl is not None:
                    rows = []
                    for tr in tbl.findall(_A + "tr")[:200]:
                        cells = ["<td>" + _esc(" ".join(t.text or "" for t in tc.iter(_A + "t"))) + "</td>"
                                 for tc in tr.findall(_A + "tc")[:MAX_COLS]]
                        rows.append("<tr>" + "".join(cells) + "</tr>")
                    body.append((-1, '<table border="1">' + "".join(rows) + "</table>"))
        out.append(f'<h2>Slayt {n}' + (f" — {title}" if title else "") + "</h2>")
        if body:
            out.append("<ul>")
            for lvl, text in body:
                if lvl < 0:
                    out.append("</ul>" + text + "<ul>")
                else:
                    out.append(f'<li style="margin-left:{lvl * 18}px">{text}</li>')
            out.append("</ul>")
        for cid in pics:
            out.append(f'<p><img src="cid:{cid}"></p>')
        if not body and not pics and not title:
            out.append("<p><i>(Bu slaytta metin yok)</i></p>")
        notes = [v[0] for v in rels.values() if v[1] == "notesSlide"]
        if notes:
            nroot = pkg.xml(notes[0])
            if nroot is not None:
                ntext = []
                for sp in nroot.iter(_P + "sp"):
                    ph = sp.find(f"{_P}nvSpPr/{_P}nvPr/{_P}ph")
                    if ph is not None and ph.get("type") == "body":
                        ntext.extend(" ".join(t.text or "" for t in p.iter(_A + "t")).strip()
                                     for p in sp.iter(_A + "p"))
                ntext = [t for t in ntext if t]
                if ntext:
                    out.append('<blockquote><i>Konuşmacı notu:</i> ' + _esc(" ".join(ntext)) + "</blockquote>")
        out.append("<hr>")
    if total > MAX_SLIDES:
        out.append(f"<p><i>… {total - MAX_SLIDES} slayt daha önizlemede gösterilmiyor.</i></p>")
    return {"html": "".join(out), "images": images.out, "slides": total}


# ---------------------------------------------------------------- XLSX
_BUILTIN_DATE = {14, 15, 16, 17, 22, 27, 30, 36, 50, 57}
_BUILTIN_TIME = {18, 19, 20, 21, 45, 46, 47}


def _col_index(ref: str) -> int:
    n = 0
    for ch in ref:
        if "A" <= ch <= "Z":
            n = n * 26 + ord(ch) - 64
        else:
            break
    return n - 1


def _is_date_fmt(code: str) -> tuple[bool, bool]:
    """(tarih mi, saat içeriyor mu)"""
    c = re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", code.lower())
    has_date = any(x in c for x in ("d", "y")) or ("m" in c and "h" not in c and "s" not in c)
    has_time = "h" in c or "s" in c
    return has_date or has_time, has_time


def _fmt_number(v: float, fmt_code: str | None) -> str:
    if fmt_code and "%" in fmt_code:
        dec = len(fmt_code.split(".")[1].split("%")[0]) if "." in fmt_code else 0
        return f"%{v * 100:.{dec}f}".replace(".", ",")
    if v == int(v) and abs(v) < 1e15:
        s = f"{int(v):,}" if fmt_code and "#,##" in fmt_code else str(int(v))
        return s.replace(",", ".")
    if fmt_code and "0.0" in fmt_code:
        m = re.search(r"0\.(0+)", fmt_code.split(";")[0])
        dec = min(len(m.group(1)), 10) if m else 2
        s = f"{v:,.{dec}f}" if "#,##" in fmt_code else f"{v:.{dec}f}"
    else:
        s = f"{v:.10g}"
        if "e" in s:
            return s.replace(".", ",")
        s = f"{v:,.10g}" if fmt_code and "#,##" in fmt_code else s
    return s.replace(",", "\0").replace(".", ",").replace("\0", ".")


def convert_xlsx(data: bytes) -> dict:
    pkg = _Pkg(data)
    wb = pkg.xml("xl/workbook.xml")
    if wb is None:
        raise ValueError("Çalışma kitabı bulunamadı")
    date1904 = False
    wpr = wb.find(_S + "workbookPr")
    if wpr is not None and wpr.get("date1904") in ("1", "true"):
        date1904 = True
    epoch = datetime(1904, 1, 1) if date1904 else datetime(1899, 12, 30)
    rels = pkg.rels("xl/workbook.xml")
    shared = []
    ss_path = next((p for p, t in rels.values() if t == "sharedStrings"), "xl/sharedStrings.xml")
    ss = pkg.xml(ss_path)
    if ss is not None:
        for si in ss.findall(_S + "si"):
            # düz metin <t> ya da zengin metin <r><t>; fonetik (rPh) metinleri alınmaz
            shared.append("".join(t.text or "" for t in si.findall(_S + "t")) +
                          "".join(t.text or "" for t in si.findall(f"{_S}r/{_S}t")))
    # sayı biçimleri
    styles_path = next((p for p, t in rels.values() if t == "styles"), "xl/styles.xml")
    st = pkg.xml(styles_path)
    numfmts, xf_fmt = {}, []
    if st is not None:
        nf = st.find(_S + "numFmts")
        for f in (nf if nf is not None else []):
            numfmts[int(f.get("numFmtId", "0"))] = f.get("formatCode", "")
        cx = st.find(_S + "cellXfs")
        for xf in (cx if cx is not None else []):
            xf_fmt.append(int(xf.get("numFmtId", "0")))

    def kind_of_style(s_idx):
        if s_idx is None or not (0 <= s_idx < len(xf_fmt)):
            return None, None
        fid = xf_fmt[s_idx]
        if fid in _BUILTIN_DATE:
            return "date", None
        if fid in _BUILTIN_TIME:
            return "datetime" if fid == 22 else "time", None
        code = numfmts.get(fid)
        if code:
            is_d, has_t = _is_date_fmt(code)
            if is_d and not any(ch in code for ch in "0#?"):
                return ("datetime" if has_t else "date"), code
            return None, code
        return None, {9: "0%", 10: "0.00%", 3: "#,##0", 4: "#,##0.00", 2: "0.00"}.get(fid)

    sheets = []
    sh_list = wb.find(_S + "sheets")
    entries = list(sh_list if sh_list is not None else [])
    for sh in entries[:MAX_SHEETS]:
        name = sh.get("name", "Sayfa")
        if sh.get("state") in ("hidden", "veryHidden"):
            continue
        rid = sh.get(_R + "id")
        if rid not in rels or rels[rid][1].startswith("external"):
            continue
        root = pkg.xml(rels[rid][0])
        if root is None:
            sheets.append({"name": name, "rows": [], "truncated": False, "chart": True})
            continue
        grid: list[list[str]] = []
        truncated = False
        max_col = 0
        sd = root.find(_S + "sheetData")
        for row in (sd if sd is not None else []):
            r_idx = int(row.get("r", len(grid) + 1)) - 1
            if r_idx >= MAX_ROWS:
                truncated = True
                break
            cells = {}
            for c in row.findall(_S + "c"):
                ref = c.get("r", "")
                ci = _col_index(ref) if ref else len(cells)
                if ci >= MAX_COLS:
                    truncated = True
                    continue
                t = c.get("t", "n")
                v = c.find(_S + "v")
                raw = v.text if v is not None else None
                text = ""
                if t == "s" and raw is not None:
                    i = int(raw) if raw.isdigit() else -1
                    text = shared[i] if 0 <= i < len(shared) else ""
                elif t == "inlineStr":
                    is_ = c.find(_S + "is")
                    text = "".join(x.text or "" for x in is_.iter(_S + "t")) if is_ is not None else ""
                elif t == "b":
                    text = "DOĞRU" if raw == "1" else "YANLIŞ"
                elif t in ("str", "e"):
                    text = raw or ""
                elif raw is not None:
                    try:
                        num = float(raw)
                    except ValueError:
                        text = raw
                    else:
                        s_idx = c.get("s")
                        kind, code = kind_of_style(int(s_idx) if s_idx and s_idx.isdigit() else None)
                        if kind and 0 <= num < 2958466:
                            dt = epoch + timedelta(days=num)
                            if kind == "date":
                                text = f"{dt:%d.%m.%Y}"
                            elif kind == "time":
                                text = f"{dt:%H:%M:%S}" if dt.second else f"{dt:%H:%M}"
                            else:
                                text = f"{dt:%d.%m.%Y %H:%M}"
                        else:
                            text = _fmt_number(num, code)
                if text:
                    cells[ci] = text
                    max_col = max(max_col, ci + 1)
            while len(grid) < r_idx:
                grid.append([])
            grid.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
        # sondaki boş satırlar
        while grid and not any(grid[-1]):
            grid.pop()
        rows = [r + [""] * (max_col - len(r)) for r in grid]
        merged = len(root.findall(f"{_S}mergeCells/{_S}mergeCell"))
        sheets.append({"name": name, "rows": rows, "truncated": truncated, "cols": max_col, "merged": merged})
    if not sheets:
        raise ValueError("Görünür çalışma sayfası yok")
    return {"sheets": sheets, "sheet_count": len(entries)}


def convert(kind: str, data: bytes) -> dict:
    """Ayrı süreçte çağrılır."""
    try:
        if kind == "docx":
            res = convert_docx(data)
        elif kind == "pptx":
            res = convert_pptx(data)
        elif kind == "xlsx":
            res = convert_xlsx(data)
        else:
            raise ValueError("Desteklenmeyen belge türü")
    except zipfile.BadZipFile:
        raise ValueError("Dosya bozuk ya da parola korumalı (şifreli Office dosyaları önizlenemez)") from None
    res["kind"] = kind
    return res
