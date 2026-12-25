"""Kişi kartı: gönderen / alıcı adına tıklayınca açılan açılır kart.

Şirket dizini (GAL) önbelleğinden unvan, departman, şirket ve telefonları; adres defterindeki kaydı ve
kişiyle son yazışmaları gösterir. Dizinde yoksa ve kişi şirket içiyse sunucuya anlık sorgu yapılır.
"""
from __future__ import annotations

import time
import tkinter as tk

from ..utils import format_date_short, is_internal
from .theme import F, P, Avatar, IconButton, icon

FIELD_ROWS = [("mail", "email", "E-posta"), ("phone", "phone", "İş telefonu"), ("cellphone", "mobile", "Cep"),
              ("people", "department", "Departman"), ("contact", "company", "Şirket")]


class ContactCard(tk.Toplevel):
    WIDTH = 440
    _open: "ContactCard | None" = None

    @classmethod
    def show(cls, app, name: str, email: str, widget=None):
        if cls._open is not None:
            try:
                cls._open.destroy()
            except tk.TclError:
                pass
        cls._open = cls(app, name, email, widget)
        return cls._open

    def __init__(self, app, name: str, email: str, widget=None):
        super().__init__(app)
        self.app, self.email = app, (email or "").strip()
        self.name = name or self.email
        self.overrideredirect(True)
        self.transient(app)
        self.configure(bg=P.border_strong)
        self.card = tk.Frame(self, bg=P.surface)
        self.card.pack(fill="both", expand=True, padx=1, pady=1)
        self._build()
        self._place(widget)
        self.bind("<Escape>", lambda e: self.destroy())
        # Odak kaybıyla değil, ana pencerede kartın dışına tıklanınca kapanır (Windows'ta odak güvenilmez)
        self._opened = time.monotonic()
        self._click_id = app.bind("<Button-1>", self._outside_click, add="+")
        self._esc_id = app.bind("<Escape>", lambda e: self.destroy(), add="+")
        self.after(50, self.focus_force)
        self._lookup_server()

    # ---------------------------------------------------------------- veri
    def _info(self) -> dict:
        info = {"name": self.name, "email": self.email}
        d = self.app.db.get_directory_entry(self.email)
        c = self.app.db.get_contact_by_email(self.email) if self.email else None
        for src in (c, d):                      # dizin, adres defteri kaydının üstüne yazar (daha güncel)
            if src is not None:
                for k in ("name", "title", "department", "company", "phone", "mobile"):
                    if src[k]:
                        info[k] = src[k]
        info["in_directory"] = d is not None
        info["contact_id"] = c["id"] if c is not None else None
        return info

    # ---------------------------------------------------------------- arayüz
    def _build(self):
        for w in self.card.winfo_children():
            w.destroy()
        info = self._info()
        internal = is_internal(self.email, self.app.cfg.company.internal_domains)

        band = tk.Frame(self.card, bg=P.brand)
        band.pack(fill="x")
        close = tk.Label(band, text=icon("close"), bg=P.brand, fg="white", cursor="hand2",
                         font=(F.icon or F.ui, 9))
        close.pack(side="right", anchor="n", padx=10, pady=8)
        close.bind("<Button-1>", lambda e: self.destroy())
        inner = tk.Frame(band, bg=P.brand)
        inner.pack(fill="x", padx=18, pady=(16, 16))
        Avatar(inner, size=64, text=info["name"], key=self.email or info["name"], bg=P.brand).pack(side="left")
        txt = tk.Frame(inner, bg=P.brand)
        txt.pack(side="left", fill="x", expand=True, padx=(14, 0))
        tk.Label(txt, text=info["name"], bg=P.brand, fg="white", font=(F.semibold, 14), anchor="w",
                 justify="left", wraplength=self.WIDTH - 150).pack(fill="x")
        sub = " • ".join(x for x in (info.get("title"), info.get("department")) if x)
        if sub:
            tk.Label(txt, text=sub, bg=P.brand, fg=P.header_sub, font=(F.ui, 9), anchor="w", justify="left",
                     wraplength=self.WIDTH - 150).pack(fill="x", pady=(2, 0))
        badges = tk.Frame(txt, bg=P.brand)
        badges.pack(fill="x", pady=(8, 0))
        for text, show in (("Şirket içi" if internal else "Şirket dışı", bool(self.email)),
                           ("Şirket dizininde", info["in_directory"]),
                           ("Kişilerimde", info["contact_id"] is not None)):
            if show:
                tk.Label(badges, text=text, bg=P.brand_dark, fg="white", font=(F.semibold, 8), padx=7,
                         pady=1).pack(side="left", padx=(0, 6))

        body = tk.Frame(self.card, bg=P.surface)
        body.pack(fill="x", padx=18, pady=(12, 4))
        for ic, key, label in FIELD_ROWS:
            val = info.get(key)
            if not val or (key == "department" and val in sub):
                continue
            self._field(body, ic, label, val, copy=key in ("email", "phone", "mobile"))
        self.status = tk.Label(body, text="", bg=P.surface, fg=P.subtle, font=(F.ui, 8), anchor="w")
        self.status.pack(fill="x")

        acts = tk.Frame(self.card, bg=P.surface)
        acts.pack(fill="x", padx=12, pady=(2, 8))
        IconButton(acts, "E-posta", "mail", self._mail, variant="primary", padx=8).pack(side="left", padx=(6, 6))
        IconButton(acts, "İletiler", "search", self._find, padx=6, tooltip="Bu kişiyle tüm yazışmaları bul").pack(
            side="left")
        IconButton(acts, icon_name="rules", command=self._rule, padx=6,
                   tooltip="Bu göndericiden kural oluştur").pack(side="left")

        tk.Frame(self.card, bg=P.border, height=1).pack(fill="x")
        hist = tk.Frame(self.card, bg=P.surface)
        hist.pack(fill="both", expand=True, padx=18, pady=(10, 12))
        st = self.app.db.correspondence_stats(self.email)
        head = tk.Frame(hist, bg=P.surface)
        head.pack(fill="x")
        tk.Label(head, text="Son yazışmalar", bg=P.surface, fg=P.text, font=(F.semibold, 10)).pack(side="left")
        parts = []
        if st["received"]:
            parts.append(f"{st['received']} gelen")
        if st["sent"]:
            parts.append(f"{st['sent']} giden")
        tk.Label(head, text=" • ".join(parts), bg=P.surface, fg=P.muted, font=(F.ui, 8)).pack(side="right")
        rows = self.app.db.messages_with(self.email, limit=7)
        if not rows:
            tk.Label(hist, text="Bu kişiyle yerel önbellekte yazışma yok.", bg=P.surface, fg=P.subtle,
                     font=(F.ui, 9), anchor="w").pack(fill="x", pady=(6, 0))
        for r in rows:
            self._history_row(hist, r)

    def _field(self, master, ic, label, value, copy=False):
        row = tk.Frame(master, bg=P.surface)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=icon(ic), bg=P.surface, fg=P.brand_text, font=(F.icon or F.ui, 10), width=2).pack(
            side="left")
        tk.Label(row, text=label, bg=P.surface, fg=P.muted, font=(F.ui, 8), width=11, anchor="w").pack(
            side="left", padx=(4, 0))
        v = tk.Label(row, text=value, bg=P.surface, fg=P.text, font=(F.ui, 9), anchor="w",
                     cursor="hand2" if copy else "")
        v.pack(side="left", fill="x", expand=True)
        if copy:
            v.bind("<Button-1>", lambda e: self._copy(value, label))
            v.bind("<Enter>", lambda e: v.configure(fg=P.brand_text))
            v.bind("<Leave>", lambda e: v.configure(fg=P.text))

    def _history_row(self, master, r):
        out = r["folder"] == "SENT"
        row = tk.Frame(master, bg=P.surface, cursor="hand2")
        row.pack(fill="x", pady=1)
        arrow = tk.Label(row, text="↗" if out else "↙", bg=P.surface, fg=P.success if out else P.brand_text,
                         font=(F.semibold, 10), width=2)
        arrow.pack(side="left")
        subj = tk.Label(row, text=(r["subject"] or "(Konu yok)")[:48], bg=P.surface, anchor="w",
                        fg=P.text, font=(F.semibold if (not r["is_read"] and not out) else F.ui, 9))
        subj.pack(side="left", fill="x", expand=True)
        date = tk.Label(row, text=format_date_short(r["date"]), bg=P.surface, fg=P.muted, font=(F.ui, 8))
        date.pack(side="right")
        parts = (row, arrow, subj, date)
        for w in parts:
            w.bind("<Button-1>", lambda e, m=r["id"]: self._open_msg(m))
            w.bind("<Enter>", lambda e: [p.configure(bg=P.hover) for p in parts])
            w.bind("<Leave>", lambda e: [p.configure(bg=P.surface) for p in parts])

    def _place(self, widget):
        self.update_idletasks()
        h = self.winfo_reqheight()
        if widget is not None:
            x, y = widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 4
        else:
            x, y = self.app.winfo_pointerx() - 40, self.app.winfo_pointery() + 12
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        x = max(8, min(x, sw - self.WIDTH - 8))
        if y + h > sh - 48:
            y = max(8, y - h - 30)
        self.geometry(f"{self.WIDTH}x{h}+{x}+{y}")

    def _outside_click(self, _event):
        if time.monotonic() - self._opened > 0.3:      # kartı açan tıklamanın kendisi sayılmaz
            self.destroy()

    def destroy(self):
        for seq, fid in (("<Button-1>", getattr(self, "_click_id", None)),
                         ("<Escape>", getattr(self, "_esc_id", None))):
            if fid:
                try:
                    self.app.unbind(seq, fid)
                except tk.TclError:
                    pass
        self._click_id = self._esc_id = None
        if ContactCard._open is self:
            ContactCard._open = None
        try:
            super().destroy()
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- sunucu sorgusu
    def _lookup_server(self):
        app = self.app
        if (not self.email or app.demo or app.backend is None or not app.online
                or not app.backend.supports_directory
                or not is_internal(self.email, app.cfg.company.internal_domains)):
            return
        d = app.db.get_directory_entry(self.email)
        if d is not None and (d["title"] or d["department"] or d["phone"]):
            return
        self.status.configure(text="Şirket dizininden bilgiler alınıyor...")
        email = self.email

        def task():
            rows = app.backend.search_directory(email)
            return next((r for r in rows if r["email"].lower() == email.lower()), None)

        def done(row):
            if row:
                app.db.upsert_directory(row)
            if self.winfo_exists():
                h = self.winfo_height()
                self._build()
                self.update_idletasks()
                if self.winfo_reqheight() != h:
                    self.geometry(f"{self.WIDTH}x{self.winfo_reqheight()}")

        def error(_e):
            if self.winfo_exists():
                self.status.configure(text="")
        app.run_bg(task, done, error, executor=app.dir_executor)

    # ---------------------------------------------------------------- eylemler
    def _copy(self, value, label):
        self.clipboard_clear()
        self.clipboard_append(value)
        self.status.configure(text=f"{label} panoya kopyalandı.")

    def _mail(self):
        self.destroy()
        addr = f"{self.name} <{self.email}>" if self.name and self.name != self.email else self.email
        self.app.new_mail(to=addr)

    def _find(self):
        self.destroy()
        self.app.search_all_var.set(True)
        self.app.search.set(self.email)

    def _rule(self):
        from .features import RuleEditor
        self.destroy()
        RuleEditor(self.app, {"name": f"{self.name} iletileri", "field": "from_addr",
                              "value": f"{self.name} <{self.email}>" if self.name != self.email else self.email,
                              "action": "move", "enabled": 1, "stop": 1})

    def _open_msg(self, mid):
        self.destroy()
        self.app._open_message(mid)
