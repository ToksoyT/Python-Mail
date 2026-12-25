"""Adres defteri (salt okunur): şirket dizini, kişiler, gruplar, CSV dışa aktarma, alıcı seçici."""
from __future__ import annotations

import csv
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from ..utils import format_address, is_internal, parse_recipients
from .theme import F, P, IconButton, SearchBox, hline, icon, style_toplevel
from .widgets import center_window

COLUMNS = [("name", "Ad Soyad", 170), ("email", "E-posta", 230), ("company", "Şirket", 120),
           ("department", "Departman", 120), ("title", "Ünvan", 120), ("phone", "Telefon", 105),
           ("mobile", "Cep", 105)]

EXPORT_FIELDS = ["name", "email", "company", "department", "title", "phone", "mobile", "notes"]
EXPORT_HEADERS = ["Ad Soyad", "E-posta", "Şirket", "Departman", "Ünvan", "Telefon", "Cep", "Notlar"]


class AddressBookWindow(tk.Toplevel):
    def __init__(self, app, picker=None, parent=None):
        # parent: açan pencere (ör. yeni ileti). Sahibi o olur ki kapanınca / açılınca ana pencere öne fırlamasın.
        owner = parent or app
        super().__init__(owner)
        self.app = app
        self.owner = owner
        self.db = app.db
        self.picker = picker
        style_toplevel(self)
        self.title("Adres Defteri" + (" — Alıcı Seç" if picker else ""))
        center_window(self, owner, min(1280, app.winfo_screenwidth() - 60), 680)
        self.minsize(850, 450)
        self._build()
        self.reload_groups()
        self.reload()
        self.search.focus_set()
        if picker:
            self.transient(owner)
            self.bind("<Destroy>", self._return_to_owner, add="+")
            self.protocol("WM_DELETE_WINDOW", self.cancel)
            self.bind("<Escape>", lambda e: self.cancel())
            self.tree.bind("<Return>", lambda e: (self._pick("to"), "break")[1])
        self.lift()
        self.focus_force()

    def _return_to_owner(self, e):
        """Seçici kapanınca odak onu açan pencereye döner (ana pencere araya girmez)."""
        if e.widget is self and self.owner is not self.app:
            try:
                self.owner.after_idle(lambda: self.owner.winfo_exists() and (self.owner.lift(), self.owner.focus_force()))
            except tk.TclError:
                pass

    # ---------------------------------------------------------------- arayüz
    def _build(self):
        head = tk.Frame(self, bg=P.surface)
        head.pack(fill="x", padx=18, pady=(14, 6))
        tk.Label(head, text=icon("people"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 18)).pack(side="left")
        tk.Label(head, text="Adres Defteri" + (" — Alıcı seçin" if self.picker else ""), bg=P.surface, fg=P.text,
                 font=(F.semibold, 16)).pack(side="left", padx=10)
        self.search = SearchBox(head, "Kişi, departman veya şirket ara", width=30, on_change=lambda _: self._on_search())
        self.search.pack(side="right")

        bar = tk.Frame(self, bg=P.surface)
        bar.pack(fill="x", padx=12, pady=(0, 6))
        # Adres defteri salt okunurdur: kişi / grup ekleme, düzenleme ve silme yoktur.
        IconButton(bar, "E-posta gönder", "mail", self.mail_selected, variant="primary").pack(side="left",
                                                                                             padx=(0, 8))
        IconButton(bar, "Dizini yenile", "sync", lambda: self._start_directory_load(force=True),
                   tooltip="Şirket dizinini sunucudan yeniden indir").pack(side="left")
        IconButton(bar, "Dışa aktar", "export", self.export_csv,
                   tooltip="Listelenen kişileri CSV dosyasına kaydet").pack(side="right")
        hline(self)

        paned = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0)
        paned.pack(fill="both", expand=True)
        left = tk.Frame(paned, bg=P.nav)
        self.group_tree = ttk.Treeview(left, show="tree", selectmode="browse", style="Nav.Treeview")
        self.group_tree.pack(fill="both", expand=True, pady=(8, 0))
        tk.Label(left, text="Adres defteri salt okunurdur; kişi ve gruplarda değişiklik yapılamaz.",
                 bg=P.nav, fg=P.muted, font=(F.ui, 8), justify="left", wraplength=220, anchor="w"
                 ).pack(fill="x", side="bottom", padx=10, pady=8, before=self.group_tree)
        self.group_tree.bind("<<TreeviewSelect>>", lambda e: self.reload())
        paned.add(left, width=240, minsize=180)

        right = ttk.Frame(paned)
        self.tree = ttk.Treeview(right, columns=[c for c, _, _ in COLUMNS], show="headings", selectmode="extended")
        for key, text, width in COLUMNS:
            self.tree.heading(key, text=text, anchor="w", command=lambda k=key: self._sort(k))
            self.tree.column(key, width=width, stretch=key in ("name", "email"))
        vsb = ttk.Scrollbar(right, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(8, 0))
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("fav", foreground=P.fav_fg)
        self.tree.tag_configure("external", foreground=P.ext_fg)
        self.tree.tag_configure("dir", foreground=P.brand_darker)
        self.tree.bind("<Double-1>", lambda e: self._on_double())
        self.tree.bind("<Control-a>", lambda e: (self.tree.selection_set(self.tree.get_children()), "break")[1])
        paned.add(right, minsize=500)

        bottom = tk.Frame(self, bg=P.nav)
        bottom.pack(fill="x", side="bottom", before=paned)     # alt çubuk her boyutta görünür kalsın
        tk.Frame(bottom, bg=P.border, height=1).pack(fill="x")
        inner = tk.Frame(bottom, bg=P.nav)
        inner.pack(fill="x", padx=14, pady=8)
        self.count_label = tk.Label(inner, text="", bg=P.nav, fg=P.muted, font=(F.ui, 9))
        self.count_label.pack(side="left")
        if self.picker:
            self._build_pick_fields(bottom)
            IconButton(inner, "İptal", None, self.cancel, bg=P.nav).pack(side="right")
            IconButton(inner, "Tamam", None, self.accept, variant="primary").pack(side="right", padx=(0, 8))
        else:
            IconButton(inner, "Kapat", None, self.destroy, bg=P.nav).pack(side="right")
        self._sort_key, self._sort_desc = "name", False
        self._dir_rows: list[dict] = []
        self._dir_job = None
        self._dir_term = ""

    # ---------------------------------------------------------------- veri
    def _directory_available(self) -> bool:
        b = self.app.backend
        return bool(b and b.supports_directory and (self.app.online or self.db.directory_updated()))

    def _start_directory_load(self, force=False):
        if not (self.app.backend and self.app.backend.supports_directory and self.app.online):
            messagebox.showinfo("Adres Defteri", "Şirket dizini için sunucuya bağlı olmalısınız.", parent=self)
            return
        self.app.refresh_directory(force=force, listener=self._on_directory_event)
        if self.app.dir_loading:
            self.count_label.configure(text="Şirket dizini sunucudan indiriliyor...")

    def _on_directory_event(self, state, value):
        if not self.winfo_exists():
            raise RuntimeError("kapandı")
        if state == "progress":
            if self._current_scope() == "DIRECTORY":
                self.count_label.configure(text=f"Şirket dizini indiriliyor... {value} kişi bulundu")
        elif state == "done":
            self.reload_groups()
            if self._current_scope() == "DIRECTORY":
                self.reload()
        else:
            self.count_label.configure(text=f"Şirket dizini indirilemedi: {value}")

    def reload_groups(self):
        sel = self.group_tree.selection()
        self.group_tree.delete(*self.group_tree.get_children())
        if self._directory_available():
            n = len(self.db.list_directory())
            self.group_tree.insert("", "end", iid="DIRECTORY",
                                   text=f"  Şirket Dizini ({n})" if n else "  Şirket Dizini (GAL)")
        for iid, text in [("ALL", "  Tüm Kişilerim"), ("RECENT", "  Son Yazışılanlar"), ("FAV", "  Favoriler"),
                          ("INTERNAL", "  Şirket İçi"), ("EXTERNAL", "  Dış Kişiler")]:
            self.group_tree.insert("", "end", iid=iid, text=text)
        groups = self.db.list_groups()
        if groups:
            self.group_tree.insert("", "end", iid="GROUPS", text="  Gruplarım", open=True)
        for g in groups:
            self.group_tree.insert("GROUPS", "end", iid=f"G{g['id']}", text=f"   {g['name']}  ({g['members']})")
        if sel and self.group_tree.exists(sel[0]):
            target = sel[0]
        elif self.group_tree.exists("DIRECTORY"):   # Outlook gibi: şirket dizini ile aç
            target = "DIRECTORY"
        else:
            target = "ALL" if self.db.list_contacts() else "RECENT"
        self.group_tree.selection_set(target)

    def _current_scope(self):
        sel = self.group_tree.selection()
        return sel[0] if sel else "ALL"

    def _group_id(self):
        scope = self._current_scope()
        return int(scope[1:]) if scope.startswith("G") and scope != "GROUPS" else None

    def _on_search(self):
        if self._current_scope() == "DIRECTORY":
            if self._dir_job:
                self.after_cancel(self._dir_job)
            self._dir_job = self.after(450, self.reload)
        else:
            self.reload()

    def reload(self):
        scope = self._current_scope()
        if scope == "DIRECTORY":
            self._reload_directory()
            return
        if scope == "RECENT":
            self._dir_rows = [{"name": n, "email": e, "department": "", "title": "", "company": "",
                               "phone": "", "mobile": ""}
                              for n, e in self.db.recent_correspondents(self.search.get(), limit=500)]
            self._show_dir_rows(self._dir_rows)
            self.count_label.configure(text=f"Son yazışılanlar: {len(self._dir_rows)} kişi "
                                            "(çift tıklayarak e-posta yazabilirsiniz)")
            return
        gid = self._group_id()
        rows = self.db.list_contacts(self.search.get(), group_id=gid, favorites_only=scope == "FAV")
        domains = self.app.cfg.company.internal_domains
        if scope == "INTERNAL":
            rows = [r for r in rows if is_internal(r["email"], domains)]
        elif scope == "EXTERNAL":
            rows = [r for r in rows if not is_internal(r["email"], domains)]
        rows = sorted(rows, key=lambda r: (r[self._sort_key] or "").casefold(), reverse=self._sort_desc)
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            tags = []
            if r["favorite"]:
                tags.append("fav")
            if not is_internal(r["email"], domains):
                tags.append("external")
            name = ("★ " if r["favorite"] else "") + (r["name"] or "")
            self.tree.insert("", "end", iid=str(r["id"]), tags=tags,
                             values=[name] + [r[c] or "" for c, _, _ in COLUMNS[1:]])
        self.count_label.configure(text=f"{len(rows)} kişi")

    def _show_dir_rows(self, rows):
        self._dir_rows = [dict(r) for r in rows]
        self.tree.delete(*self.tree.get_children())
        rows_sorted = sorted(range(len(self._dir_rows)),
                             key=lambda i: (self._dir_rows[i].get(self._sort_key) or "").casefold(),
                             reverse=self._sort_desc)
        for i in rows_sorted:
            r = self._dir_rows[i]
            self.tree.insert("", "end", iid=f"D{i}", tags=("dir",), values=[r.get(c, "") or "" for c, _, _ in COLUMNS])

    def _reload_directory(self):
        term = self.search.get()
        self._dir_term = term
        rows = self.db.list_directory(term)
        self._show_dir_rows(rows)
        cached = bool(self.db.directory_updated())
        if not cached or self.app.dir_loading:
            self._start_directory_load()
            if not rows:
                return
        if rows:
            self.count_label.configure(text=f"Şirket dizini: {len(rows)} kişi"
                                            + (" (güncelleniyor...)" if self.app.dir_loading else ""))
            return
        if len(term) < 2 or not self.app.online:
            self.count_label.configure(text="Sonuç bulunamadı.")
            return
        # önbellekte yok: sunucuda canlı ara
        self.count_label.configure(text=f"'{term}' sunucudaki şirket dizininde aranıyor...")

        def done(found):
            if not self.winfo_exists() or self._current_scope() != "DIRECTORY" or self._dir_term != term:
                return
            self._show_dir_rows(found)
            self.count_label.configure(text=f"Şirket dizini: {len(found)} sonuç")

        def err(e):
            if self.winfo_exists():
                self.count_label.configure(text=f"Dizin araması başarısız: {e}")
        self.app.run_bg(lambda: self.app.backend.search_directory(term), done, err)

    def _sort(self, key):
        if self._sort_key == key:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_key, self._sort_desc = key, False
        self.reload()

    def selected_ids(self):
        return [int(i) for i in self.tree.selection() if not i.startswith("D")]

    def _selected_directory(self):
        return [self._dir_rows[int(i[1:])] for i in self.tree.selection() if i.startswith("D")]

    def _selected_addresses(self):
        out = [format_address(r["name"], r["email"]) for r in self._selected_directory()]
        for cid in self.selected_ids():
            c = self.db.get_contact(cid)
            if c:
                out.append(format_address(c["name"], c["email"]))
        if not out and self._group_id() is not None:
            out = self.db.group_member_addresses(self._group_id())
        return out

    # ---------------------------------------------------------------- eylemler
    def _on_double(self):
        if self.picker:
            self._pick("to")
        else:
            self.mail_selected()

    # ---------------------------------------------------------------- alıcı seçici (Outlook 'Ad Seç')
    PICK_FIELDS = [("to", "Kime"), ("cc", "Bilgi"), ("bcc", "Gizli")]

    def _build_pick_fields(self, bottom):
        """Seçilen alıcılar bu pencerede birikir; Tamam'a basınca iletiye eklenir."""
        box = tk.Frame(bottom, bg=P.nav)
        box.pack(fill="x", padx=14, pady=(10, 0), before=bottom.pack_slaves()[-1])
        box.columnconfigure(1, weight=1)
        tk.Label(box, text="Çift tıklayın ya da Enter'a basın: seçili kişi Kime alanına eklenir. "
                           "Bilgi / Gizli için düğmeleri kullanın.", bg=P.nav, fg=P.muted,
                 font=(F.ui, 8)).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        self.pick_vars = {}
        for i, (field, label) in enumerate(self.PICK_FIELDS, start=1):
            IconButton(box, f"{label}  →", None, lambda f=field: self._pick(f), bg=P.nav, padx=8, pady=3).grid(
                row=i, column=0, sticky="ew", padx=(0, 8), pady=2)
            var = tk.StringVar()
            ttk.Entry(box, textvariable=var, font=(F.ui, 10)).grid(row=i, column=1, sticky="ew", pady=2)
            self.pick_vars[field] = var

    def _pick(self, field):
        addrs = self._selected_addresses()
        if not addrs:
            messagebox.showinfo("Adres Defteri", "Önce kişi veya grup seçin.", parent=self)
            return
        var = self.pick_vars[field]
        current = var.get().strip().rstrip(",;").strip()
        have = {a.lower() for _, a in parse_recipients(current)}
        new = [v for v in addrs if (parse_recipients(v) or [("", v)])[0][1].lower() not in have]
        label = dict(self.PICK_FIELDS)[field]
        if new:
            var.set((current + "; " if current else "") + "; ".join(new))
            self.count_label.configure(text=f"{len(new)} kişi {label} alanına eklendi. Bitirince Tamam'a basın.")
        else:
            self.count_label.configure(text=f"Seçilenler zaten {label} alanında.")

    def picked(self) -> dict:
        """{alan: ['Ad <adres>', ...]} — kullanıcının elle düzelttikleri dahil."""
        return {f: [format_address(n, a) for n, a in parse_recipients(v.get())] for f, v in self.pick_vars.items()}

    def accept(self):
        picked = self.picked()
        try:
            for field, addrs in picked.items():
                if addrs:
                    self.picker(field, addrs)
        except tk.TclError:
            messagebox.showwarning("Adres Defteri", "İleti penceresi kapatılmış.", parent=self)
        self.destroy()

    def cancel(self):
        if any(self.picked().values()) and not messagebox.askyesno(
                "Adres Defteri", "Seçtiğiniz alıcılar iletiye eklenmeden kapatılsın mı?", parent=self):
            return
        self.destroy()

    def mail_selected(self):
        addrs = self._selected_addresses()
        if addrs:
            self.app.new_mail(to=", ".join(addrs))

    # ---- CSV
    def export_csv(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="adres_defteri.csv",
                                            filetypes=[("CSV dosyası", "*.csv")])
        if not path:
            return
        rows = self.db.list_contacts()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(EXPORT_HEADERS)
            for r in rows:
                w.writerow([r[k] or "" for k in EXPORT_FIELDS])
        self.db.log("CONTACT_EXPORT", f"{len(rows)} kişi -> {path}")
        messagebox.showinfo("Dışa Aktar", f"{len(rows)} kişi dışa aktarıldı.", parent=self)
