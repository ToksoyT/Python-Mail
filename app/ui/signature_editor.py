"""İmza düzenleyici: birden çok imza, her biri için düz metin ve HTML sürümü, canlı önizleme,
hazır şablonlar, satır içi logo, yeni ileti / yanıt için varsayılan imza seçimi ve imzada kullanılan
kişisel bilgiler (ad, unvan, departman, telefon...) — elle yazılan değerler önizlemeye anında yansır."""
from __future__ import annotations

import base64
import copy
import io
import json
import tempfile
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

from .. import signatures as S
from .features import _Dialog, _label
from .htmlview import HtmlView
from .theme import F, P, IconButton, icon

NONE_LABEL = "(İmza yok)"


class SignatureEditor(_Dialog):
    def __init__(self, app, select_id=None, on_saved=None, parent=None, cfg=None, fields=None, on_fields=None,
                 order=None, hidden=None):
        """fields/order/hidden: imza bilgileri, alan sırası ve gizli alanların başlangıç değerleri (Ayarlar
        penceresinin henüz kaydedilmemiş formu); on_fields(raw, order, hidden): kaydedince bunlar ayarlara değil
        bu geri çağrıya verilir (Ayarlar formu günceller)."""
        super().__init__(parent or app, "İmzalar", "signature", 1240, 800,
                         "Her imzanın düz metin ve HTML sürümünü hazırlayın. Alıcının programı HTML gösteriyorsa "
                         "biçimli imza, göstermiyorsa düz metin imza görünür.")
        self.app = app
        self.cfg = cfg or self.app.cfg
        S.ensure(self.cfg)
        self.on_saved = on_saved
        self.on_fields = on_fields
        self._raw0 = dict(fields) if fields else S.raw_from_cfg(self.cfg)
        o, h = S.layout_of(self.cfg)
        self._order0 = S.norm_order(order) if order is not None else o
        self._hidden0 = list(hidden) if hidden is not None else h
        self.fvars: dict[str, tk.StringVar] = {}
        self.items = copy.deepcopy(self.cfg.signatures.items)
        self.cur: dict | None = None
        self._job = None
        self._loading = False
        self.minsize(980, 640)

        bar = self.footer([("Kaydet", self.save, "primary")])
        self.saved_lbl = tk.Label(bar, text="Değişiklikler otomatik kaydedilir.", bg=P.nav, fg=P.muted,
                                  font=(F.ui, 9), anchor="w")
        self.saved_lbl.pack(side="left", padx=16)
        self._autosave_job = None
        self._last_snapshot = None
        self.protocol("WM_DELETE_WINDOW", self.save)
        self._build_defaults()
        paned = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0)
        paned.pack(fill="both", expand=True, padx=22, pady=(0, 8))
        paned.add(self._build_list(paned), width=300)
        paned.add(self._build_editor(paned))
        self._reload_list(select_id or (self.items[0]["id"] if self.items else None))
        self.grab_set()

    # ------------------------------------------------------------------ arayüz
    def _build_list(self, parent):
        left = tk.Frame(parent, bg=P.nav)
        tk.Label(left, text="İMZALARIM", bg=P.nav, fg=P.muted, font=(F.semibold, 8)).pack(anchor="w", padx=12,
                                                                                           pady=(10, 4))
        self.lb = tk.Listbox(left, activestyle="none", bg=P.nav, fg=P.text, relief="flat", bd=0,
                             highlightthickness=0, font=(F.ui, 10), selectbackground=P.select,
                             selectforeground=P.text, exportselection=False)
        self.lb.pack(fill="x", padx=4)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._select())
        bar = tk.Frame(left, bg=P.nav)
        bar.pack(fill="x", padx=4, pady=6)
        IconButton(bar, "Yeni", "add", self.new, bg=P.nav, padx=8).pack(side="left")
        IconButton(bar, icon_name="page", command=self.duplicate, tooltip="Çoğalt", bg=P.nav, padx=8).pack(
            side="left")
        IconButton(bar, icon_name="delete", command=self.delete, tooltip="Sil", bg=P.nav, padx=8).pack(side="left")
        self.lb.configure(height=4)
        self._build_fields(left)
        return left

    def _build_fields(self, parent):
        """İmzada {alan} yerine geçen kişisel bilgiler; sırası sürükleyerek değişir, liste kaydırılabilir."""
        from .sig_fields import FieldList
        tk.Frame(parent, bg=P.border, height=1).pack(fill="x", padx=10, pady=(2, 0))
        head = tk.Frame(parent, bg=P.nav)
        head.pack(fill="x", padx=12, pady=(10, 0))
        tk.Label(head, text="BİLGİLERİM VE ALAN SIRASI", bg=P.nav, fg=P.muted, font=(F.semibold, 8)).pack(
            side="left")
        tk.Label(parent, text="Satırı ≡ tutamacından sürükleyerek imzadaki sırasını değiştirin (sağ tık: taşı / "
                              "gizle). Boş ya da gizli alan imzada görünmez.",
                 bg=P.nav, fg=P.muted, font=(F.ui, 8), anchor="w", justify="left", wraplength=280).pack(
            fill="x", padx=12, pady=(2, 6))
        for key, _label_, _where in S.PROFILE_FIELDS:
            var = tk.StringVar(value=self._raw0.get(key, ""))
            var.trace_add("write", lambda *_: self._schedule_render())
            self.fvars[key] = var
        self.name_hint = tk.Label(parent, text="", bg=P.nav, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.name_hint.pack(fill="x", padx=12, pady=(0, 6), side="bottom")
        self.flist = FieldList(parent, self.fvars, self._raw0.get("email", ""), self._order0, self._hidden0,
                               on_change=self._layout_changed, bg=P.nav, label_width=11)
        self.flist.pack(fill="both", expand=True, padx=(8, 4), pady=(0, 4))

    def raw_fields(self) -> dict:
        raw = dict(self._raw0)
        raw.update({k: v.get() for k, v in self.fvars.items()})
        return raw

    def _vals(self) -> dict:
        return S.hide(S.build_values(self.raw_fields()), self.flist.hidden)

    # ------------------------------------------------------------------ tasarım (sıralanabilir)
    def _layout_changed(self):
        """Alan sırası / gizli alanlar değişti: tasarımlı imzanın kaynağı yeniden üretilir."""
        if self.cur is not None and self.cur.get("style"):
            self._put_sources(*S.sources(self.cur, self.flist.order))
        self._schedule_render()

    def _put_sources(self, text, html_src):
        self._loading = True
        for w, val in ((self.text_src, text), (self.html_src, html_src)):
            w.delete("1.0", "end")
            w.insert("1.0", val or "")
            w.edit_modified(False)
        self._loading = False

    def _style_status(self):
        st = self.cur.get("style") if self.cur else None
        if st:
            self.style_lbl.configure(text=f"Tasarım: {st}  ·  alan sırası soldan değiştirilebilir", fg=P.brand_text)
        elif self.cur:
            self.style_lbl.configure(text="Elle düzenlenmiş imza  ·  alan sırası uygulanmaz (Şablon ile tasarıma "
                                          "dönebilirsiniz)", fg=P.muted)
        else:
            self.style_lbl.configure(text="")

    def _check_manual(self):
        """Kaynak elle değiştiyse imza tasarımdan kopar (kullanıcının yazdığı korunur)."""
        if self.cur is None or not self.cur.get("style"):
            return
        text, html_src = S.sources(self.cur, self.flist.order)
        if self.text_src.get("1.0", "end-1c") != text or self.html_src.get("1.0", "end-1c") != html_src:
            self.cur.pop("style", None)
            self._style_status()

    def _schedule_render(self):
        if self._loading:
            return
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(200, self._render)

    def _build_editor(self, parent):
        right = tk.Frame(parent, bg=P.surface)
        row = tk.Frame(right, bg=P.surface)
        row.pack(fill="x", padx=14, pady=(8, 6))
        _label(row, "İmza adı").pack(side="left", padx=(0, 8))
        self.name = tk.StringVar()
        self.name.trace_add("write", lambda *_: self._name_changed())
        ttk.Entry(row, textvariable=self.name, width=30).pack(side="left")
        self.style_lbl = tk.Label(row, text="", bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.style_lbl.pack(side="left", padx=(12, 0))
        self.fields_menu = tk.Menu(self, tearoff=False)
        IconButton(row, "Alan ekle", "contact", menu=self.fields_menu,
                   tooltip="Ad, unvan, telefon gibi bilgileriniz gönderimde otomatik doldurulur").pack(side="right")

        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True, padx=14, pady=(0, 4))
        self.nb.add(self._build_text_tab(self.nb), text="  Düz metin  ")
        self.nb.add(self._build_html_tab(self.nb), text="  HTML (biçimli)  ")
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._fill_fields_menu())
        self._fill_fields_menu()
        tk.Label(right, text="İpucu: [[ ... ]] içine aldığınız bölüm, içindeki alan boşsa gizlenir — ör. "
                             "[[Tel: {phone}]]. Alan değerleri soldaki 'Bilgilerim' bölümünden gelir.",
                 bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w").pack(fill="x", padx=14, pady=(0, 4))
        return right

    def _build_text_tab(self, nb):
        f = tk.Frame(nb, bg=P.surface)
        split = tk.PanedWindow(f, orient="horizontal", bg=P.border, sashwidth=1, bd=0)
        split.pack(fill="both", expand=True)
        src = tk.Frame(split, bg=P.surface)
        _label(src, "Şablon").pack(anchor="w", padx=10, pady=(8, 2))
        self.text_src = tk.Text(src, font=("Calibri", 11), wrap="word", relief="flat", bd=0, undo=True,
                                bg=P.surface, fg=P.text, insertbackground=P.text, padx=10, pady=8,
                                highlightthickness=1, highlightbackground=P.border, highlightcolor=P.brand)
        self.text_src.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.text_src.bind("<<Modified>>", self._modified)
        split.add(src, width=470)
        prev = tk.Frame(split, bg=P.surface)
        _label(prev, "Önizleme (bilgileriniz doldurulmuş)").pack(anchor="w", padx=10, pady=(8, 2))
        self.text_prev = tk.Text(prev, font=("Calibri", 11), wrap="word", relief="flat", bd=0, bg="#FFFFFF",
                                 fg="#242424", padx=14, pady=10, highlightthickness=1,
                                 highlightbackground=P.border, state="disabled")
        self.text_prev.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        split.add(prev)
        return f

    def _build_html_tab(self, nb):
        f = tk.Frame(nb, bg=P.surface)
        tools = tk.Frame(f, bg=P.surface)
        tools.pack(fill="x", padx=6, pady=(6, 2))
        tm = tk.Menu(self, tearoff=False)
        for name in S.TEMPLATES:
            tm.add_command(label=name, command=lambda n=name: self.apply_template(n))
        IconButton(tools, "Şablon", "template", menu=tm, tooltip="Hazır kurumsal tasarımlar").pack(side="left")
        IconButton(tools, "Metinden oluştur", "sync", self.from_text,
                   tooltip="Düz metin imzadan biçimli HTML üret").pack(side="left")
        tk.Frame(tools, bg=P.border, width=1, height=22).pack(side="left", padx=6)
        for ic, tag, tip in (("bold", "b", "Kalın"), ("italic", "i", "İtalik"), ("underline", "u", "Altı çizili")):
            IconButton(tools, icon_name=ic, command=lambda t=tag: self.wrap(f"<{t}>", f"</{t}>"), tooltip=tip,
                       padx=7).pack(side="left")
        IconButton(tools, icon_name="color", command=self.color, tooltip="Yazı rengi", padx=7).pack(side="left")
        IconButton(tools, icon_name="link", command=self.link, tooltip="Bağlantı", padx=7).pack(side="left")
        IconButton(tools, "Resim / logo", "photo", self.add_image,
                   tooltip="Resim imzaya gömülür (alıcı indirmeden görür)").pack(side="left")
        IconButton(tools, "Tarayıcıda önizle", "globe", self.browser_preview,
                   tooltip="Birebir görünüm için varsayılan tarayıcıda açar").pack(side="right")

        split = tk.PanedWindow(f, orient="horizontal", bg=P.border, sashwidth=1, bd=0)
        split.pack(fill="both", expand=True)
        src = tk.Frame(split, bg=P.surface)
        _label(src, "HTML kaynağı").pack(anchor="w", padx=10, pady=(6, 2))
        self.html_src = tk.Text(src, font=("Consolas", 10), wrap="word", relief="flat", bd=0, undo=True,
                                bg=P.surface, fg=P.text, insertbackground=P.text, padx=10, pady=8,
                                highlightthickness=1, highlightbackground=P.border, highlightcolor=P.brand)
        self.html_src.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.html_src.tag_configure("tag", foreground="#2F7FC1" if not P.dark else "#7FB8E8")
        self.html_src.tag_configure("attr", foreground="#A31515" if not P.dark else "#E8A07F")
        self.html_src.tag_configure("ph", foreground=P.brand_text, font=("Consolas", 10, "bold"))
        self.html_src.bind("<<Modified>>", self._modified)
        self.img_info = tk.Label(src, bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w")
        self.img_info.pack(fill="x", padx=10, pady=(0, 8))
        split.add(src, width=520)
        prev = tk.Frame(split, bg=P.surface)
        _label(prev, "Canlı önizleme").pack(anchor="w", padx=10, pady=(6, 2))
        self.html_prev = HtmlView(prev, highlightthickness=1, highlightbackground=P.border)
        self.html_prev.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        tk.Label(prev, text="Önizleme yaklaşıktır; birebir görünüm için 'Tarayıcıda önizle'.", bg=P.surface,
                 fg=P.muted, font=(F.ui, 8), anchor="w").pack(fill="x", padx=10, pady=(0, 8))
        split.add(prev)
        return f

    def _build_defaults(self):
        box = tk.Frame(self, bg=P.surface)
        box.pack(side="bottom", fill="x", padx=22, pady=(4, 10))
        tk.Label(box, text=icon("settings"), bg=P.surface, fg=P.muted, font=(F.icon or F.ui, 11)).pack(
            side="left", padx=(0, 6))
        tk.Label(box, text="Varsayılan imza —", bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(side="left")
        _label(box, "Yeni iletiler:").pack(side="left", padx=(10, 4))
        self.def_new = tk.StringVar()
        self.cb_new = ttk.Combobox(box, textvariable=self.def_new, state="readonly", width=24)
        self.cb_new.pack(side="left")
        _label(box, "Yanıtlar / iletmeler:").pack(side="left", padx=(16, 4))
        self.def_reply = tk.StringVar()
        self.cb_reply = ttk.Combobox(box, textvariable=self.def_reply, state="readonly", width=24)
        self.cb_reply.pack(side="left")
        s = self.cfg.signatures
        self._def_ids = {"new": s.default_new, "reply": s.default_reply}
        for cb in (self.cb_new, self.cb_reply):
            cb.bind("<<ComboboxSelected>>", lambda e: self._schedule_autosave())

    # ------------------------------------------------------------------ liste
    def _reload_list(self, select_id=None):
        self.lb.delete(0, "end")
        for it in self.items:
            self.lb.insert("end", "  " + (it["name"] or "(adsız)"))
        names = [NONE_LABEL] + [it["name"] for it in self.items]
        for cb, var, key in ((self.cb_new, self.def_new, "new"), (self.cb_reply, self.def_reply, "reply")):
            cb.configure(values=names)
            it = next((x for x in self.items if x["id"] == self._def_ids[key]), None)
            var.set(it["name"] if it else NONE_LABEL)
        idx = next((i for i, it in enumerate(self.items) if it["id"] == select_id), 0 if self.items else None)
        if idx is None:
            self.cur = None
            self._load(None)
            return
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(idx)
        self.lb.see(idx)
        self._select()

    def _remember_defaults(self):
        for var, key in ((self.def_new, "new"), (self.def_reply, "reply")):
            it = next((x for x in self.items if x["name"] == var.get()), None)
            self._def_ids[key] = it["id"] if it else ""

    def _select(self):
        sel = self.lb.curselection()
        if not sel:
            return
        self._store()
        self.cur = self.items[sel[0]]
        self._load(self.cur)

    def _load(self, it):
        self._loading = True
        self.name.set(it["name"] if it else "")
        srcs = S.sources(it, self.flist.order) if it else ("", "")
        for w, val in ((self.text_src, srcs[0]), (self.html_src, srcs[1])):
            w.delete("1.0", "end")
            w.insert("1.0", val or "")
            w.edit_reset()
            w.edit_modified(False)
        self._loading = False
        self._style_status()
        self._render()

    def _store(self):
        if self.cur is None:
            return
        self.cur["text"] = self.text_src.get("1.0", "end-1c").rstrip()
        self.cur["html"] = self.html_src.get("1.0", "end-1c").strip()

    def _name_changed(self):
        if self._loading or self.cur is None:
            return
        self._remember_defaults()
        self.cur["name"] = self.name.get().strip()
        self._schedule_autosave()
        i = self.items.index(self.cur)
        self.lb.delete(i)
        self.lb.insert(i, "  " + (self.cur["name"] or "(adsız)"))
        self.lb.selection_set(i)
        names = [NONE_LABEL] + [it["name"] for it in self.items]
        for cb, var, key in ((self.cb_new, self.def_new, "new"), (self.cb_reply, self.def_reply, "reply")):
            cb.configure(values=names)
            it = next((x for x in self.items if x["id"] == self._def_ids[key]), None)
            var.set(it["name"] if it else NONE_LABEL)

    def new(self):
        self._store()
        self._remember_defaults()
        n = 1
        while any(it["name"] == f"Yeni imza {n}" for it in self.items):
            n += 1
        it = S.new_signature(f"Yeni imza {n}")
        it["style"] = "Kurumsal (renk çubuğu)"
        it["text"], it["html"] = S.sources(it, self.flist.order)
        self.items.append(it)
        self._reload_list(it["id"])

    def duplicate(self):
        if self.cur is None:
            return
        self._store()
        self._remember_defaults()
        it = copy.deepcopy(self.cur)
        it["id"] = S.new_signature("")["id"]
        it["name"] = f"{self.cur['name']} (kopya)"
        self.items.append(it)
        self._reload_list(it["id"])

    def delete(self):
        if self.cur is None:
            return
        if not messagebox.askyesno("İmzalar", f"'{self.cur['name']}' imzası silinsin mi?", parent=self):
            return
        self._remember_defaults()
        for key in ("new", "reply"):
            if self._def_ids[key] == self.cur["id"]:
                self._def_ids[key] = ""
        self.items.remove(self.cur)
        self.cur = None
        self._reload_list()
        self._schedule_autosave()

    # ------------------------------------------------------------------ önizleme
    def _modified(self, e):
        w = e.widget
        if not w.edit_modified():
            return
        w.edit_modified(False)
        if self._loading:
            return
        self._check_manual()
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self._render)

    def _highlight(self):
        t = self.html_src
        for tag in ("tag", "attr", "ph"):
            t.tag_remove(tag, "1.0", "end")
        src = t.get("1.0", "end-1c")
        if len(src) > 60_000:
            return
        import re
        for m in re.finditer(r"</?[a-zA-Z][^>]*>", src):
            t.tag_add("tag", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
            for a in re.finditer(r"\"[^\"]*\"|'[^']*'", m.group(0)):
                t.tag_add("attr", f"1.0+{m.start() + a.start()}c", f"1.0+{m.start() + a.end()}c")
        for m in re.finditer(r"\{(" + "|".join(S.FIELDS) + r")\}|\[\[|\]\]", src):
            t.tag_add("ph", f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    def _render(self):
        self._job = None
        if not self.winfo_exists():
            return
        self._store()
        vals = self._vals()
        raw = self.raw_fields()
        self.name_hint.configure(text="" if (raw.get("display_name") or "").strip() else
                                 f"Ad boşsa imzada '{S.name_from_email(raw.get('email', ''))}' yazılır.")
        text = S.render_text(self.text_src.get("1.0", "end-1c"), vals)
        self.text_prev.configure(state="normal")
        self.text_prev.delete("1.0", "end")
        self.text_prev.insert("1.0", "İleti metni burada yer alır…\n\n", ("muted",))
        self.text_prev.tag_configure("muted", foreground="#8A8886", font=("Calibri", 11, "italic"))
        self.text_prev.insert("end", text)
        self.text_prev.configure(state="disabled")
        it = self.cur or {"images": {}}
        src = self.html_src.get("1.0", "end-1c")
        out = S.render_html(src, vals, it.get("images"))
        imgs = {cid: S.image_bytes(it, cid)[0] for cid in (it.get("images") or {}) if S.image_bytes(it, cid)}
        self.html_prev.set_html(out or "<i>(HTML imza boş — gönderimde düz metin imza kullanılır)</i>", imgs,
                                prefix="İleti metni burada yer alır…")
        self._highlight()
        self._schedule_autosave()
        names = sorted((it.get("images") or {}).keys())
        self.img_info.configure(text=("Gömülü resimler: " + ", ".join(f"cid:{n}" for n in names)) if names else "")

    # ------------------------------------------------------------------ HTML araçları
    def _fill_fields_menu(self):
        self.fields_menu.delete(0, "end")
        for key, label in S.FIELDS.items():
            self.fields_menu.add_command(label=f"{label}   {{{key}}}", command=lambda k=key: self._insert_field(k))
        self.fields_menu.add_separator()
        self.fields_menu.add_command(label="Koşullu bölüm   [[ … ]]", command=lambda: self.wrap("[[", "]]"))

    def _active_src(self):
        return self.html_src if self.nb.index("current") == 1 else self.text_src

    def _insert_field(self, key):
        w = self._active_src()
        w.insert("insert", "{" + key + "}")
        w.focus_set()

    def wrap(self, before, after):
        w = self._active_src()
        try:
            a, b = w.index("sel.first"), w.index("sel.last")
            w.insert(b, after)
            w.insert(a, before)
        except tk.TclError:
            w.insert("insert", before + after)
            w.mark_set("insert", f"insert-{len(after)}c")
        w.focus_set()

    def color(self):
        c = colorchooser.askcolor(color=self.cfg.company.brand_color, parent=self, title="Yazı rengi")[1]
        if c:
            self.nb.select(1)
            self.wrap(f'<span style="color:{c}">', "</span>")

    def link(self):
        url = simpledialog.askstring("Bağlantı", "Adres (https://… veya mailto:…):", parent=self)
        if not url:
            return
        if not url.lower().startswith(("http://", "https://", "mailto:", "tel:")):
            url = "https://" + url
        self.nb.select(1)
        w = self.html_src
        try:
            w.index("sel.first")
            self.wrap(f'<a href="{url}">', "</a>")
        except tk.TclError:
            w.insert("insert", f'<a href="{url}">{url.split(":", 1)[-1].lstrip("/")}</a>')

    def add_image(self, cid=None):
        if self.cur is None:
            return
        path = filedialog.askopenfilename(parent=self, title="Resim / logo seç",
                                          filetypes=[("Resimler", "*.png *.jpg *.jpeg *.gif *.bmp"),
                                                     ("Tüm dosyalar", "*.*")])
        if not path:
            return
        try:
            data, ctype, w, h = _prepare_image(Path(path).read_bytes())
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("Resim", f"Resim eklenemedi:\n{e}", parent=self)
            return
        images = self.cur.setdefault("images", {})
        if cid is None:
            cid, n = "logo", 1
            while cid in images:
                n += 1
                cid = f"logo{n}"
        images[cid] = {"type": ctype, "data": base64.b64encode(data).decode("ascii")}
        self.nb.select(1)
        src = self.html_src.get("1.0", "end-1c")
        if f"cid:{cid}" not in src:
            show_w = min(w, 160)
            self.html_src.insert("insert", f'<img src="cid:{cid}" alt="Logo" width="{show_w}">')
        self._render()

    def apply_template(self, name):
        if self.cur is None:
            return
        cur = self.html_src.get("1.0", "end-1c").strip()
        if cur and not self.cur.get("style") and not messagebox.askyesno(
                "Şablon", "Elle düzenlediğiniz imzanın yerine bu tasarım konulsun mu?", parent=self):
            return
        self.cur["style"] = name
        self._put_sources(*S.sources(self.cur, self.flist.order))
        self.nb.select(1)
        self._style_status()
        self._render()
        if "cid:logo" in S.TEMPLATES[name] and "logo" not in (self.cur.get("images") or {}):
            if messagebox.askyesno("Logo", "Bu şablon bir logo içeriyor. Şimdi logo resmi seçmek ister misiniz?",
                                   parent=self):
                self.add_image(cid="logo")

    def from_text(self):
        if self.cur is None:
            return
        text = self.text_src.get("1.0", "end-1c")
        if not text.strip():
            messagebox.showinfo("İmzalar", "Önce düz metin imzayı yazın.", parent=self)
            return
        if self.html_src.get("1.0", "end-1c").strip() and not messagebox.askyesno(
                "Metinden oluştur", "Mevcut HTML imzanın yerine metinden oluşturulsun mu?", parent=self):
            return
        self.cur.pop("style", None)
        self.html_src.delete("1.0", "end")
        self.html_src.insert("1.0", S.html_from_text(text))
        self.nb.select(1)
        self._style_status()
        self._render()

    def browser_preview(self):
        if self.cur is None:
            return
        self._store()
        _t, src = S.sources(self.cur, self.flist.order)
        out = S.render_html(src or S.html_from_text(self.cur.get("text", "")),
                            self._vals(), self.cur.get("images"))
        from ..utils import safe_html_document
        folder = Path(tempfile.gettempdir()) / "KurumsalPosta"
        folder.mkdir(exist_ok=True)
        path = folder / f"imza_{self.cur['id']}.html"
        path.write_text(safe_html_document(S.preview_document(out, self.cur)), encoding="utf-8")
        webbrowser.open(path.as_uri())

    # ------------------------------------------------------------------ kaydet
    # ------------------------------------------------------------------ kaydet (otomatik)
    def _schedule_autosave(self):
        if self._loading or not hasattr(self, "saved_lbl"):
            return
        if self._autosave_job:
            self.after_cancel(self._autosave_job)
        self._autosave_job = self.after(600, self._autosave)

    def _validate(self) -> str | None:
        names = [it["name"].strip() for it in self.items]
        if any(not n for n in names):
            return "İmza adı boş olamaz."
        if len(set(n.casefold() for n in names)) != len(names):
            return "İki imza aynı adı taşıyamaz."
        return None

    def _persist(self) -> bool:
        """Değişiklikleri hemen ayarlara yazar; değişmemişse diske dokunmaz. Geçersizse False."""
        self._autosave_job = None
        if not self.winfo_exists():
            return False
        self._store()
        self._remember_defaults()
        err = self._validate()
        if err:
            self.saved_lbl.configure(text=f"Kaydedilmedi: {err}", fg="#C50F1F")
            return False
        order, hidden = list(self.flist.order), list(self.flist.hidden)
        items = copy.deepcopy(self.items)
        for it in items:                 # tasarımlı imzalar güncel sıradan; kullanılmayan gömülü resimler atılır
            if it.get("style"):
                it["text"], it["html"] = S.sources(it, order)
            src = it.get("html") or ""
            it["images"] = {k: v for k, v in (it.get("images") or {}).items() if f"cid:{k}" in src}
        raw = self.raw_fields()
        snap = json.dumps([items, self._def_ids, raw, order, hidden], sort_keys=True, ensure_ascii=False)
        if snap == self._last_snapshot:
            return True
        s = self.cfg.signatures
        s.items = items
        s.default_new, s.default_reply = self._def_ids["new"], self._def_ids["reply"]
        s.migrated = True
        if self.on_fields:                 # Ayarlar penceresinden açıldı: o form da anında kaydeder
            self.on_fields(raw, order, hidden)
        else:
            S.apply_raw(self.cfg, raw)
            s.field_order, s.hidden_fields = order, hidden
        try:
            self.cfg.save()
        except OSError as e:
            self.saved_lbl.configure(text=f"Kaydedilemedi: {e}", fg="#C50F1F")
            return False
        self._last_snapshot = snap
        self.saved_lbl.configure(text=f"✓ Otomatik kaydedildi  {time.strftime('%H:%M:%S')}", fg=P.muted)
        return True

    def _autosave(self):
        self._persist()

    def save(self):
        """Kaydet ve kapat (pencerenin X düğmesi de aynı)."""
        if self._autosave_job:
            self.after_cancel(self._autosave_job)
            self._autosave_job = None
        if not self._persist():
            err = self._validate()
            if err and not messagebox.askyesno(
                    "İmzalar", f"{err}\n\nSon geçerli hâli kayıtlı. Bu değişiklik kaydedilmeden kapatılsın mı?",
                    parent=self):
                return
        db = getattr(self.app, "db", None)
        if db is not None:
            db.log("SIGNATURES", f"{len(self.cfg.signatures.items)} imza kaydedildi")
        if self.on_saved:
            self.on_saved()
        self.destroy()


def _prepare_image(raw: bytes):
    """Resmi doğrular, en fazla 600 px genişliğe indirir; (bayt, tür, genişlik, yükseklik)."""
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 40_000_000
    img = Image.open(io.BytesIO(raw))
    img.load()
    if img.width > 600:
        img = img.resize((600, max(1, round(img.height * 600 / img.width))), Image.LANCZOS)
    has_alpha = img.mode in ("RGBA", "LA", "P") and ("A" in img.mode or "transparency" in img.info)
    img = img.convert("RGBA" if has_alpha else "RGB")
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    data, ctype = buf.getvalue(), "image/png"
    if len(data) > S.MAX_IMAGE_BYTES and not has_alpha:
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        data, ctype = buf.getvalue(), "image/jpeg"
    if len(data) > S.MAX_IMAGE_BYTES:
        raise ValueError(f"Resim çok büyük ({len(data) // 1024} KB). En fazla {S.MAX_IMAGE_BYTES // 1024} KB.")
    return data, ctype, img.width, img.height
