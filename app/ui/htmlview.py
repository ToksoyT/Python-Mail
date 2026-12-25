"""Hafif HTML görüntüleyici (tk.Text üzerinde): e-posta gövdeleri ve imza önizlemesi için.

Desteklenenler: b/strong, i/em, u, s, a, br, p/div/h1-h6/li/tr (satır), ul/ol (madde / numara), blockquote
(sol çizgi), pre/code, hr, center ve text-align, span/font/td stilleri (color, background-color, font-size,
font-weight, font-style, font-family, text-decoration, border-left, display:none), img.

Güvenlik: betik çalıştırılmaz, uzak içerik (http resimleri, izleme pikselleri) indirilmez. E-posta kipinde
satır içi resimler (cid: / data:) burada çözülmez; yer imleri bırakılır ve çağıran taraf resimleri ayrı süreçte
hazırlayıp insert_image() ile yerleştirir.
"""
from __future__ import annotations

import base64
import io
import re
import tkinter as tk
import webbrowser
from html.parser import HTMLParser

BLOCK = {"p", "div", "tr", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "blockquote", "center",
         "section", "header", "footer", "address", "pre", "article", "aside", "nav", "main", "figure", "dl", "dt",
         "dd", "form", "fieldset", "caption", "tbody", "thead", "tfoot"}
VOID = {"br", "img", "hr", "meta", "link", "input", "col", "wbr", "area", "base", "source", "param", "track",
        "embed", "keygen"}
SKIP = {"style", "script", "head", "title", "noscript", "template", "xml", "svg", "object", "iframe", "select",
        "textarea", "button", "map"}
INLINE_BG = {"span", "font", "mark", "b", "strong", "i", "em", "a", "code", "u", "small", "big", "sup", "sub",
             "kbd", "tt", "s", "strike", "del", "ins", "label"}
NAMED_SIZES = {"1": 7.5, "2": 10, "3": 12, "4": 13.5, "5": 18, "6": 24, "7": 36,
               "xx-small": 7, "x-small": 7.5, "small": 10, "medium": 12, "large": 13.5, "x-large": 18,
               "xx-large": 24}
NOT_COLORS = {"transparent", "inherit", "initial", "none", "currentcolor", "solid", "dashed", "dotted", "double",
              "hidden", "groove", "ridge", "inset", "outset", "medium", "thin", "thick", "unset", "windowtext",
              "auto", "revert"}
TEXT, LINK, MUTED = "#242424", "#0563C1", "#8A8886"     # e-posta görünümü: her temada beyaz zemin
HEADINGS = {"h1": 18, "h2": 15, "h3": 13, "h4": 12, "h5": 11, "h6": 10}
MONO = "Consolas"
MAX_BLANK_LINES = 2                 # e-posta kipinde art arda en fazla bu kadar boş satır

# Bazı yardım masası / CRM sistemleri HTML kaynağındaki her satır sonunu <br>'ye çevirir ("nl2br"):
# blok etiketlerinin hemen önündeki / arkasındaki bu <br>'ler okumada büyük boşluklar oluşturur.
_STRUCT = r"(?:p|div|table|tbody|thead|tfoot|tr|td|th|ul|ol|li|h[1-6]|blockquote|center|body|html|head|section)"
_BR = r"<br\s*/?>"
_NL2BR_SIGN = re.compile(_BR + r"[ ]*\t|" + _BR + r"\s*<(?:tr|td|tbody|/tr|/td|/tbody)\b", re.I)
_BR_AFTER_TAG = re.compile(r"(<" + r"/?" + _STRUCT + r"\b[^>]*>)\s*(?:" + _BR + r"\s*)+", re.I)
_BR_BEFORE_TAG = re.compile(r"(?:" + _BR + r"\s*)+(?=</?" + _STRUCT + r"\b)", re.I)
_TABLE_BR = re.compile(r"(</?(?:table|tbody|thead|tfoot|tr)\b[^>]*>|</t[dh]>)\s*(?:" + _BR + r"\s*)+(?=<)", re.I)


def tidy_breaks(source: str) -> str:
    """Tablo yapısı arasına düşmüş <br>'leri her zaman, blok kenarlarına yapışık olanları ise kaynak
    nl2br'den geçmişse kaldırır (tarayıcılar ilkini zaten tablonun üstüne taşıyıp boşluk yapar)."""
    if "<br" not in source and "<BR" not in source:
        return source
    out = _TABLE_BR.sub(r"\1", source)
    if len(_NL2BR_SIGN.findall(out, 0, 200_000)) >= 3:
        out = _BR_AFTER_TAG.sub(r"\1", out)
        out = _BR_BEFORE_TAG.sub("", out)
    return out


def _size(v: str, base: float) -> float | None:
    v = v.strip().lower().replace("!important", "").strip()
    m = re.match(r"([\d.]+)\s*(pt|px|em|rem|%)?", v)
    if not m:
        return NAMED_SIZES.get(v)
    try:
        n = float(m.group(1))
    except ValueError:
        return None
    unit = m.group(2) or "px"
    return {"pt": n, "px": n * 0.75, "em": n * base, "rem": n * 11, "%": n * base / 100}[unit]


def _color(v: str) -> str | None:
    v = v.strip().replace("!important", "").strip()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", v):
        return "#" + "".join(c * 2 for c in v[1:])
    if re.fullmatch(r"#[0-9a-fA-F]{6}", v):
        return v
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", v)
    if m:
        if m.group(4) is not None and float(m.group(4)) < 0.3:
            return None
        return "#" + "".join(f"{min(255, int(x)):02X}" for x in m.groups()[:3])
    if re.fullmatch(r"[a-zA-Z]+", v) and v.lower() not in NOT_COLORS:
        return v.lower()
    return None


class _Renderer(HTMLParser):
    def __init__(self, view: "HtmlView", images, mail: bool):
        super().__init__(convert_charrefs=True)
        self.v = view
        self.t = view
        self.images = images
        self.mail = mail
        self.stack: list[tuple[str, dict]] = [("", {
            "family": view.base_family, "size": view.base_size, "bold": False, "italic": False,
            "underline": False, "strike": False, "fg": TEXT, "bg": "", "href": "", "bar": "", "indent": 0,
            "hang": 0, "align": "", "pre": False, "hidden": False})]
        self.skip = 0
        self.line_start = True
        self.cells: list[int] = []
        self.lists: list[list] = []
        self.after_marker = False          # madde işaretinden hemen sonra satır kırılmasın
        self.word_html = False             # Outlook / Word HTML: paragraflar arasında ek boşluk yok
        self.rec: list | None = None       # en dıştaki tablo olayları (veri tablosu mu, düzen tablosu mu?)
        self.rec_depth = 0
        self.rec_attrs: list = []

    # ---- stil
    def _style(self, st: dict, css: str, tag: str):
        for decl in (css or "").split(";"):
            if ":" not in decl:
                continue
            k, _, val = decl.partition(":")
            k, val = k.strip().lower(), val.strip()
            low = val.lower().replace(" ", "")
            if k == "color":
                st["fg"] = _color(val) or st["fg"]
            elif k in ("background-color", "background"):
                if not self.mail or tag in INLINE_BG:
                    c = next((_color(x) for x in val.split() if _color(x)), None)
                    if c:
                        st["bg"] = c
            elif k == "font-size":
                sz = _size(val, st["size"])
                if sz is not None:
                    if sz < 2:
                        st["hidden"] = True       # önizleme metni gizleme hilesi (font-size:0)
                    st["size"] = max(6.0, min(sz, 40.0))
            elif k == "font-weight":
                st["bold"] = low.startswith(("bold", "bolder")) or (low[:3].isdigit() and int(low[:3]) >= 600)
            elif k == "font-style":
                st["italic"] = low.startswith("italic")
            elif k in ("text-decoration", "text-decoration-line"):
                st["underline"] = "underline" in low
                st["strike"] = "line-through" in low
            elif k == "font-family":
                fam = val.split(",")[0].strip().strip("'\"")
                if fam and not fam.lower().startswith(("inherit", "-apple", "system-ui")):
                    st["family"] = fam
            elif k in ("border-left", "border-left-color"):
                c = next((_color(x) for x in val.split() if _color(x) and not x[0].isdigit()), None)
                if c and not low.startswith(("0", "none")):
                    st["bar"] = c
            elif k == "text-align":
                if low.startswith(("center", "right", "left")):
                    st["align"] = "center" if low.startswith("center") else "right" if low.startswith("right") else ""
            elif k == "display" and low.startswith("none"):
                st["hidden"] = True
            elif k == "visibility" and low.startswith("hidden"):
                st["hidden"] = True
            elif k == "mso-hide" and low.startswith("all"):
                st["hidden"] = True
            elif k in ("max-height", "height") and low in ("0", "0px") and "overflow:hidden" in (css or "").lower(
                    ).replace(" ", ""):
                st["hidden"] = True
            elif k == "white-space" and low.startswith("pre"):
                st["pre"] = True

    def _contrast_fg(self, fg: str, bg: str) -> str:
        """Beyaz zeminde okunmayan açık renkli metni (koyu zemine göre tasarlanmış) koyulaştırır."""
        if not self.mail or bg:
            return fg
        try:
            r, g, b = (x / 65535 for x in self.t.winfo_rgb(fg))
        except tk.TclError:
            return TEXT
        lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return TEXT if lum > 0.82 else fg

    def _tag(self, st: dict) -> str:
        key = (st["family"], round(st["size"], 1), st["bold"], st["italic"], st["underline"], st["strike"],
               st["fg"], st["bg"], st["bar"], st["indent"], st["hang"], st["align"])
        name = self.v._tag_names.get(key)
        if name:
            return name
        name = f"s{len(self.v._tag_names)}"
        self.v._tag_names[key] = name
        style = " ".join(x for x, on in (("bold", st["bold"]), ("italic", st["italic"]),
                                         ("underline", st["underline"]), ("overstrike", st["strike"])) if on)
        font = (st["family"], max(6, int(round(st["size"]))), style)
        ok = self._valid
        bg = st["bg"] if st["bg"] and ok(st["bg"]) else ""
        fg = st["fg"] if ok(st["fg"]) else TEXT
        kw = {"font": font, "foreground": self._contrast_fg(fg, bg)}
        if bg:
            kw["background"] = bg
        if st["bar"] and ok(st["bar"]):
            kw.update(lmargin1=st["indent"] + 3, lmargin2=st["indent"] + 3 + st["hang"], lmargincolor=st["bar"])
        elif st["indent"] or st["hang"]:
            kw.update(lmargin1=st["indent"], lmargin2=st["indent"] + st["hang"])
        if st["align"]:
            kw["justify"] = st["align"]
        try:
            self.t.tag_configure(name, **kw)
        except tk.TclError:             # tanınmayan yazı tipi / renk vb.
            kw.pop("lmargincolor", None)
            kw.pop("background", None)
            kw["foreground"] = TEXT
            kw["font"] = (self.v.base_family, font[1], style)
            self.t.tag_configure(name, **kw)
        self.t.tag_lower(name)
        return name

    def _valid(self, color):
        if color not in self.v._colors:
            try:
                self.t.winfo_rgb(color)
                self.v._colors[color] = True
            except tk.TclError:
                self.v._colors[color] = False
        return self.v._colors[color]

    def _cur(self):
        return self.stack[-1][1]

    # ---- yazma
    def _insert(self, text, st=None):
        st = st or self._cur()
        if st["hidden"]:
            return
        tags = [self._tag(st)]
        if st["href"]:
            lid = self.v._link_id(st["href"])
            tags += ["link", lid]
        if self.line_start and st["bar"] and text != "\n":
            text = "  " + text
        if self.mail and "\n" in text and not st["pre"] and not text.strip(" \n\xa0"):
            tail = self.t.get("end-40c", "end-1c")
            body = tail.rstrip(" \xa0\n")
            have = tail[len(body):].count("\n")
            if not body and self.t.index("end-40c") == "1.0":
                have = MAX_BLANK_LINES + 1          # belgenin başı: boş satır gerekmez
            if have and any(k in ("image", "window") or (k == "mark" and str(v).startswith("img"))
                            for k, v, _i in self.t.dump(f"end-{len(tail) - len(body) + 1}c", "end",
                                                        image=True, mark=True, window=True)):
                have = 0                            # resim / tablo satırı boş sayılmaz
            room = MAX_BLANK_LINES + 1 - have
            if room <= 0:
                self.line_start = True
                return
            text = "\n" * min(room, text.count("\n"))
        self.t.insert("end", text, tuple(tags))
        self.line_start = text.endswith("\n")
        self.after_marker = False

    def _newline(self, n=1):
        """En az n satır sonu olsun (boş satır yığılmasın)."""
        if self._cur()["hidden"] or self.t.index("end-1c") == "1.0" or self.after_marker:
            return
        tail = self.t.get("end-3c", "end-1c")
        have = len(tail) - len(tail.rstrip("\n"))
        if have < n:
            self._insert("\n" * (n - have), dict(self._cur(), bar="", href=""))
        self.line_start = True

    # ---- ayrıştırıcı olayları
    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if self.rec is not None:
            self.rec.append(("s", tag, attrs))
            if tag == "table":
                self.rec_depth += 1
            return
        if tag in SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "table" and self.mail and not self._cur()["hidden"]:
            self.rec, self.rec_depth, self.rec_attrs = [], 1, attrs
            return
        self._start(tag, attrs)

    def _start(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        st = dict(self._cur())
        if tag in ("b", "strong", "th"):
            st["bold"] = True
        elif tag in ("i", "em", "cite", "var"):
            st["italic"] = True
        elif tag in ("u", "ins"):
            st["underline"] = True
        elif tag in ("s", "strike", "del"):
            st["strike"] = True
        elif tag == "a" and a.get("href"):
            st["href"] = a["href"].strip()
            st["fg"] = LINK
            st["underline"] = True
        elif tag in HEADINGS:
            st["size"], st["bold"] = HEADINGS[tag], True
        elif tag in ("code", "tt", "kbd", "samp"):
            st["family"] = MONO
        elif tag == "pre":
            st["family"], st["pre"] = MONO, True
        elif tag == "small":
            st["size"] = st["size"] * 0.85
        elif tag == "big":
            st["size"] = st["size"] * 1.2
        elif tag == "mark":
            st["bg"] = "#FFF100"
        elif tag == "center":
            st["align"] = "center"
        elif tag == "font":
            if a.get("color"):
                st["fg"] = _color(a["color"]) or st["fg"]
            if a.get("size"):
                st["size"] = NAMED_SIZES.get(a["size"].strip().lstrip("+"), st["size"])
            if a.get("face"):
                st["family"] = a["face"].split(",")[0].strip()
        elif tag == "blockquote":
            if not st["bar"]:
                st["bar"] = "#C8C6C4"
        elif tag in ("ul", "ol", "dd"):
            st["indent"] = st["indent"] + 20
        if a.get("bgcolor") and (not self.mail or tag in INLINE_BG):
            st["bg"] = _color(a["bgcolor"]) or st["bg"]
        if a.get("align", "").lower() in ("center", "right") and tag not in ("img", "table"):
            st["align"] = a["align"].lower()
        if "hidden" in a:
            st["hidden"] = True
        self._style(st, a.get("style", ""), tag)

        if tag in BLOCK:
            self._newline(self._gap(tag))
        if tag in ("ul", "ol"):
            start = a.get("start", "1")
            self.lists.append([tag, int(start) - 1 if start.isdigit() else 0])
        if tag in ("td", "th"):
            if self.cells:
                row = self.cells[-1]
                if row[0] > 0 and not self.line_start:
                    prev = self.t.get(row[1], "end-1c").strip()
                    if len(prev) > 45 or "\n" in prev:
                        self._newline(1)         # önceki sütun bir metin bloğu: yan yana yazmak yerine alt alta
                    elif prev:                   # boş hücre (ör. resim) için boşluk eklenmez
                        self._insert("   ", st)
                row[0] += 1
                row[1] = self.t.index("end-1c")
        if tag == "tr":
            self.cells.append([0, self.t.index("end-1c")])
        if tag == "li":
            if self.lists and self.lists[-1][0] == "ol":
                self.lists[-1][1] += 1
                mark = f"{self.lists[-1][1]}.  "
            else:
                mark = "•  " if len(self.lists) < 2 else "◦  "
            st["hang"] = self.v._text_width(mark, st)      # devam satırları metnin hizasından başlar
            self._insert(mark, dict(st, underline=False, href=""))
            self.after_marker = True
        if tag == "br":
            self._insert("\n", dict(st, href=""))
            return
        if tag == "hr":
            self._newline()
            self._insert("─" * 48 + "\n", dict(st, fg="#C8C6C4", href=""))
            return
        if tag == "img":
            if not st["hidden"]:
                self._image(a, st)
            return
        if tag in VOID:
            return
        self.stack.append((tag, st))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID:
            self.handle_endtag(tag)

    def _gap(self, tag):
        if tag in HEADINGS:
            return 2
        if tag in ("p", "blockquote", "table"):
            return 1 if self.word_html else 2
        return 1

    def close(self):
        super().close()
        if self.rec is not None:            # kapanmamış tablo
            events, self.rec = self.rec, None
            self._flush_table(events)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if self.rec is not None:
            if tag == "table":
                self.rec_depth -= 1
                if self.rec_depth == 0:
                    events, self.rec = self.rec, None
                    self._flush_table(events)
                    return
            self.rec.append(("e", tag))
            return
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip or tag in VOID:
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                break
        else:
            return
        if tag == "tr" and self.cells:
            self.cells.pop()
        if tag in ("ul", "ol") and self.lists:
            self.lists.pop()
        if tag in BLOCK:
            self._newline(self._gap(tag))

    def handle_data(self, data):
        if self.rec is not None:
            self.rec.append(("d", data))
            return
        if self.skip:
            return
        st = self._cur()
        if st["hidden"]:
            return
        if st["pre"]:
            text = data.replace("\r\n", "\n").replace("\r", "\n")
        else:
            text = re.sub(r"[ \t\r\n\f]+", " ", data)
            if self.line_start:
                text = text.lstrip(" ")
        if text:
            self._insert(text)

    # ---- tablolar
    def _flush_table(self, events):
        rows = _data_table(events)
        if rows:
            self._grid(rows)
            return
        # düzen tablosu: içerik sırayla akar (iç içe veri tabloları ayrıca değerlendirilir)
        self._start("table", self.rec_attrs)
        for ev in events:
            if ev[0] == "s":
                self.handle_starttag(ev[1], ev[2])
            elif ev[0] == "e":
                self.handle_endtag(ev[1])
            else:
                self.handle_data(ev[1])
        self.handle_endtag("table")

    def _grid(self, rows):
        """Veri tablosunu tek bir Canvas üzerine çizer (çok sayıda etiket bileşenine göre çok daha hızlı)."""
        st = self._cur()
        self._newline()
        t = self.t
        border, pad_x, pad_y = "#C8C6C4", 7, 3
        ncols = max(sum(c["span"] for c in r) for r in rows)
        view_w = max(420, (t.winfo_width() or 0) - 80)
        size = max(7, int(round(st["size"] - 0.5)))
        shown = rows[:MAX_TABLE_ROWS]
        widths = _column_widths(t, shown, ncols, view_w, (st["family"], size, "bold"))
        cols_x = [0]
        for w in widths:
            cols_x.append(cols_x[-1] + w + 2 * pad_x)
        cv = tk.Canvas(t, bg="#FFFFFF", highlightthickness=0, borderwidth=0, cursor="arrow")
        fonts = {False: (st["family"], size, ""), True: (st["family"], size, "bold")}
        y = 0
        extra = len(rows) - len(shown)
        for r, row in enumerate(shown):
            header = r == 0 and all(c["bold"] for c in row if c["text"])
            col, items = 0, []
            for cell in row:
                span = min(cell["span"], ncols - col)
                if span <= 0:
                    break
                x0, x1 = cols_x[col], cols_x[col + span]
                bg = cell["bg"] if cell["bg"] and self._valid(cell["bg"]) else ("#F3F2F1" if header else "")
                fg = cell["fg"] if cell["fg"] and self._valid(cell["fg"]) else TEXT
                if _lum(t, fg) > 0.82 and _lum(t, bg or "#FFFFFF") > 0.6:
                    fg = TEXT
                text = cell["text"]
                numeric = bool(text) and bool(NUM_RE.fullmatch(text.strip()))
                align = "right" if (numeric or cell["align"] == "right") else cell["align"] or "left"
                ax = {"right": x1 - pad_x, "center": (x0 + x1) / 2}.get(align, x0 + pad_x)
                anchor = {"right": "ne", "center": "n"}.get(align, "nw")
                tid = cv.create_text(ax, y + pad_y, text=text, anchor=anchor, justify=align, fill=fg,
                                     font=fonts[cell["bold"]], width=max(10, x1 - x0 - 2 * pad_x)) if text else None
                items.append((x0, x1, bg, tid))
                col += span
            h = 0
            for _x0, _x1, _bg, tid in items:
                if tid is not None:
                    b = cv.bbox(tid)
                    h = max(h, b[3] - b[1])
            h = max(h, size + 8) + 2 * pad_y
            for x0, x1, bg, tid in items:
                if bg:
                    rect = cv.create_rectangle(x0, y, x1, y + h, fill=bg, outline="")
                    cv.tag_lower(rect)
            # dikey ortalama: kısa hücre metinleri satır ortasına
            for x0, x1, bg, tid in items:
                if tid is not None:
                    b = cv.bbox(tid)
                    dy = (h - (b[3] - b[1])) / 2 - pad_y
                    if dy > 1:
                        cv.move(tid, 0, dy)
            cv.create_line(0, y + h, cols_x[-1], y + h, fill=border)
            if r == 0:
                cv.create_line(0, 0, cols_x[-1], 0, fill=border)
            y += h
            for x0, x1, _bg, _tid in items:
                cv.create_line(x0, y - h, x0, y, fill=border)
            cv.create_line(cols_x[-1] - 1, y - h, cols_x[-1] - 1, y, fill=border)
        if extra > 0:
            cv.create_text(pad_x, y + pad_y, anchor="nw", fill=MUTED, font=(st["family"], size, "italic"),
                           text=f"… {extra} satır daha (tamamı için ⋯ → 'Tarayıcıda aç')")
            y += size + 12 + 2 * pad_y
        cv.configure(width=cols_x[-1], height=y + 1)
        tsv = "\n".join("\t".join(c["text"].replace("\n", " ") for c in row) for row in rows)
        menu = tk.Menu(cv, tearoff=False)
        menu.add_command(label="Tabloyu kopyala (Excel'e yapıştırılabilir)",
                         command=lambda: (t.clipboard_clear(), t.clipboard_append(tsv)))
        cv.bind("<MouseWheel>", lambda e: (t.yview_scroll(-1 * (e.delta // 120) * 3, "units"), "break")[1])
        cv.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))
        self.v._windows.append(cv)
        if self.line_start and st["bar"]:
            self._insert("  ", st)
        t.window_create("end", window=cv, padx=0, pady=4)
        self.line_start = False
        self.after_marker = False
        self._insert("\n", dict(st, href=""))
        self.v.tables += 1

    # ---- resimler
    def _image(self, a, st):
        src = a.get("src", "").strip()
        low = src.lower()

        def num(key):
            m = re.match(r"\s*(\d+)", a.get(key, ""))
            if m:
                return int(m.group(1))
            m = re.search(key + r"\s*:\s*(\d+)px", a.get("style", ""))
            return int(m.group(1)) if m else 0
        w, h = num("width"), num("height")
        if (w and w <= 3) or (h and h <= 3):
            return                                         # izleme pikseli / boşluk resmi
        alt = re.sub(r"\s+", " ", a.get("alt", "")).strip()
        if low.startswith(("cid:", "data:")):
            if self.mail or self.images is None:
                self.v._request_image(src, w, h, alt, st, self)
                return
            raw = self.images.get(src[4:]) if low.startswith("cid:") else _data_uri(src)
            photo = _photo(raw, w, h) if raw else None
            if photo is not None:
                if self.line_start and st["bar"]:
                    self._insert("  ", st)
                self.v._photos.append(photo)
                self.t.image_create("end", image=photo, padx=2, pady=2)
                self.line_start = False
                return
        elif low.startswith(("http://", "https://", "//")):
            self.v.remote_images += 1
            if self.mail and self.v.load_remote and self.v.remote_images <= MAX_REMOTE_IMAGES:
                n = len(self.v.image_requests)
                self.v._request_image(("https:" + src) if src.startswith("//") else src, w, h, alt, st, self)
                self.v.image_requests[-1]["remote"] = True
                if alt and len(alt) < 60:            # resim gelince silinecek yer tutucu
                    self._insert(f"[{alt}]", dict(st, fg=MUTED, italic=True, underline=bool(st["href"])))
                    self.t.tag_add(f"ralt{n}", f"img{n}", "end-1c")
                return
        if alt and len(alt) < 60:
            self._insert(f"[{alt}]", dict(st, fg=MUTED, italic=True, underline=bool(st["href"])))


MAX_TABLE_ROWS = 150
MAX_REMOTE_IMAGES = 120


def _column_widths(t, rows, ncols, view_w, font) -> list[int]:
    """Sütun genişlikleri: içerik doğal genişliği, toplam görünür alana sığmazsa en geniş sütunlar daraltılır."""
    import tkinter.font as tkfont
    f = tkfont.Font(root=t, font=font)
    longest = [""] * ncols
    word = [""] * ncols
    for row in rows:
        col = 0
        for cell in row:
            if cell["span"] == 1 and col < ncols:
                line = max(cell["text"].split("\n"), key=len) if cell["text"] else ""
                if len(line) > len(longest[col]):
                    longest[col] = line
                w_ = max(cell["text"].split(), key=len) if cell["text"].strip() else ""
                if len(w_) > len(word[col]):
                    word[col] = w_
            col += cell["span"]
    nat = [min(f.measure(x) + 4, 900) if x else 24 for x in longest]
    minw = [min(f.measure(x) + 4, 180) if x else 24 for x in word]     # sözcük ortadan bölünmesin
    avail = view_w - ncols * 15
    if sum(nat) <= avail:
        return nat
    lo, hi = 40, max(nat)
    while hi - lo > 2:                      # min(nat, sınır) toplamı alana eşit olacak sınırı bul
        mid = (lo + hi) // 2
        if sum(min(n, mid) for n in nat) > avail:
            hi = mid
        else:
            lo = mid
    return [max(40, m, min(n, lo)) for n, m in zip(nat, minw)]
NUM_RE = re.compile(r"[-+(]?[\d.,\s]*\d[\d.,\s]*%?\)?\s*(?:TL|TRY|USD|EUR|\$|€|₺)?|(?:TL|USD|EUR|\$|€|₺)\s*[-+]?[\d.,]+")


def _lum(t, color) -> float:
    try:
        r, g, b = (x / 65535 for x in t.winfo_rgb(color))
    except tk.TclError:
        return 0.0
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _cell_style(a: dict, cell: dict):
    css = a.get("style", "").lower()
    for decl in css.split(";"):
        k, _, v = decl.partition(":")
        k, v = k.strip(), v.strip()
        if k in ("background", "background-color") and not cell["bg"]:
            cell["bg"] = next((_color(x) for x in v.split() if _color(x)), "") or ""
        elif k == "color" and not cell["fg"]:
            cell["fg"] = _color(v) or ""
        elif k == "font-weight" and (v.startswith("bold") or v[:3].isdigit() and int(v[:3]) >= 600):
            cell["bold_hits"] += 1
        elif k == "text-align" and v.startswith(("right", "center")):
            cell["align"] = "right" if v.startswith("right") else "center"
    if a.get("bgcolor") and not cell["bg"]:
        cell["bg"] = _color(a["bgcolor"]) or ""
    if a.get("align", "").lower() in ("right", "center") and not cell["align"]:
        cell["align"] = a["align"].lower()


def _data_table(events) -> list | None:
    """Kayıtlı tablo olaylarından veri tablosu çıkarır; düzen tablosuysa None.
    Veri tablosu: iç içe tablo / resim yok, en az 2 satır ve 2 sütun, hücreler kısa metin."""
    rows, row, cell, skip, hidden = [], None, None, 0, 0
    for ev in events:
        kind = ev[0]
        if kind == "s":
            tag, attrs = ev[1], ev[2]
            if tag in ("table", "img", "iframe", "object", "svg", "ul", "ol", "blockquote"):
                return None
            a = {k.lower(): (v or "") for k, v in attrs}
            css = a.get("style", "").lower().replace(" ", "")
            if tag in SKIP:
                skip += 1
                continue
            if hidden or "display:none" in css or "mso-hide:all" in css:
                hidden += 1 if tag not in VOID else 0
                continue
            if tag == "tr":
                row = []
                rows.append(row)
            elif tag in ("td", "th"):
                if row is None:
                    row = []
                    rows.append(row)
                span = a.get("colspan", "1")
                cell = {"parts": [], "span": max(1, min(int(span), 30)) if span.isdigit() else 1,
                        "bold": tag == "th", "bold_hits": 0, "bg": "", "fg": "", "align": ""}
                _cell_style(a, cell)
                if tag == "th":
                    cell["bold_hits"] += 1
                row.append(cell)
            elif cell is not None:
                if tag in ("br",):
                    cell["parts"].append("\n")
                elif tag in ("p", "div", "li", "tr") and cell["parts"]:
                    cell["parts"].append("\n")
                elif tag in ("b", "strong", "th"):
                    cell["bold_hits"] += 1
                if tag in ("span", "font", "p", "div", "b", "strong"):
                    if tag == "font" and a.get("color") and not cell["fg"]:
                        cell["fg"] = _color(a["color"]) or ""
                    _cell_style(a, cell)
        elif kind == "e":
            tag = ev[1]
            if tag in SKIP:
                skip = max(0, skip - 1)
            elif hidden and tag not in VOID:
                hidden -= 1
            elif tag in ("td", "th"):
                cell = None
            elif tag == "tr":
                row, cell = None, None
        elif cell is not None and not skip and not hidden:
            cell["parts"].append(re.sub(r"[ \t\r\n\f]+", " ", ev[1]))
    out = []
    for r in rows:
        cells = []
        for c in r:
            text = "".join(c["parts"]).replace("\u00a0", " ")
            lines = [re.sub(r" {2,}", " ", ln).strip() for ln in text.split("\n")]
            text = "\n".join(ln for ln in lines if ln)
            cells.append({"text": text, "span": c["span"], "bold": bool(c["bold_hits"]) and bool(text),
                          "bg": c["bg"], "fg": c["fg"], "align": c["align"]})
        if any(c["text"] for c in cells):
            out.append(cells)
    if len(out) < 2:
        return None
    multi = [r for r in out if len(r) >= 2]
    if len(multi) < 2 or max(sum(c["span"] for c in r) for r in out) < 2:
        return None
    texts = [c["text"] for r in out for c in r if c["text"]]
    if not texts or max(len(x) for x in texts) > 700 or sum(len(x) for x in texts) / len(texts) > 140:
        return None
    return out


def _data_uri(src: str) -> bytes | None:
    if ";base64," not in src[:200]:
        return None
    try:
        return base64.b64decode(src.split(";base64,", 1)[1])
    except ValueError:
        return None


def _photo(raw: bytes, w: int, h: int):
    """Güvenilir (kullanıcının kendi) resmi için doğrudan PhotoImage."""
    try:
        from PIL import Image, ImageTk
        img = Image.open(io.BytesIO(raw))
        img.load()
        if w and not h:
            h = max(1, round(img.height * w / img.width))
        elif h and not w:
            w = max(1, round(img.width * h / img.height))
        if w and h:
            img = img.resize((min(w, 1200), min(h, 1200)), Image.LANCZOS)
        return ImageTk.PhotoImage(img)
    except Exception:  # noqa: BLE001
        return None


class HtmlView(tk.Text):
    """mail=True: e-posta kipi (satır içi resimler çağırana bırakılır, okunabilirlik düzeltmeleri)."""

    def __init__(self, master, mail: bool = False, on_link=None, on_hover=None, **kw):
        kw.setdefault("background", "#FFFFFF")
        kw.setdefault("padx", 18)
        kw.setdefault("pady", 14)
        super().__init__(master, wrap="word", relief="flat", borderwidth=0, cursor="arrow",
                         selectbackground="#CFE4FA", selectforeground="#000000", inactiveselectbackground="#E1E1E1",
                         **kw)
        self.mail = mail
        self.on_link = on_link
        self.on_hover = on_hover
        self.base_family = "Calibri" if not mail else "Segoe UI"
        self.base_size = 11.0 if not mail else 10.5
        self._tag_names: dict = {}
        self._colors: dict[str, bool] = {}
        self._photos: list = []
        self._windows: list = []
        self.tables = 0
        self._links: dict[str, str] = {}
        self._measure: dict = {}
        self.load_remote = False          # True: uzak resimler için yer imi oluşturulur (kullanıcı istedi)
        self.image_requests: list[dict] = []
        self.remote_images = 0
        self.tag_configure("link", underline=True)
        self.tag_bind("link", "<Enter>", self._link_enter)
        self.tag_bind("link", "<Leave>", self._link_leave)
        self.tag_bind("link", "<Button-1>", self._click)
        self.configure(state="disabled")
        # salt okunur ama seçilebilir / kopyalanabilir
        self.bind("<Control-c>", lambda e: self.event_generate("<<Copy>>"))
        self.bind("<Control-a>", lambda e: (self.tag_add("sel", "1.0", "end-1c"), "break")[1])

    def _link_id(self, url: str) -> str:
        for k, v in self._links.items():
            if v == url:
                return k
        k = f"L{len(self._links)}"
        self._links[k] = url
        return k

    def _url_at(self, x, y) -> str | None:
        for tag in self.tag_names(f"@{x},{y}"):
            if tag in self._links:
                return self._links[tag]
        return None

    def _link_enter(self, e):
        self.configure(cursor="hand2")
        if self.on_hover:
            self.on_hover(self._url_at(e.x, e.y))

    def _link_leave(self, _e):
        self.configure(cursor="arrow")
        if self.on_hover:
            self.on_hover(None)

    def _click(self, e):
        if self.tag_ranges("sel"):
            return                        # metin seçerken bağlantı açılmasın
        url = self._url_at(e.x, e.y)
        if not url:
            return
        if self.on_link:
            self.on_link(url)
        elif url.lower().startswith(("http://", "https://", "mailto:")):
            webbrowser.open(url)

    def _text_width(self, text: str, st: dict) -> int:
        key = (text, st["family"], round(st["size"], 1), st["bold"])
        w = self._measure.get(key)
        if w is None:
            import tkinter.font as tkfont
            try:
                f = tkfont.Font(root=self, family=st["family"], size=max(6, int(round(st["size"]))),
                                weight="bold" if st["bold"] else "normal")
                w = f.measure(text)
            except tk.TclError:
                w = 7 * len(text)
            self._measure[key] = w
        return w

    def remote_requests(self) -> list[dict]:
        return [r for r in self.image_requests if r.get("remote")]

    def _request_image(self, src, w, h, alt, st, renderer):
        n = len(self.image_requests)
        mark = f"img{n}"
        if renderer.line_start and st["bar"]:
            renderer._insert("  ", st)
        self.mark_set(mark, "end-1c")
        self.mark_gravity(mark, "left")
        self.image_requests.append({"n": n, "src": src, "w": w, "h": h, "alt": alt, "mark": mark,
                                    "align": st["align"]})
        renderer.line_start = False

    def insert_image(self, n: int, png: bytes):
        """Ayrı süreçte hazırlanmış resmi yer imine koyar."""
        mark = f"img{n}"
        if mark not in self.mark_names():
            return
        try:
            photo = tk.PhotoImage(master=self, data=base64.b64encode(png).decode("ascii"), format="png")
        except tk.TclError:
            return
        self._photos.append(photo)
        self.configure(state="normal")
        alt = self.tag_ranges(f"ralt{n}")
        if alt:                                  # yer tutucu metin ("[logo]") kaldırılır
            self.delete(alt[0], alt[-1])
        self.image_create(mark, image=photo, padx=2, pady=2)
        self.configure(state="disabled")

    def _has_object(self, line: int) -> bool:
        for kind, value, _idx in self.dump(f"{line}.0", f"{line + 1}.0", image=True, mark=True):
            if kind == "image" or (kind == "mark" and str(value).startswith("img")):
                return True
        return False

    def set_html(self, source: str, images: dict | None = None, prefix: str = ""):
        """images: {cid: bytes} (yalnızca güvenilir kaynak, ör. kendi imzanız). E-posta kipinde verilmez;
        resim istekleri image_requests listesinde döner."""
        self.configure(state="normal")
        self.delete("1.0", "end")
        for t in self._tag_names.values():
            self.tag_delete(t)
        for m in self.mark_names():
            if m.startswith("img"):
                self.mark_unset(m)
        for tg in self.tag_names():
            if tg.startswith("ralt"):
                self.tag_delete(tg)
        for w in self._windows:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self._windows = []
        self.tables = 0
        self._tag_names.clear()
        self._photos.clear()
        self._links.clear()
        self.image_requests = []
        self.remote_images = 0
        if prefix:
            self.insert("end", prefix + "\n\n", ("prefix",))
            self.tag_configure("prefix", foreground=MUTED, font=("Calibri", 11, "italic"))
        r = _Renderer(self, images if not self.mail else None, self.mail)
        if self.mail and source:
            source = tidy_breaks(source)
        head = (source or "")[:6000]
        r.word_html = "urn:schemas-microsoft-com" in head or "MsoNormal" in (source or "")[:60000]
        if not self.mail and images is None:
            r.images = {}
        try:
            r.feed(source or "")
            r.close()
        except Exception as e:  # noqa: BLE001
            self.insert("end", f"\n[HTML gösterilemedi: {e}]")
        # baştaki boş satırlar (resim ya da resim yer imi olmayan)
        while self.get("1.0", "2.0") == "\n" and self.compare("2.0", "<", "end-1c") and not self._has_object(1):
            self.delete("1.0", "2.0")
        self.configure(state="disabled")
        self.yview_moveto(0)
