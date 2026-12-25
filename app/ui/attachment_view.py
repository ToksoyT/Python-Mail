"""Okuma bölmesinde ek önizleyici: resim, PDF (pypdfium2 varsa), metin ve Word / Excel / PowerPoint — indirmeden.

Çözümleme ayrı süreçte yapılır (app.parsing.run_isolated); arayüze yalnızca PNG baytları gelir.
"""
from __future__ import annotations

import base64
import tkinter as tk
from tkinter import ttk

from .. import office_preview, preview
from ..utils import human_size
from .theme import F, P, IconButton, hline, icon

OFFICE_ICONS = {"docx": "text_doc", "xlsx": "table", "pptx": "slides"}
ZOOMS = (0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1.0, 1.25, 1.5, 2.0, 3.0, 4.0)


class AttachmentViewer(tk.Frame):
    def __init__(self, pane):
        super().__init__(pane, bg=P.surface)
        self.pane = pane
        self.app = pane.app
        self.att = None
        self.kind = None
        self.page = 0
        self.pages = 1
        self.zoom = 0.0            # 0 = sayfaya / pencereye sığdır
        self.cur_scale = 1.0
        self._gen = 0
        self._photo = None
        self._resize_job = None
        self._last_w = 0
        self._office_cache: dict = {}     # id(ek) -> (ek, dönüştürülmüş sonuç), son birkaç ek
        self._html = None                 # Word / PowerPoint görünümü (ilk kullanımda oluşturulur)
        self._html_box = None
        self._sheet = None                # Excel görünümü (ilk kullanımda oluşturulur)
        self.mode = "canvas"

        bar = self._bar = tk.Frame(self, bg=P.surface)
        bar.pack(fill="x", padx=16, pady=(8, 6))
        IconButton(bar, "İletiye dön", "back", self.close, tooltip="Esc").pack(side="left")
        self.prev_att = IconButton(bar, icon_name="chevron_left", command=lambda: self.step_attachment(-1),
                                   tooltip="Önceki ek", padx=6)
        self.prev_att.pack(side="left", padx=(8, 0))
        self.next_att = IconButton(bar, icon_name="chevron_right", command=lambda: self.step_attachment(1),
                                   tooltip="Sonraki ek", padx=6)
        self.next_att.pack(side="left")
        self.kind_icon = tk.Label(bar, bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 14))
        self.kind_icon.pack(side="left", padx=(10, 6))
        IconButton(bar, "Kaydet", "download", lambda: self.att and self.pane.save_attachment(self.att)).pack(
            side="right")
        IconButton(bar, "Aç", "open", lambda: self.att and self.pane.open_attachment(self.att),
                   tooltip="Varsayılan uygulamada aç").pack(side="right")
        names = tk.Frame(bar, bg=P.surface)
        names.pack(side="left", fill="x", expand=True)
        self.lbl_name = tk.Label(names, bg=P.surface, fg=P.text, font=(F.semibold, 10), anchor="w")
        self.lbl_name.pack(fill="x")
        self.lbl_info = tk.Label(names, bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.lbl_info.pack(fill="x")

        self.tools = tk.Frame(self, bg=P.nav)
        self.tools.pack(fill="x")
        inner = tk.Frame(self.tools, bg=P.nav)
        inner.pack(padx=16, pady=3)
        self.page_box = tk.Frame(inner, bg=P.nav)
        self.page_box.pack(side="left", padx=(0, 18))
        IconButton(self.page_box, icon_name="chevron_left", command=lambda: self.go_page(self.page - 1),
                   tooltip="Önceki sayfa (PageUp)", padx=6, bg=P.nav).pack(side="left")
        self.page_var = tk.StringVar()
        e = ttk.Entry(self.page_box, textvariable=self.page_var, width=4, justify="center")
        e.pack(side="left", padx=4)
        e.bind("<Return>", self._page_entry)
        self.lbl_pages = tk.Label(self.page_box, bg=P.nav, fg=P.muted, font=(F.ui, 9))
        self.lbl_pages.pack(side="left")
        IconButton(self.page_box, icon_name="chevron_right", command=lambda: self.go_page(self.page + 1),
                   tooltip="Sonraki sayfa (PageDown)", padx=6, bg=P.nav).pack(side="left", padx=(4, 0))
        self.zoom_box = tk.Frame(inner, bg=P.nav)
        self.zoom_box.pack(side="left")
        IconButton(self.zoom_box, icon_name="zoom_out", command=lambda: self.step_zoom(-1), tooltip="Uzaklaştır (Ctrl -)",
                   padx=6, bg=P.nav).pack(side="left")
        self.lbl_zoom = tk.Label(self.zoom_box, bg=P.nav, fg=P.text, font=(F.ui, 9), width=6)
        self.lbl_zoom.pack(side="left")
        IconButton(self.zoom_box, icon_name="zoom_in", command=lambda: self.step_zoom(1), tooltip="Yakınlaştır (Ctrl +)",
                   padx=6, bg=P.nav).pack(side="left")
        IconButton(self.zoom_box, "Sığdır", "fit", self.fit, tooltip="Pencereye sığdır (Ctrl 0)", padx=8,
                   bg=P.nav).pack(side="left", padx=(6, 0))
        IconButton(self.zoom_box, "Gerçek boyut", None, lambda: self.set_zoom(1.0), padx=8,
                   bg=P.nav).pack(side="left")
        hline(self)

        self.stage = tk.Frame(self, bg=P.surface)
        self.stage.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.stage, bg=P.bg, highlightthickness=0,
                                borderwidth=0)
        self.vsb = ttk.Scrollbar(self.stage, orient="vertical", command=self.canvas.yview)
        self.hsb = ttk.Scrollbar(self.stage, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=self.vsb.set, xscrollcommand=self.hsb.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vsb.grid(row=0, column=1, sticky="ns")
        self.hsb.grid(row=1, column=0, sticky="ew")
        self.stage.rowconfigure(0, weight=1)
        self.stage.columnconfigure(0, weight=1)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Control-MouseWheel>", self._ctrl_wheel)
        self.canvas.bind("<ButtonPress-1>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B1-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))
        self.text = tk.Text(self.stage, wrap="none", relief="flat", borderwidth=0, font=("Consolas", 10),
                            background=P.surface, foreground=P.text, padx=18, pady=12, state="disabled")
        self.text_vsb = ttk.Scrollbar(self.stage, orient="vertical", command=self.text.yview)
        self.text_hsb = ttk.Scrollbar(self.stage, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=self.text_vsb.set, xscrollcommand=self.text_hsb.set)

        for seq, fn in (("<Escape>", lambda e: self.close()), ("<Prior>", lambda e: self.go_page(self.page - 1)),
                        ("<Next>", lambda e: self.go_page(self.page + 1)),
                        ("<Control-plus>", lambda e: self.step_zoom(1)),
                        ("<Control-equal>", lambda e: self.step_zoom(1)),
                        ("<Control-minus>", lambda e: self.step_zoom(-1)), ("<Control-0>", lambda e: self.fit()),
                        ("<Left>", lambda e: self.step_attachment(-1)), ("<Right>", lambda e: self.step_attachment(1))):
            self.bind(seq, fn)
            self.canvas.bind(seq, fn)

    # ------------------------------------------------------------------ açma / kapama
    def previewable(self):
        return [a for a in self.pane.attachments
                if preview.kind_of(a) and not self.pane._is_blocked(a["filename"])]

    def open(self, att):
        self.att = att
        self.kind = preview.kind_of(att)
        self.page, self.pages, self.zoom = 0, 1, 0.0
        self.lbl_name.configure(text=att["filename"])
        self.lbl_info.configure(text=human_size(att["size"]))
        okind = office_preview.office_kind(att["filename"], att.get("data") or b"") if self.kind == "office" else None
        self.kind_icon.configure(text=icon({"pdf": "pdf", "image": "photo"}.get(self.kind)
                                           or OFFICE_ICONS.get(okind, "text_doc")))
        many = len(self.previewable()) > 1
        for b in (self.prev_att, self.next_att):
            if many:
                b.pack(side="left")
            else:
                b.pack_forget()
        if many:
            self.prev_att.pack_configure(padx=(8, 0), before=self.kind_icon)
            self.next_att.pack_configure(before=self.kind_icon)
        self.app.db.log("ATTACHMENT_PREVIEW", att["filename"])
        if self.kind in ("office", "legacy"):
            self.tools.pack_forget()
            self._open_office(att, okind)
            return
        self._show_mode("text" if self.kind == "text" else "canvas")
        if self.kind == "text":
            self.tools.pack_forget()
            body = preview.decode_text(att["data"])
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", body)
            self.text.configure(state="disabled")
            lines = body.count("\n") + 1
            self.lbl_info.configure(text=f"{human_size(att['size'])}  •  {lines:,} satır".replace(",", "."))
            self.focus_set()
            return
        self.tools.pack(fill="x", after=self._bar)
        if self.kind == "pdf" and not preview.pdf_supported():
            self.page_box.pack_forget()
            self.zoom_box.pack_forget()
            self._message("pdf", "PDF önizlemesi için PDF bileşeni yüklü değil",
                          "Bu bilgisayarda 'pypdfium2' bileşeni kurulu olmadığından PDF uygulama içinde "
                          "gösterilemiyor.\nYöneticiniz şu komutla ekleyebilir:  pip install pypdfium2\n\n"
                          "Şimdilik dosyayı varsayılan PDF uygulamanızda açabilirsiniz.",
                          ("Uygulamada aç", lambda: self.pane.open_attachment(att)))
            return
        if self.kind == "pdf":
            self.page_box.pack(side="left", padx=(0, 18), before=self.zoom_box)
        else:
            self.page_box.pack_forget()
        self.zoom_box.pack(side="left")
        if att["size"] > preview.MAX_PREVIEW_BYTES:
            self._message("warning", "Dosya önizleme için çok büyük",
                          f"{human_size(att['size'])} boyutundaki dosyayı uygulamada açabilir ya da "
                          "kaydedebilirsiniz.", ("Uygulamada aç", lambda: self.pane.open_attachment(att)))
            return
        self._message(None, "Önizleme hazırlanıyor…", "")
        self.canvas.focus_set()
        self.after_idle(self.render)

    def close(self):
        self._gen += 1
        self.att = None
        self._photo = None
        self.pane.close_preview()

    def step_attachment(self, delta):
        items = self.previewable()
        if len(items) < 2 or self.att is None:
            return
        try:
            i = next(n for n, a in enumerate(items) if a is self.att)
        except StopIteration:
            i = 0
        self.open(items[(i + delta) % len(items)])

    def _show_mode(self, mode):
        """canvas (resim / PDF / bilgi iletileri) | text | html (Word, PowerPoint) | sheet (Excel)"""
        self.mode = mode
        groups = {"canvas": (self.canvas, self.vsb, self.hsb), "text": (self.text, self.text_vsb, self.text_hsb),
                  "html": (self._html_box,) if self._html_box else (), "sheet": (self._sheet,) if self._sheet else ()}
        for m, ws in groups.items():
            if m != mode:
                for w in ws:
                    w.grid_remove()
        if mode == "canvas":
            self.canvas.grid(row=0, column=0, sticky="nsew")
            self.vsb.grid(row=0, column=1, sticky="ns")
            self.hsb.grid(row=1, column=0, sticky="ew")
        elif mode == "text":
            self.text.grid(row=0, column=0, sticky="nsew")
            self.text_vsb.grid(row=0, column=1, sticky="ns")
            self.text_hsb.grid(row=1, column=0, sticky="ew")
        elif mode == "html":
            self._html_box.grid(row=0, column=0, columnspan=2, rowspan=2, sticky="nsew")
        elif mode == "sheet":
            self._sheet.grid(row=0, column=0, columnspan=2, rowspan=2, sticky="nsew")

    # ------------------------------------------------------------------ Word / Excel / PowerPoint
    def _open_office(self, att, okind):
        self._show_mode("canvas")
        if self.kind == "legacy" or okind is None:
            app_name = office_preview.legacy_kind(att["filename"]) or "Office"
            ext = att["filename"].rsplit(".", 1)[-1].upper()
            self._message("text_doc", f"Eski biçimli {app_name} dosyası",
                          f"Bu dosya (.{ext}) uygulama içinde önizlenemiyor. Yalnızca yeni biçimler "
                          f"(.docx, .xlsx, .pptx) önizlenir; dosyayı {app_name} ile açabilirsiniz.",
                          ("Uygulamada aç", lambda: self.pane.open_attachment(att)))
            return
        self.lbl_info.configure(text=f"{human_size(att['size'])}  •  {office_preview.NAMES[okind]}")
        if att["size"] > preview.MAX_PREVIEW_BYTES:
            self._message("warning", "Dosya önizleme için çok büyük",
                          f"{human_size(att['size'])} boyutundaki dosyayı uygulamada açabilir ya da kaydedebilirsiniz.",
                          ("Uygulamada aç", lambda: self.pane.open_attachment(att)))
            return
        self._gen += 1
        gen = self._gen
        cached = self._office_cache.get(id(att))
        if cached is not None and cached[0] is att:
            self._office_ready(gen, att, cached[1])
            return
        self._message(None, "Önizleme hazırlanıyor…", "")
        self.focus_set()
        from ..parsing import run_isolated
        data = att["data"]
        self.app.run_bg(lambda: run_isolated(office_preview.convert, okind, data),
                        lambda res: self._office_ready(gen, att, res), lambda e: self._failed(gen, e),
                        executor=self.app.local_executor)

    def _office_ready(self, gen, att, res):
        if gen != self._gen or not self.winfo_exists() or self.att is not att:
            return
        self._office_cache[id(att)] = (att, res)
        while len(self._office_cache) > 4:
            self._office_cache.pop(next(iter(self._office_cache)))
        info = [human_size(att["size"]), office_preview.NAMES[res["kind"]]]
        if res["kind"] == "xlsx":
            if self._sheet is None:
                self._sheet = SheetView(self.stage, self)
            self._sheet.load(res["sheets"])
            self._show_mode("sheet")
            n = len(res["sheets"])
            info.append(f"{n} sayfa")
            self._sheet.tree.focus_set()
        else:
            self._ensure_html()
            view = self._html
            self._show_mode("html")
            view.update_idletasks()             # tablo genişlikleri görünüm genişliğine göre hesaplanır
            view.set_html(res["html"])
            imgs = res.get("images") or {}
            for r in view.image_requests:
                src = r["src"]
                png = imgs.get(src[4:]) if src.lower().startswith("cid:") else None
                if png:
                    view.insert_image(r["n"], png)
            if res["kind"] == "pptx":
                info.append(f"{res.get('slides', 0)} slayt")
            elif res.get("truncated"):
                info.append("kısaltılmış önizleme")
            view.focus_set()
        self.lbl_info.configure(text="  •  ".join(info))

    def _ensure_html(self):
        if self._html is not None:
            return
        from .htmlview import HtmlView
        box = self._html_box = tk.Frame(self.stage, bg=P.surface)
        self._html = HtmlView(box, mail=True, on_link=self._open_link)
        sb = ttk.Scrollbar(box, orient="vertical", command=self._html.yview)
        self._html.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self._html.pack(side="left", fill="both", expand=True)
        for seq, fn in (("<Escape>", lambda e: self.close()), ("<Left>", lambda e: self.step_attachment(-1)),
                        ("<Right>", lambda e: self.step_attachment(1))):
            self._html.bind(seq, fn)

    def _open_link(self, url):
        self.pane._open_link(url)          # iletilerdeki bağlantılarla aynı kurallar (mailto -> yeni ileti)

    # ------------------------------------------------------------------ çizim
    def _view_size(self):
        self.canvas.update_idletasks()
        return max(120, self.canvas.winfo_width() - 48), max(120, self.canvas.winfo_height() - 48)

    def render(self):
        if self.att is None or self.kind not in ("image", "pdf"):
            return
        self._gen += 1
        gen, att, page, zoom = self._gen, self.att, self.page, self.zoom
        w, h = self._view_size()
        self._last_w = self.canvas.winfo_width()
        from ..parsing import run_isolated
        if self.kind == "pdf":
            job = lambda: run_isolated(preview.render_pdf_page, att["data"], page, w, zoom)  # noqa: E731
        else:
            job = lambda: run_isolated(preview.render_image, att["data"], w, h, zoom)  # noqa: E731
        self.app.run_bg(job, lambda res: self._rendered(gen, res), lambda e: self._failed(gen, e),
                        executor=self.app.local_executor)

    def _failed(self, gen, err):
        if gen != self._gen or not self.winfo_exists():
            return
        self._show_mode("canvas")
        text = (f"{err}." if isinstance(err, ValueError) else
                f"Dosya bozuk ya da desteklenmeyen bir biçimde olabilir.\n({err})")
        self._message("warning", "Bu dosya önizlenemiyor", text,
                      ("Uygulamada aç", lambda: self.att and self.pane.open_attachment(self.att)))

    def _rendered(self, gen, res):
        if gen != self._gen or not self.winfo_exists():
            return
        self._photo = tk.PhotoImage(data=base64.b64encode(res["png"]).decode("ascii"), format="png")
        c = self.canvas
        c.delete("all")
        cw, ch = c.winfo_width(), c.winfo_height()
        w, h = res["w"], res["h"]
        x = max(24, (cw - w) // 2)
        y = max(24, (ch - h) // 2) if self.kind == "image" else 24
        if self.kind == "pdf":       # sayfa gölgesi
            c.create_rectangle(x + 3, y + 3, x + w + 3, y + h + 3, fill=P.border_strong,
                               outline="")
        c.create_image(x, y, image=self._photo, anchor="nw")
        c.configure(scrollregion=(0, 0, max(cw, x + w + 24), max(ch, y + h + 24)))
        c.xview_moveto(0)
        c.yview_moveto(0)
        self.cur_scale = res["scale"]
        self.lbl_zoom.configure(text=f"%{round(self.cur_scale * 100)}")
        info = [human_size(self.att["size"])]
        if self.kind == "pdf":
            self.page, self.pages = res["page"], res["pages"]
            self.page_var.set(str(self.page + 1))
            self.lbl_pages.configure(text=f"/ {self.pages}")
            info.append(f"{self.pages} sayfa")
            if res.get("title"):
                info.append(res["title"])
        else:
            ow, oh = res["orig"]
            info.append(f"{ow} × {oh} piksel")
            if res.get("format"):
                info.append(res["format"])
            if res.get("frames", 1) > 1:
                info.append(f"hareketli, {res['frames']} kare (ilk kare)")
        self.lbl_info.configure(text="  •  ".join(info))

    def _message(self, icon_name, title, text, action=None):
        self._photo = None
        c = self.canvas
        c.delete("all")
        c.update_idletasks()
        cw, ch = max(c.winfo_width(), 300), max(c.winfo_height(), 300)
        y = ch // 2 - 60
        if icon_name:
            c.create_text(cw // 2, y, text=icon(icon_name), fill=P.muted, font=(F.icon or F.ui, 34))
        c.create_text(cw // 2, y + 50, text=title, fill=P.text, font=(F.semibold, 12))
        if text:
            c.create_text(cw // 2, y + 76, text=text, fill=P.muted, font=(F.ui, 9), justify="center",
                          width=min(560, cw - 40), anchor="n")
        if action:
            btn = IconButton(c, action[0], "open", action[1], variant="primary")
            c.create_window(cw // 2, y + 76 + (90 if text else 10), window=btn, anchor="n")
        c.configure(scrollregion=(0, 0, cw, ch))

    # ------------------------------------------------------------------ gezinme / yakınlaştırma
    def go_page(self, n):
        if self.kind != "pdf" or not (0 <= n < self.pages) or n == self.page:
            return
        self.page = n
        self.page_var.set(str(n + 1))
        self.render()

    def _page_entry(self, _e=None):
        try:
            self.go_page(int(self.page_var.get()) - 1)
        except ValueError:
            self.page_var.set(str(self.page + 1))

    def set_zoom(self, z):
        self.zoom = z
        self.render()

    def fit(self):
        self.set_zoom(0.0)

    def step_zoom(self, d):
        cur = self.cur_scale if self.zoom == 0 else self.zoom
        if d > 0:
            z = next((v for v in ZOOMS if v > cur + 0.01), ZOOMS[-1])
        else:
            z = next((v for v in reversed(ZOOMS) if v < cur - 0.01), ZOOMS[0])
        self.set_zoom(z)

    def _on_resize(self, e):
        if self.zoom != 0 or self.att is None or self.kind == "text" or abs(e.width - self._last_w) < 24:
            return
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(250, self._resize_now)

    def _resize_now(self):
        self._resize_job = None
        if self._photo is not None:
            self.render()

    def _wheel(self, e):
        c = self.canvas
        top, bottom = c.yview()
        if self.kind == "pdf" and e.delta < 0 and bottom >= 0.999 and self.page < self.pages - 1:
            self.go_page(self.page + 1)
            return
        if self.kind == "pdf" and e.delta > 0 and top <= 0.001 and self.page > 0:
            self.go_page(self.page - 1)
            return
        c.yview_scroll(-1 * (e.delta // 120) * 3, "units")

    def _ctrl_wheel(self, e):
        self.step_zoom(1 if e.delta > 0 else -1)
        return "break"


def _col_name(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _numeric(v: str) -> bool:
    v = v.strip().lstrip("%-+")
    return bool(v) and v[0].isdigit() and v.replace(".", "").replace(",", "").replace("%", "").isdigit()


class SheetView(tk.Frame):
    """Excel sayfalarını hızlı bir tabloda gösterir (ttk.Treeview); altta sayfa sekmeleri.
    Ctrl+C seçili satırları sekmeyle ayrılmış metin olarak kopyalar (Excel'e yapıştırılabilir)."""

    def __init__(self, master, viewer):
        super().__init__(master, bg=P.surface)
        self.viewer = viewer
        self.sheets = []
        self.cur = 0
        self.tab_buttons = []
        style = ttk.Style(self)
        style.configure("Sheet.Treeview", rowheight=22, font=(F.ui, 9))
        style.configure("Sheet.Treeview.Heading", font=(F.semibold, 9))
        grid = self._grid = tk.Frame(self, bg=P.surface)
        grid.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(grid, show="tree headings", style="Sheet.Treeview", selectmode="extended")
        vsb = ttk.Scrollbar(grid, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(grid, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        grid.rowconfigure(0, weight=1)
        grid.columnconfigure(0, weight=1)
        self.tree.tag_configure("odd", background=P.nav)
        self.note = tk.Label(self, bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.tabs = tk.Frame(self, bg=P.nav)
        self.tree.bind("<Control-c>", self.copy)
        self.tree.bind("<Control-a>", lambda e: (self.select_all(), "break")[1])
        self.tree.bind("<Escape>", lambda e: viewer.close())
        self.tree.bind("<Control-Next>", lambda e: (self.show(self.cur + 1), "break")[1])
        self.tree.bind("<Control-Prior>", lambda e: (self.show(self.cur - 1), "break")[1])
        self.menu = tk.Menu(self, tearoff=False)
        self.menu.add_command(label="Kopyala (Ctrl+C)", command=self.copy)
        self.menu.add_command(label="Tümünü seç (Ctrl+A)", command=self.select_all)
        self.tree.bind("<Button-3>", self._popup)

    def select_all(self):
        self.tree.selection_set(self.tree.get_children())

    def _popup(self, e):
        row = self.tree.identify_row(e.y)
        if row and row not in self.tree.selection():
            self.tree.selection_set(row)
        self.menu.tk_popup(e.x_root, e.y_root)
        self.menu.grab_release()

    def load(self, sheets):
        self.sheets = sheets
        for w in self.tabs.winfo_children():
            w.destroy()
        self.tab_buttons = []
        if len(sheets) > 1:
            tk.Label(self.tabs, text=icon("table"), bg=P.nav, fg=P.muted, font=(F.icon or F.ui, 10)).pack(
                side="left", padx=(10, 4))
            for i, sh in enumerate(sheets):
                b = tk.Label(self.tabs, text=sh["name"], bg=P.nav, fg=P.text, font=(F.ui, 9), padx=12, pady=4,
                             cursor="hand2")
                b.pack(side="left")
                b.bind("<ButtonRelease-1>", lambda e, i=i: self.show(i))
                self.tab_buttons.append(b)
            self.tabs.pack(fill="x", side="bottom", before=self._grid)
        else:
            self.tabs.pack_forget()
        self.show(0)

    def show(self, i):
        if not self.sheets:
            return
        i = max(0, min(i, len(self.sheets) - 1))
        self.cur = i
        for n, b in enumerate(self.tab_buttons):
            on = n == i
            b.configure(bg=P.surface if on else P.nav, fg=P.brand if on else P.text,
                        font=(F.semibold if on else F.ui, 9))
        sh = self.sheets[i]
        rows = sh["rows"]
        ncols = max((len(r) for r in rows), default=0)
        t = self.tree
        t.delete(*t.get_children())
        cols = [_col_name(c) for c in range(ncols)]
        t.configure(columns=cols, displaycolumns=cols)
        t.heading("#0", text="")
        t.column("#0", width=48, minwidth=36, stretch=False, anchor="e")
        import tkinter.font as tkfont
        fnt = tkfont.Font(family=F.ui, size=9)
        sample = rows[:300]
        for c, name in enumerate(cols):
            vals = [r[c] for r in sample if c < len(r) and r[c]]
            longest = max(vals, key=len, default="")
            w = max(56, min(340, fnt.measure(longest[:60]) + 18))
            t.heading(name, text=name)
            num = sum(1 for v in vals if _numeric(v))
            t.column(name, width=w, minwidth=30, stretch=False, anchor="e" if vals and num * 2 > len(vals) else "w")
        for n, r in enumerate(rows, 1):
            t.insert("", "end", text=str(n), values=[v.replace("\n", " ") for v in r],
                     tags=("odd",) if n % 2 == 0 else ())
        notes = []
        if not rows:
            notes.append("Bu sayfa boş (grafik ya da yalnızca biçim içeriyor olabilir).")
        if sh.get("truncated"):
            notes.append("Sayfa çok büyük: ilk satır / sütunlar gösteriliyor; tamamı için dosyayı Excel'de açın.")
        if notes:
            self.note.configure(text="   " + "  ".join(notes))
            self.note.pack(fill="x", side="bottom", before=self._grid)
        else:
            self.note.pack_forget()
        t.yview_moveto(0)
        t.xview_moveto(0)

    def copy(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return "break"
        lines = ["\t".join(str(v) for v in self.tree.item(i, "values")) for i in sel]
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))
        set_status = getattr(self.viewer.app, "set_status", None)
        if callable(set_status):
            set_status(f"{len(lines)} satır kopyalandı — Excel'e yapıştırabilirsiniz.")
        return "break"
