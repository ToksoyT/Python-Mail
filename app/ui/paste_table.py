"""Excel / Word / web'den kopyalanan tabloları iletiye gerçek tablo olarak yapıştırma.

- Panodaki 'HTML Format' (CF_HTML) okunur; Excel'in sınıf stilleri (.xl65 {font-weight:700}) çözülür.
- Tablo, düzenleyicide tek bir Canvas nesnesi olarak gösterilir (çok sayıda etikete göre çok hızlı).
- Gönderimde e-posta istemcileriyle uyumlu, satır içi stilli <table class="kp-table"> üretilir;
  taslak yeniden açılınca aynı sınıf sayesinde tablo nesnesi geri kurulur.
"""
from __future__ import annotations

import html as htmllib
import re
import tkinter as tk
from html.parser import HTMLParser
from tkinter import font as tkfont

MAX_ROWS = 500
MAX_COLS = 40
MAX_CELL = 2000
BORDER = "#BFBFBF"
HEAD_BG = "#F2F2F2"


# ---------------------------------------------------------------- pano
def clipboard_html() -> str | None:
    """Windows panosundaki HTML biçimi (CF_HTML) — yoksa None. Pano yalnızca okunur."""
    try:
        import ctypes
        from ctypes import wintypes
        u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
        u32.GetClipboardData.restype = wintypes.HANDLE
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalLock.argtypes = [wintypes.HANDLE]
        k32.GlobalSize.restype = ctypes.c_size_t
        k32.GlobalSize.argtypes = [wintypes.HANDLE]
        k32.GlobalUnlock.argtypes = [wintypes.HANDLE]
        fmt = u32.RegisterClipboardFormatW("HTML Format")
        if not fmt or not u32.IsClipboardFormatAvailable(fmt):
            return None
        if not u32.OpenClipboard(None):
            return None
        try:
            h = u32.GetClipboardData(fmt)
            if not h:
                return None
            size = k32.GlobalSize(h)
            if not size or size > 40 * 1024 * 1024:
                return None
            p = k32.GlobalLock(h)
            if not p:
                return None
            try:
                raw = ctypes.string_at(p, size)
            finally:
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()
    except Exception:  # noqa: BLE001
        return None
    raw = raw.split(b"\0", 1)[0]
    text = raw.decode("utf-8", errors="replace")
    m = re.search(r"StartHTML:(\d+)", text[:400])
    if m and m.group(1).isdigit() and int(m.group(1)) > 0:
        return raw[int(m.group(1)):].decode("utf-8", errors="replace")
    return text


# ---------------------------------------------------------------- ayrıştırma
_COLOR_NAMES = {"black": "#000000", "white": "#FFFFFF", "red": "#FF0000", "green": "#008000", "blue": "#0000FF",
                "yellow": "#FFFF00", "gray": "#808080", "grey": "#808080", "silver": "#C0C0C0", "navy": "#000080",
                "maroon": "#800000", "purple": "#800080", "teal": "#008080", "olive": "#808000",
                "orange": "#FFA500", "lime": "#00FF00", "aqua": "#00FFFF", "fuchsia": "#FF00FF"}


def _color(v: str) -> str | None:
    v = (v or "").strip().lower().strip('"\'')
    if not v or v in ("windowtext", "auto", "transparent", "inherit", "none", "initial"):
        return None
    if v in _COLOR_NAMES:
        return _COLOR_NAMES[v]
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", v)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return "#" + h.upper()
    m = re.fullmatch(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", v)
    if m:
        return "#" + "".join(f"{min(255, int(x)):02X}" for x in m.groups())
    return None


def _apply_css(cell: dict, css: str):
    for decl in (css or "").split(";"):
        k, _, v = decl.partition(":")
        k, v = k.strip().lower(), v.strip().lower()
        if not k:
            continue
        if k == "font-weight":
            cell["b"] = v.startswith("bold") or (v[:3].isdigit() and int(v[:3]) >= 600)
        elif k == "font-style":
            cell["i"] = "italic" in v
        elif k == "text-decoration":
            cell["u"] = "underline" in v
        elif k == "text-underline-style":
            cell["u"] = v not in ("none", "")
        elif k == "color":
            c = _color(v)
            if c:
                cell["fg"] = c
        elif k in ("background", "background-color"):
            c = next((_color(x) for x in v.split() if _color(x)), None)
            if c:
                cell["bg"] = c
        elif k == "text-align" and v in ("left", "right", "center", "general"):
            cell["align"] = "" if v == "general" else v
        elif k == "display" and v.startswith("none"):
            cell["hidden"] = True


class _TableParser(HTMLParser):
    """İlk (en dıştaki) tabloyu satır / hücre listesine çevirir."""

    def __init__(self, classes: dict[str, str]):
        super().__init__(convert_charrefs=True)
        self.classes = classes
        self.depth = 0
        self.done = False
        self.rows: list[list[dict]] = []
        self.cell = None
        self.row_hidden = False
        self.skip = 0
        self.fmt_stack: list[dict] = []

    def _style_of(self, a: dict) -> str:
        css = ""
        for c in (a.get("class") or "").split():
            css += self.classes.get(c.lower(), "") + ";"
        return css + (a.get("style") or "")

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag in ("style", "script", "head", "title"):
            self.skip += 1
            return
        if tag == "table":
            self.depth += 1
            return
        if self.depth != 1:
            if self.cell is not None and tag == "br":
                self.cell["parts"].append("\n")
            return
        if tag == "tr":
            st = {}
            _apply_css(st, self._style_of(a))
            self.row_hidden = bool(st.get("hidden"))
            if not self.row_hidden:
                self.rows.append([])
            self._row_style = st
        elif tag in ("td", "th"):
            if self.row_hidden:
                self.cell = {"parts": [], "hidden": True}
                return
            if not self.rows:
                self.rows.append([])
                self._row_style = {}
            cell = {"parts": [], "b": tag == "th", "i": False, "u": False, "fg": "", "bg": "", "align": "",
                    "colspan": 1, "rowspan": 1, "num": "x:num" in a or "x:fmla" in a}
            for k in ("b", "i", "u", "fg", "bg", "align"):
                if getattr(self, "_row_style", {}).get(k):
                    cell[k] = self._row_style[k]
            _apply_css(cell, self._style_of(a))
            if a.get("bgcolor"):
                cell["bg"] = _color(a["bgcolor"]) or cell["bg"]
            if a.get("align", "").lower() in ("left", "right", "center"):
                cell["align"] = a["align"].lower()
            for k in ("colspan", "rowspan"):
                v = a.get(k, "1")
                cell[k] = max(1, min(int(v), MAX_COLS if k == "colspan" else MAX_ROWS)) if v.isdigit() else 1
            self.cell = cell
            self.rows[-1].append(cell)
        elif self.cell is not None:
            if tag == "br":
                self.cell["parts"].append("\n")
            elif tag in ("p", "div") and self.cell["parts"]:
                self.cell["parts"].append("\n")
            st = {}
            if tag in ("b", "strong"):
                st["b"] = True
            elif tag in ("i", "em"):
                st["i"] = True
            elif tag == "u":
                st["u"] = True
            elif tag == "font" and a.get("color"):
                st["fg"] = _color(a["color"]) or ""
            _apply_css(st, a.get("style", ""))
            for k in ("b", "i", "u", "fg"):
                if st.get(k) and not self.cell.get("_set_" + k):
                    self.cell[k] = st[k]
                    self.cell["_set_" + k] = True

    def handle_endtag(self, tag):
        if self.done:
            return
        if tag in ("style", "script", "head", "title"):
            self.skip = max(0, self.skip - 1)
            return
        if tag == "table":
            self.depth -= 1
            if self.depth == 0 and self.rows:
                self.done = True
        elif tag in ("td", "th") and self.depth == 1:
            self.cell = None

    def handle_data(self, data):
        if self.skip or self.cell is None or self.done:
            return
        self.cell["parts"].append(data)


def _class_styles(source: str) -> dict[str, str]:
    out = {}
    for block in re.findall(r"(?is)<style[^>]*>(.*?)</style>", source[:400_000]):
        block = re.sub(r"(?s)<!--|-->|/\*.*?\*/", "", block)
        for sel, body in re.findall(r"\.([A-Za-z][\w-]*)\s*\{([^}]*)\}", block):
            out[sel.lower()] = body.replace("\n", " ").replace("\t", " ")
    return out


def parse_table(source: str) -> list[list[dict]] | None:
    """HTML'deki ilk tabloyu [[{text, b, i, u, fg, bg, align, colspan, rowspan}]] olarak döndürür.
    Tablo yoksa ya da sınırları aşıyorsa None."""
    if not source or "<table" not in source.lower():
        return None
    p = _TableParser(_class_styles(source))
    try:
        p.feed(source)
        p.close()
    except Exception:  # noqa: BLE001
        return None
    rows = []
    for r in p.rows:
        cells = []
        for c in r:
            if c.get("hidden"):
                continue
            text = "".join(c["parts"]).replace("\r", "").replace("\xa0", " ")
            text = "\n".join(re.sub(r"[ \t\f]+", " ", ln).strip() for ln in text.split("\n")).strip("\n")
            c = {k: v for k, v in c.items() if k != "parts" and not k.startswith("_set_")}
            c["text"] = text[:MAX_CELL]
            if c.pop("num", False) and not c["align"]:
                c["align"] = "right"
            cells.append(c)
        rows.append(cells)
    while rows and not any(c["text"] for c in rows[-1]):
        rows.pop()
    if not rows or not any(c["text"] for r in rows for c in r):
        return None
    if len(rows) > MAX_ROWS or max(sum(c["colspan"] for c in r) for r in rows) > MAX_COLS:
        return None
    return rows


def rows_from_tsv(text: str) -> list[list[dict]]:
    rows = []
    for line in text.replace("\r\n", "\n").rstrip("\n").split("\n"):
        rows.append([{"text": v, "b": False, "i": False, "u": False, "fg": "", "bg": "", "align": "",
                      "colspan": 1, "rowspan": 1} for v in line.split("\t")])
    return rows


def table_tsv(rows) -> str:
    return "\n".join("\t".join(c["text"].replace("\n", " ") for c in r) for r in rows)


def table_html(rows) -> str:
    """E-posta istemcileriyle (Outlook dahil) uyumlu satır içi stilli tablo."""
    out = ['<table class="kp-table" cellspacing="0" cellpadding="0" border="1" '
           f'style="border-collapse:collapse;border:1px solid {BORDER};font-family:Calibri,Arial,sans-serif;'
           'font-size:11pt;mso-table-lspace:0;mso-table-rspace:0">']
    for r in rows:
        out.append("<tr>")
        for c in r:
            css = [f"border:1px solid {BORDER}", "padding:3px 8px", "vertical-align:top"]
            if c.get("b"):
                css.append("font-weight:bold")
            if c.get("i"):
                css.append("font-style:italic")
            if c.get("u"):
                css.append("text-decoration:underline")
            if c.get("fg"):
                css.append(f"color:{c['fg']}")
            if c.get("bg"):
                css.append(f"background-color:{c['bg']}")
            if c.get("align"):
                css.append(f"text-align:{c['align']}")
            span = ""
            if c.get("colspan", 1) > 1:
                span += f' colspan="{c["colspan"]}"'
            if c.get("rowspan", 1) > 1:
                span += f' rowspan="{c["rowspan"]}"'
            body = htmllib.escape(c["text"]).replace("\n", "<br>") or "&nbsp;"
            out.append(f'<td{span} style="{";".join(css)}">{body}</td>')
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


KP_TABLE_RE = re.compile(r'(?is)<table\b[^>]*class="kp-table"[^>]*>.*?</table>')


def layout(rows):
    """Hücreleri ızgaraya yerleştirir (colspan / rowspan): [(satır, sütun, hücre)], satır, sütun sayısı."""
    occ: set[tuple[int, int]] = set()
    placed = []
    ncols = 0
    for ri, r in enumerate(rows):
        ci = 0
        for c in r:
            while (ri, ci) in occ:
                ci += 1
            cs, rs = c.get("colspan", 1), min(c.get("rowspan", 1), len(rows) - ri)
            for dr in range(rs):
                for dc in range(cs):
                    occ.add((ri + dr, ci + dc))
            placed.append((ri, ci, c))
            ci += cs
            ncols = max(ncols, ci)
    return placed, len(rows), ncols


# ---------------------------------------------------------------- düzenleyicideki tablo nesnesi
class TableObject(tk.Canvas):
    """Düzenleyiciye gömülü, salt görüntü tablo. Sağ tık: kopyala / metne çevir / sil."""

    def __init__(self, editor, rows, family="Calibri", size=11):
        super().__init__(editor.text, bg="#FFFFFF", highlightthickness=0, borderwidth=0, cursor="arrow")
        self.editor = editor
        self.rows = rows
        self.fonts = {}
        for b in (False, True):
            for i in (False, True):
                self.fonts[(b, i)] = tkfont.Font(self, family=family, size=size - 1,
                                                 weight="bold" if b else "normal", slant="italic" if i else "roman")
        self.draw()
        menu = self.menu = tk.Menu(self, tearoff=False)
        menu.add_command(label="Tabloyu kopyala (Excel'e yapıştırılabilir)", command=self.copy)
        menu.add_command(label="Düz metne çevir", command=self.to_text)
        menu.add_separator()
        menu.add_command(label="Tabloyu sil", command=self.remove)
        self.bind("<Button-3>", self._popup)
        self.bind("<Button-1>", self._place_cursor)
        self.bind("<MouseWheel>", lambda e: (editor.text.yview_scroll(-1 * (e.delta // 120) * 3, "units"),
                                             "break")[1])

    def draw(self):
        self.delete("all")
        placed, nrows, ncols = layout(self.rows)
        pad_x, pad_y, max_w = 8, 3, 320
        widths = [40] * ncols
        for _ri, ci, c in placed:
            if c.get("colspan", 1) == 1:
                f = self.fonts[(bool(c.get("b")), bool(c.get("i")))]
                w = max((f.measure(ln) for ln in c["text"].split("\n")), default=0)
                widths[ci] = max(widths[ci], min(max_w, w + 2 * pad_x))
        xs = [0]
        for w in widths:
            xs.append(xs[-1] + w)
        line_h = self.fonts[(False, False)].metrics("linespace")
        heights = [line_h + 2 * pad_y] * nrows
        items = []
        for ri, ci, c in placed:
            f = self.fonts[(bool(c.get("b")), bool(c.get("i")))]
            cs = c.get("colspan", 1)
            x0, x1 = xs[ci], xs[min(ci + cs, ncols)]
            tid = None
            if c["text"]:
                align = c.get("align") or "left"
                ax = {"right": x1 - pad_x, "center": (x0 + x1) / 2}.get(align, x0 + pad_x)
                tid = self.create_text(ax, 0, text=c["text"], anchor={"right": "ne", "center": "n"}.get(align, "nw"),
                                       justify=align if align in ("left", "right", "center") else "left",
                                       font=f, fill=c.get("fg") or "#000000", width=max(10, x1 - x0 - 2 * pad_x))
                if c.get("rowspan", 1) == 1:
                    b = self.bbox(tid)
                    heights[ri] = max(heights[ri], b[3] - b[1] + 2 * pad_y)
            items.append((ri, ci, c, tid, x0, x1))
        ys = [0]
        for h in heights:
            ys.append(ys[-1] + h)
        for ri, ci, c, tid, x0, x1 in items:
            rs = min(c.get("rowspan", 1), nrows - ri)
            y0, y1 = ys[ri], ys[ri + rs]
            rect = self.create_rectangle(x0, y0, x1, y1, fill=c.get("bg") or "", outline=BORDER)
            self.tag_lower(rect)
            if tid is not None:
                self.move(tid, 0, y0 + pad_y)
                if c.get("u"):
                    b = self.bbox(tid)
                    self.create_line(b[0], b[3] - 1, b[2], b[3] - 1, fill=c.get("fg") or "#000000")
        self.configure(width=xs[-1] + 1, height=ys[-1] + 1)

    def _popup(self, e):
        self._place_cursor(e)
        self.menu.tk_popup(e.x_root, e.y_root)
        self.menu.grab_release()

    def _place_cursor(self, _e=None):
        t = self.editor.text
        try:
            t.mark_set("insert", f"{t.index(self)}+1c")
            t.focus_set()
        except tk.TclError:
            pass

    def copy(self):
        self.clipboard_clear()
        self.clipboard_append(table_tsv(self.rows))

    def to_text(self):
        t = self.editor.text
        idx = t.index(self)
        t.delete(idx)
        t.insert(idx, table_tsv(self.rows))
        self.editor._forget_table(self)

    def remove(self):
        t = self.editor.text
        idx = t.index(self)
        t.delete(idx)
        self.editor._forget_table(self)


# ---------------------------------------------------------------- yapıştırma seçenekleri
class PasteChoice(tk.Toplevel):
    """Outlook'taki gibi yapıştırma seçenekleri. result: 'table' | 'image' | 'text' | None"""

    def __init__(self, master, rows, has_image: bool):
        from .theme import F, P, icon
        super().__init__(master)
        self.result = None
        self.withdraw()
        self.title("Yapıştırma seçenekleri")
        self.configure(bg=P.surface)
        self.resizable(False, False)
        top = master.winfo_toplevel()
        self.transient(top)
        ncols = max(sum(c.get("colspan", 1) for c in r) for r in rows)
        tk.Label(self, text="Panodaki tablo nasıl eklensin?", bg=P.surface, fg=P.text,
                 font=(F.semibold, 11)).pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(self, text=f"{len(rows)} satır × {ncols} sütun", bg=P.surface, fg=P.muted,
                 font=(F.ui, 9)).pack(anchor="w", padx=18, pady=(0, 8))
        self.buttons = {}
        opts = [("table", "table", "Tablo olarak ekle",
                 "Gerçek tablo; alıcı tabloyu kopyalayıp Excel'e yapıştırabilir. (Önerilen)")]
        if has_image:
            opts.append(("image", "photo", "Resim olarak ekle",
                         "Excel'deki görünümün birebir resmi; alıcı veriyi kopyalayamaz."))
        opts.append(("text", "text_doc", "Yalnızca metin", "Biçimsiz, sekmeyle ayrılmış metin."))
        for n, (key, ic, title, desc) in enumerate(opts, 1):
            row = tk.Frame(self, bg=P.surface, cursor="hand2", highlightthickness=1,
                           highlightbackground=P.border, highlightcolor=P.brand)
            row.pack(fill="x", padx=18, pady=3)
            tk.Label(row, text=icon(ic), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 16), width=2).pack(
                side="left", padx=(10, 8), pady=8)
            txt = tk.Frame(row, bg=P.surface)
            txt.pack(side="left", fill="x", expand=True, pady=6)
            tk.Label(txt, text=f"{title}", bg=P.surface, fg=P.text, font=(F.semibold, 10), anchor="w").pack(fill="x")
            tk.Label(txt, text=desc, bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w", justify="left",
                     wraplength=330).pack(fill="x")
            tk.Label(row, text=str(n), bg=P.surface, fg=P.subtle, font=(F.ui, 9)).pack(side="right", padx=10)
            widgets = [row, txt] + list(row.winfo_children()) + list(txt.winfo_children())

            def enter(_e, ws=widgets):
                for w in ws:
                    w.configure(bg=P.hover)

            def leave(_e, ws=widgets):
                for w in ws:
                    w.configure(bg=P.surface)
            for w in widgets:
                w.bind("<Enter>", enter)
                w.bind("<Leave>", leave)
                w.bind("<ButtonRelease-1>", lambda e, k=key: self.choose(k))
            self.bind(str(n), lambda e, k=key: self.choose(k))
            self.buttons[key] = row
        tk.Label(self, text="Enter: tablo   •   Esc: vazgeç", bg=P.surface, fg=P.subtle,
                 font=(F.ui, 8)).pack(anchor="e", padx=18, pady=(6, 12))
        self.bind("<Return>", lambda e: self.choose("table"))
        self.bind("<Escape>", lambda e: self.choose(None))
        self.protocol("WM_DELETE_WINDOW", lambda: self.choose(None))
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = top.winfo_rootx() + (top.winfo_width() - w) // 2
        y = top.winfo_rooty() + max(40, (top.winfo_height() - h) // 3)
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.deiconify()
        self.lift()
        self.focus_force()
        try:
            self.grab_set()
        except tk.TclError:
            pass

    def choose(self, key):
        self.result = key
        try:
            self.grab_release()
        except tk.TclError:
            pass
        self.destroy()

    @classmethod
    def ask(cls, master, rows, has_image):
        dlg = cls(master, rows, has_image)
        master.wait_window(dlg)
        return dlg.result
