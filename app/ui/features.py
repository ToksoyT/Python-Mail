"""Ek özellik pencereleri: kurallar, şablonlar, otomatik yanıtlar, zamanlama/erteleme, kısayollar."""
from __future__ import annotations

import tkinter as tk
from datetime import datetime, timedelta, timezone
from tkinter import messagebox, ttk

from ..rules import ACTIONS, ADDRESS_FIELDS, FIELDS, describe, describe_lines
from ..utils import DB_DATE_FMT
from .theme import F, P, IconButton, hline, icon
from .widgets import ScrolledText, center_window

TR_DAYS_LONG = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]


# ================================================================== zaman yardımcıları
def to_db_utc(local_dt: datetime) -> str:
    return local_dt.astimezone().astimezone(timezone.utc).strftime(DB_DATE_FMT)


def human_time(local_dt: datetime) -> str:
    now = datetime.now()
    if local_dt.date() == now.date():
        return f"bugün {local_dt:%H:%M}"
    if local_dt.date() == (now + timedelta(days=1)).date():
        return f"yarın {local_dt:%H:%M}"
    return f"{local_dt:%d.%m.%Y} {TR_DAYS_LONG[local_dt.weekday()]} {local_dt:%H:%M}"


def quick_times(kind: str = "snooze") -> list[tuple[str, datetime]]:
    """Erteleme / zamanlama için hazır seçenekler (yerel saat)."""
    now = datetime.now().replace(second=0, microsecond=0)
    out = []
    if kind == "snooze":
        out.append(("1 saat sonra", now + timedelta(hours=1)))
        out.append(("3 saat sonra", now + timedelta(hours=3)))
    evening = now.replace(hour=18, minute=0)
    if evening > now + timedelta(minutes=30):
        out.append(("Bu akşam 18:00", evening))
    tomorrow = (now + timedelta(days=1)).replace(hour=8, minute=0)
    out.append((f"Yarın sabah 08:00 ({TR_DAYS_LONG[tomorrow.weekday()]})", tomorrow))
    days_to_monday = (7 - now.weekday()) % 7 or 7
    monday = (now + timedelta(days=days_to_monday)).replace(hour=8, minute=0)
    out.append((f"Gelecek hafta Pazartesi 08:00 ({monday:%d.%m})", monday))
    return out


def parse_local(text: str) -> datetime | None:
    for fmt in ("%d.%m.%Y %H:%M", "%d.%m.%Y", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(text.strip(), fmt)
        except ValueError:
            continue
    return None


class _Dialog(tk.Toplevel):
    def __init__(self, parent, title, icon_name, w, h, subtitle=""):
        super().__init__(parent)
        self.configure(bg=P.surface)
        self.title(title)
        self.transient(parent)
        center_window(self, parent, w, h)
        head = tk.Frame(self, bg=P.surface)
        head.pack(fill="x", padx=22, pady=(18, 6))
        tk.Label(head, text=icon(icon_name), bg=P.surface, fg=P.brand_text, font=(F.icon or F.ui, 18)).pack(
            side="left", padx=(0, 10))
        tk.Label(head, text=title, bg=P.surface, fg=P.text, font=(F.semibold, 15)).pack(side="left")
        if subtitle:
            tk.Label(self, text=subtitle, bg=P.surface, fg=P.muted, font=(F.ui, 9), justify="left",
                     wraplength=w - 50).pack(anchor="w", padx=22, pady=(0, 10))
        self.bind("<Escape>", lambda e: self.destroy())

    def footer(self, buttons):
        # İlk yerleştirilen öğe olur: pencere küçük kalsa da düğmeler her zaman görünür
        first = self.pack_slaves()[0]
        bar = tk.Frame(self, bg=P.nav)
        bar.pack(side="bottom", fill="x", before=first)
        tk.Frame(self, bg=P.border, height=1).pack(side="bottom", fill="x", before=first)
        for text, cmd, variant in buttons:
            IconButton(bar, text, None, cmd, variant=variant, bg=P.nav).pack(side="right", padx=(0, 10), pady=10)
        return bar


def _label(master, text):
    return tk.Label(master, text=text, bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w")


# ================================================================== zaman seçici
class DateTimeDialog(_Dialog):
    """Hazır seçenekler + özel tarih/saat. self.result: yerel datetime veya None."""

    def __init__(self, parent, title, kind="schedule", subtitle=""):
        super().__init__(parent, title, "clock", 440, 430, subtitle)
        self.result = None
        body = tk.Frame(self, bg=P.surface)
        body.pack(fill="both", expand=True, padx=22)
        for label, dt in quick_times(kind):
            b = IconButton(body, f"{label}", "clock", lambda d=dt: self._done(d), padx=8)
            b.pack(fill="x", pady=1)
        tk.Frame(body, bg=P.border, height=1).pack(fill="x", pady=12)
        _label(body, "Özel tarih ve saat (GG.AA.YYYY SS:DD)").pack(fill="x")
        row = tk.Frame(body, bg=P.surface)
        row.pack(fill="x", pady=(4, 0))
        default = (datetime.now() + timedelta(days=1)).replace(hour=9, minute=0)
        self.var = tk.StringVar(value=default.strftime("%d.%m.%Y %H:%M"))
        e = ttk.Entry(row, textvariable=self.var, font=(F.ui, 11))
        e.pack(side="left", fill="x", expand=True)
        IconButton(row, "Seç", None, self._custom, variant="primary").pack(side="left", padx=(8, 0))
        e.bind("<Return>", lambda ev: self._custom())
        self.grab_set()
        parent.wait_window(self)

    def _custom(self):
        dt = parse_local(self.var.get())
        if not dt:
            messagebox.showerror(self.title(), "Tarihi GG.AA.YYYY SS:DD biçiminde girin.", parent=self)
            return
        if dt <= datetime.now():
            messagebox.showerror(self.title(), "Geçmiş bir zaman seçilemez.", parent=self)
            return
        self._done(dt)

    def _done(self, dt):
        self.result = dt
        self.destroy()


# ================================================================== kurallar
FIELD_HINTS = {
    "from_addr": "E-posta adresleri — birden fazla kişi için ; ile ayırın veya 'Kişi seç' ile ekleyin",
    "to_addr": "E-posta adresleri — birden fazla kişi için ; ile ayırın veya 'Kişi seç' ile ekleyin",
}
DEFAULT_HINT = "Aranacak metin — birden fazla değer için ; kullanın (herhangi biri eşleşirse kural çalışır)"


class RuleEditor(_Dialog):
    """Kural oluşturma / düzenleme. on_server_done: sunucu işlemi bitince çağrılır (liste tazelemek için)."""

    def __init__(self, app, rule: dict | None = None, on_server_done=None):
        is_new = not (rule and rule.get("id"))
        super().__init__(app, "Yeni kural" if is_new else "Kuralı düzenle", "rules", 600, 710,
                         "Koşul sağlandığında yeni gelen iletilere eylem uygulanır.")
        self.app, self.rule, self.result = app, dict(rule or {}), None
        self.on_server_done = on_server_done
        r = self.rule
        f = tk.Frame(self, bg=P.surface)
        f.pack(fill="both", expand=True, padx=22)
        f.columnconfigure(0, weight=1)
        _label(f, "Kural adı").grid(row=0, column=0, sticky="w")
        self.name = tk.StringVar(value=r.get("name", ""))
        ttk.Entry(f, textvariable=self.name).grid(row=1, column=0, sticky="ew", pady=(2, 12))
        _label(f, "Koşul").grid(row=2, column=0, sticky="w")
        self.field = tk.StringVar(value=FIELDS.get(r.get("field", "from_addr"), FIELDS["from_addr"]))
        fcb = ttk.Combobox(f, textvariable=self.field, values=list(FIELDS.values()), state="readonly")
        fcb.grid(row=3, column=0, sticky="ew", pady=(2, 8))
        fcb.bind("<<ComboboxSelected>>", lambda e: self._toggle_field())
        self.hint = _label(f, DEFAULT_HINT)
        self.hint.grid(row=4, column=0, sticky="w")
        vrow = tk.Frame(f, bg=P.surface)
        vrow.grid(row=5, column=0, sticky="ew", pady=(2, 12))
        self.value = tk.StringVar(value=r.get("value", ""))
        ttk.Entry(vrow, textvariable=self.value).pack(side="left", fill="x", expand=True)
        self.pick_btn = IconButton(vrow, "Kişi seç", "people", self._pick, padx=8)
        _label(f, "Eylem").grid(row=6, column=0, sticky="w")
        self.action = tk.StringVar(value=ACTIONS.get(r.get("action", "move")))
        cb = ttk.Combobox(f, textvariable=self.action, values=list(ACTIONS.values()), state="readonly")
        cb.grid(row=7, column=0, sticky="ew", pady=(2, 8))
        cb.bind("<<ComboboxSelected>>", lambda e: self._toggle_target())
        self.target_lbl = _label(f, "Hedef klasör")
        self.folders = [(k, ("    " * d) + n) for k, n, d in app._folder_tree() if k != "INBOX"]
        cur = next((lbl for k, lbl in self.folders if k == r.get("target")), self.folders[0][1] if self.folders else "")
        self.target = tk.StringVar(value=cur)
        self.target_cb = ttk.Combobox(f, textvariable=self.target, values=[lbl for _, lbl in self.folders],
                                      state="readonly")
        self.enabled = tk.BooleanVar(value=bool(r.get("enabled", 1)))
        self.stop = tk.BooleanVar(value=bool(r.get("stop", 1)))
        self.opts = tk.Frame(f, bg=P.surface)
        ttk.Checkbutton(self.opts, text="Kural etkin", variable=self.enabled).pack(anchor="w")
        ttk.Checkbutton(self.opts, text="Bu kural uygulanınca diğer kuralları işleme", variable=self.stop).pack(
            anchor="w", pady=(4, 0))
        self.server_ok = bool(getattr(app, "server_rules_ok", False))
        self.server = tk.BooleanVar(value=bool(r.get("server", 1 if is_new else 0)) and self.server_ok)
        self.server_cb = ttk.Checkbutton(self.opts, text="Sunucuda çalıştır (uygulama kapalıyken, Outlook'ta ve "
                                                         "telefonda da)", variable=self.server)
        self.server_note = tk.Label(self.opts, bg=P.surface, fg=P.muted, font=(F.ui, 8), justify="left",
                                    anchor="w", wraplength=520)
        if self.server_ok:
            self.server_cb.pack(anchor="w", pady=(10, 0))
            self.server_note.pack(anchor="w", padx=(22, 0))
        self._toggle_field()
        self._toggle_target()
        self.footer([("Kaydet", self.save, "primary"), ("İptal", self.destroy, "ghost")])
        self.grab_set()
        app.wait_window(self)

    def _field_key(self):
        return next((k for k, v in FIELDS.items() if v == self.field.get()), "from")

    def _action_key(self):
        return next((k for k, v in ACTIONS.items() if v == self.action.get()), "move")

    def _toggle_field(self):
        key = self._field_key()
        self.hint.configure(text=FIELD_HINTS.get(key, DEFAULT_HINT))
        if key in ADDRESS_FIELDS:
            self.pick_btn.pack(side="left", padx=(8, 0))
        else:
            self.pick_btn.pack_forget()

    def _pick(self):
        def add(_field, addrs):
            cur = [v.strip() for v in self.value.get().split(";") if v.strip()]
            for a in addrs:
                if a not in cur:
                    cur.append(a)
            self.value.set("; ".join(cur))
        self.app.open_address_book(picker=add)

    def _toggle_target(self):
        if self.server_ok:
            supported = self._action_key() in self.app.backend.SERVER_RULE_ACTIONS
            self.server_cb.configure(state="normal" if supported else "disabled")
            if not supported:
                self.server.set(False)
            self.server_note.configure(text="Exchange sunucusunda saklanır; Outlook ve telefondaki posta "
                                            "uygulaması da aynı kuralı kullanır." if supported else
                                            "Bayrak ekleme ve sabitleme sunucu kuralı olarak desteklenmez; bu "
                                            "kural yalnızca bu uygulama açıkken çalışır.")
        if self._action_key() == "move":
            self.target_lbl.grid(row=8, column=0, sticky="w")
            self.target_cb.grid(row=9, column=0, sticky="ew", pady=(2, 12))
        else:
            self.target_lbl.grid_forget()
            self.target_cb.grid_forget()
        self.opts.grid(row=10, column=0, sticky="w", pady=(8, 0))

    def save(self):
        from ..rules import address_entries
        field, action = self._field_key(), self._action_key()
        target = next((k for k, lbl in self.folders if lbl == self.target.get()), "") if action == "move" else ""
        value = self.value.get().strip().strip(";").strip()
        if not value:
            messagebox.showerror("Kural", "Koşul değeri boş olamaz.", parent=self)
            return
        if field in ADDRESS_FIELDS:
            bad = [a for _, a in address_entries(value) if "@" not in a and not a.startswith("/")]
            if bad:
                messagebox.showerror("Kural", "Geçerli e-posta adresi girin: " + ", ".join(bad), parent=self)
                return
        if action == "move" and not target:
            messagebox.showerror("Kural", "Hedef klasör seçin.", parent=self)
            return
        name = self.name.get().strip() or f"{FIELDS[field]}: {value[:40]}"
        server = bool(self.server.get()) if self.server_ok else False
        old_sid = self.rule.get("server_id") or None
        self.result = {"id": self.rule.get("id"), "name": name, "field": field, "value": value,
                       "action": action, "target": target, "enabled": int(self.enabled.get()),
                       "stop": int(self.stop.get()), "server": int(server),
                       "server_id": old_sid if server else None}
        rid = self.app.db.save_rule(self.result)
        self.result["id"] = rid
        self.app.db.log("RULE_SAVE", f"{name}: {describe(self.result, self.app.folder_label)}"
                                     + (" | sunucu" if server else ""))
        self.destroy()
        if server:
            self.app.push_rule(rid, on_done=self.on_server_done)
        elif old_sid:
            self.app.remove_server_rule(old_sid, on_done=self.on_server_done)


class _Chip(tk.Label):
    def __init__(self, master, text, bg, fg):
        super().__init__(master, text=text, bg=bg, fg=fg, font=(F.semibold, 8), padx=8, pady=2)


class RulesDialog(_Dialog):
    """Kural yönetimi: sunucudaki (Outlook'ta oluşturulanlar dahil) ve yalnızca bu bilgisayardaki kurallar tek
    listede; sağda seçilen kuralın koşulları, eylemleri ve durumu."""

    def __init__(self, app):
        self.server_ok = bool(getattr(app, "server_rules_ok", False))
        super().__init__(app, "Kurallar", "rules", 1180, 740,
                         "Yeni gelen iletileri otomatik düzenleyin. Sunucu kuralları Exchange'de çalışır (uygulama "
                         "kapalıyken, Outlook'ta ve telefonda da); 'Bu bilgisayar' kuralları uygulama açıkken çalışır."
                         if self.server_ok else "Kurallar uygulama açıkken eşitleme sırasında çalışır.")
        self.app = app
        self.resizable(True, True)
        self.minsize(940, 560)
        self.server_rules: list[dict] | None = None
        self.server_error = ""
        self.items: list[dict] = []
        self.filter = "all"
        self.footer([("Kapat", self.destroy, "ghost")])
        self._build_toolbar()
        row = tk.Frame(self, bg=P.surface)
        row.pack(fill="x", padx=22, pady=(2, 8))
        self.info = tk.Label(row, text="", bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w")
        self.info.pack(side="left", fill="x", expand=True)
        self._build_filter(row)
        body = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0, opaqueresize=True)
        body.pack(fill="both", expand=True, padx=22, pady=(0, 12))
        self._build_list(body)
        self._build_detail(body)
        self.reload()
        self.load_server()

    # ---------------------------------------------------------------- arayüz
    def _build_toolbar(self):
        bar = tk.Frame(self, bg=P.surface)
        bar.pack(fill="x", padx=16, pady=(0, 8))
        IconButton(bar, "Yeni kural", "add", self.new, variant="primary").pack(side="left", padx=(6, 8))
        self.btn_edit = IconButton(bar, "Düzenle", "edit", self.edit)
        self.btn_edit.pack(side="left")
        self.btn_toggle = IconButton(bar, "Devre dışı bırak", "check", self.toggle)
        self.btn_toggle.pack(side="left")
        self.btn_delete = IconButton(bar, "Sil", "delete", self.delete)
        self.btn_delete.pack(side="left")
        tk.Frame(bar, bg=P.border, width=1, height=24).pack(side="left", padx=8)
        IconButton(bar, "Yenile", "sync", self.load_server, tooltip="Sunucudaki kuralları yeniden oku").pack(
            side="left")
        IconButton(bar, "Gelen Kutusu'na şimdi uygula", "flash", self.run_now,
                   tooltip="Kuralları Gelen Kutusu'ndaki mevcut iletilere uygular").pack(side="right")

    def _build_filter(self, row):
        seg = tk.Frame(row, bg=P.nav, highlightthickness=1, highlightbackground=P.border)
        seg.pack(side="right")
        self.seg_btns = {}
        opts = [("all", "Tümü")] + ([("server", "Sunucu"), ("local", "Bu bilgisayar")] if self.server_ok else [])
        for key, text in opts:
            lb = tk.Label(seg, text=text, font=(F.ui, 9), padx=12, pady=4, cursor="hand2")
            lb.pack(side="left")
            lb.bind("<Button-1>", lambda e, k=key: self.set_filter(k))
            self.seg_btns[key] = lb
        self._paint_seg()

    def _build_list(self, paned):
        left = tk.Frame(paned, bg=P.surface)
        st = ttk.Style(self)
        st.configure("Rules.Treeview", rowheight=36, font=(F.ui, 10), background=P.surface,
                     fieldbackground=P.surface, foreground=P.text, borderwidth=0)
        st.configure("Rules.Treeview.Heading", font=(F.semibold, 9))
        st.map("Rules.Treeview", background=[("selected", P.select)], foreground=[("selected", P.text)])
        cols = ("order", "state", "name", "where")
        self.tree = ttk.Treeview(left, columns=cols, show="headings", selectmode="browse", style="Rules.Treeview")
        for c, t, w, stretch in (("order", "Sıra", 50, False), ("state", "Durum", 90, False),
                                 ("name", "Kural", 280, True), ("where", "Nerede çalışır", 170, False)):
            self.tree.heading(c, text=t, anchor="w")
            self.tree.column(c, width=w, stretch=stretch, anchor="w")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("off", foreground=P.subtle)
        self.tree.tag_configure("bad", foreground=P.danger)
        self.tree.tag_configure("odd", background=P.zebra)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_detail())
        self.tree.bind("<Double-1>", lambda e: self.edit())
        self.tree.bind("<Delete>", lambda e: self.delete())
        paned.add(left, minsize=480, width=640)

    def _build_detail(self, paned):
        outer = tk.Frame(paned, bg=P.nav)
        self.detail = tk.Frame(outer, bg=P.nav)
        self.detail.pack(fill="both", expand=True, padx=20, pady=16)
        self._wrap = 420
        self._wrap_job = None
        outer.bind("<Configure>", self._on_detail_resize)
        paned.add(outer, minsize=360)

    def _on_detail_resize(self, e):
        wrap = max(240, e.width - 90)
        if abs(wrap - self._wrap) < 12:
            return
        self._wrap = wrap
        if self._wrap_job:
            self.after_cancel(self._wrap_job)
        self._wrap_job = self.after(120, self._show_detail)

    def _paint_seg(self):
        for k, lb in self.seg_btns.items():
            on = k == self.filter
            lb.configure(bg=P.surface if on else P.nav, fg=P.brand_text if on else P.muted,
                         font=(F.semibold if on else F.ui, 9))

    def set_filter(self, key):
        self.filter = key
        self._paint_seg()
        self.reload()

    # ---------------------------------------------------------------- veri
    def load_server(self):
        if not self.server_ok:
            return
        if not self.app.online:
            self.server_error = "Sunucu kurallarını görmek için oturum açın."
            self.reload()
            return
        self.info.configure(text="Sunucudaki kurallar okunuyor...")
        label = self.app.folder_label

        def done(rules):
            self.server_rules, self.server_error = rules, ""
            if self.winfo_exists():
                self.reload()

        def error(e):
            self.server_error = f"Sunucu kuralları okunamadı: {e}"
            if self.winfo_exists():
                self.reload()
        self.app.run_bg(lambda: self.app.backend.list_server_rules(label), done, error)

    def _build_items(self) -> list[dict]:
        locals_ = [dict(r) for r in self.app.db.list_rules()]
        by_sid = {r["server_id"]: r for r in locals_ if r["server_id"]}
        items, used = [], set()
        known = self.server_rules is not None
        for s in self.server_rules or []:
            loc = by_sid.get(s["id"])
            if loc:
                used.add(loc["id"])
            items.append({"key": f"S:{s['id']}", "sid": s["id"], "local": loc, "where": "server",
                          "name": s["name"], "enabled": s["enabled"], "priority": s["priority"],
                          "conditions": s["conditions"], "actions": s["actions"], "exceptions": s["exceptions"],
                          "unsupported": s["unsupported"], "error": s["error"], "simple": s["simple"],
                          "outlook": loc is None})
        for r in locals_:
            if r["id"] in used:
                continue
            conds, acts = describe_lines(r, self.app.folder_label)
            where = "local"
            if r["server"]:
                # sunucu listesi okunduysa ve kural orada yoksa: yazılmayı bekliyor
                where = "pending" if (known or not r["server_id"]) else "server"
            items.append({"key": f"L:{r['id']}", "sid": r["server_id"], "local": r, "where": where,
                          "name": r["name"], "enabled": bool(r["enabled"]), "priority": None,
                          "conditions": conds, "actions": acts, "exceptions": [], "unsupported": False,
                          "error": False, "simple": None, "outlook": False})
        return items

    def reload(self):
        sel = self.tree.selection()
        sel = sel[0] if sel else None
        self.items = self._build_items()
        self.tree.delete(*self.tree.get_children())
        n_server = sum(1 for i in self.items if i["where"] == "server")
        shown = 0
        for it in self.items:
            if self.filter == "server" and it["where"] == "local":
                continue
            if self.filter == "local" and it["where"] != "local":
                continue
            where = {"server": "Exchange sunucusu", "pending": "Sunucu (bekliyor)",
                     "local": "Bu bilgisayar"}[it["where"]]
            if it["unsupported"]:
                where = "Yalnızca Outlook"
            tags = ["odd"] if shown % 2 else []
            if not it["enabled"]:
                tags.append("off")
            if it["error"]:
                tags.append("bad")
            order = f"{it['priority']}" if it["priority"] else "—"
            self.tree.insert("", "end", iid=it["key"], tags=tags,
                             values=(order, "● Etkin" if it["enabled"] else "○ Kapalı", it["name"], where))
            shown += 1
        parts = []
        if self.server_ok:
            if self.server_error:
                parts.append(self.server_error)
            elif self.server_rules is None:
                parts.append("Sunucudaki kurallar okunuyor...")
            else:
                parts.append(f"Sunucuda {n_server} kural")
        n_local = sum(1 for i in self.items if i["where"] != "server")
        parts.append(f"bu bilgisayarda {n_local} kural" if self.server_ok else f"{n_local} kural")
        self.info.configure(text="   •   ".join(parts))
        if sel and self.tree.exists(sel):
            self.tree.selection_set(sel)
            self.tree.see(sel)
        elif self.tree.get_children():
            first = self.tree.get_children()[0]
            self.tree.selection_set(first)
        self._show_detail()

    def _current(self) -> dict | None:
        s = self.tree.selection()
        return next((i for i in self.items if s and i["key"] == s[0]), None)

    # ---------------------------------------------------------------- ayrıntı paneli
    def _section(self, title, lines, bullet="•"):
        tk.Label(self.detail, text=title, bg=P.nav, fg=P.subtle, font=(F.semibold, 8), anchor="w").pack(
            fill="x", pady=(14, 4))
        card = tk.Frame(self.detail, bg=P.surface, highlightthickness=1, highlightbackground=P.border)
        card.pack(fill="x")
        for line in lines:
            head, sep, rest = line.partition(": ")
            row = tk.Frame(card, bg=P.surface)
            row.pack(fill="x", padx=12, pady=(6, 0))
            tk.Label(row, text=bullet, bg=P.surface, fg=P.brand_text, font=(F.semibold, 10)).pack(side="left",
                                                                                                anchor="n")
            txt = tk.Frame(row, bg=P.surface)
            txt.pack(side="left", fill="x", expand=True, padx=(6, 0))
            tk.Label(txt, text=head, bg=P.surface, fg=P.text, font=(F.semibold, 9), anchor="w", justify="left",
                     wraplength=self._wrap).pack(fill="x")
            if sep:
                # kişi listeleri her kişi ayrı satırda
                parts = [p.strip() for p in rest.split(", ")] if "@" in rest else [rest]
                for part in parts:
                    tk.Label(txt, text=part, bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w",
                             justify="left", wraplength=self._wrap - 20).pack(fill="x")
        tk.Frame(card, bg=P.surface, height=8).pack(fill="x")

    def _show_detail(self):
        for w in self.detail.winfo_children():
            w.destroy()
        it = self._current()
        self._update_buttons(it)
        if it is None:
            tk.Label(self.detail, text=icon("rules"), bg=P.nav, fg=P.subtle, font=(F.icon or F.ui, 40)).pack(
                pady=(90, 8))
            tk.Label(self.detail, text="Ayrıntıları görmek için bir kural seçin", bg=P.nav, fg=P.muted,
                     font=(F.ui, 10)).pack()
            return
        tk.Label(self.detail, text=it["name"], bg=P.nav, fg=P.text, font=(F.semibold, 14), anchor="w",
                 justify="left", wraplength=self._wrap).pack(fill="x")
        chips = tk.Frame(self.detail, bg=P.nav)
        chips.pack(fill="x", pady=(8, 0))
        _Chip(chips, "Etkin" if it["enabled"] else "Kapalı",
              P.success_bg if it["enabled"] else P.border, P.success_fg if it["enabled"] else P.muted).pack(
            side="left", padx=(0, 6))
        if it["where"] == "server":
            _Chip(chips, "Exchange sunucusu", P.info_bg, P.brand_text).pack(side="left", padx=(0, 6))
        elif it["where"] == "pending":
            _Chip(chips, "Sunucuya yazılmayı bekliyor", P.warn_bg, P.warn_fg).pack(side="left", padx=(0, 6))
        else:
            _Chip(chips, "Yalnızca bu bilgisayar", P.border, P.text).pack(side="left", padx=(0, 6))
        if it["outlook"] and not it["unsupported"]:
            _Chip(chips, "Outlook'ta oluşturuldu", P.lock_bg, P.lock_fg).pack(side="left", padx=(0, 6))
        if it["unsupported"]:
            _Chip(chips, "Yalnızca Outlook", P.warn_bg, P.warn_fg).pack(side="left", padx=(0, 6))
        if it["error"]:
            _Chip(chips, "Hatalı", P.danger_bg, P.danger_fg).pack(side="left", padx=(0, 6))
        if it["priority"]:
            total = sum(1 for i in self.items if i["priority"])
            tk.Label(self.detail, text=f"Sunucuda çalışma sırası: {it['priority']} / {total}", bg=P.nav, fg=P.muted,
                     font=(F.ui, 9), anchor="w").pack(fill="x", pady=(8, 0))
        if it["unsupported"]:
            self._note("Bu kural Outlook'a özgü ayarlar içeriyor (ör. yalnızca Outlook'un açık olduğu bilgisayarda "
                       "çalışan kural). Ayrıntıları sunucudan okunamıyor; buradan silinebilir, değiştirmek için "
                       "Outlook → Kurallar ve Uyarılar'ı kullanın.", P.warn_bg, P.warn_fg)
        elif it["where"] == "pending":
            self._note("Kural henüz sunucuya yazılamadı; o zamana kadar bu uygulama açıkken çalışır. Uygulama bir "
                       "sonraki açılışta yeniden dener; isterseniz 'Düzenle' → 'Kaydet' ile hemen deneyebilirsiniz.",
                       P.warn_bg, P.warn_fg)
        elif it["where"] == "server" and not it["simple"] and not it["local"]:
            self._note("Bu kural, bu uygulamanın düzenleyicisinin gösteremediği koşullar içeriyor. Etkinleştirilip "
                       "devre dışı bırakılabilir ve silinebilir; ayrıntılı düzenleme için Outlook'u kullanın.",
                       P.info_bg, P.brand_text)
        if it["conditions"]:
            self._section("KOŞUL — şu durumda", it["conditions"])
        if it["exceptions"]:
            self._section("ÖZEL DURUMLAR — şunlar hariç", it["exceptions"])
        if it["actions"]:
            self._section("EYLEMLER — şunu yap", it["actions"], bullet="→")
        acts = tk.Frame(self.detail, bg=P.nav)
        acts.pack(fill="x", side="bottom", pady=(12, 0))
        if self._editable(it):
            IconButton(acts, "Düzenle", "edit", self.edit, variant="primary", bg=P.nav).pack(side="left",
                                                                                           padx=(0, 6))
        if self._toggleable(it):
            IconButton(acts, "Devre dışı bırak" if it["enabled"] else "Etkinleştir", "check", self.toggle,
                       bg=P.nav).pack(side="left", padx=(0, 6))
        IconButton(acts, "Sil", "delete", self.delete, bg=P.nav).pack(side="left")

    def _note(self, text, bg, fg):
        n = tk.Label(self.detail, text=text, bg=bg, fg=fg, font=(F.ui, 9), anchor="w", justify="left",
                     wraplength=self._wrap - 10, padx=12, pady=8)
        n.pack(fill="x", pady=(12, 0))

    @staticmethod
    def _editable(it) -> bool:
        return bool(it and (it["local"] or it["simple"]))

    @staticmethod
    def _toggleable(it) -> bool:
        return bool(it and not it["unsupported"])

    def _update_buttons(self, it):
        self.btn_edit.set_enabled(self._editable(it))
        self.btn_toggle.set_enabled(self._toggleable(it))
        self.btn_delete.set_enabled(it is not None)
        if it is not None:
            self.btn_toggle.set_text("Devre dışı bırak" if it["enabled"] else "Etkinleştir")

    # ---------------------------------------------------------------- eylemler
    def _after_server(self):
        if self.winfo_exists():
            self.load_server()

    def new(self):
        RuleEditor(self.app, on_server_done=self._after_server)
        if self.winfo_exists():
            self.reload()

    def edit(self):
        it = self._current()
        if not self._editable(it):
            return
        rule = it["local"]
        if rule is None:            # Outlook'ta oluşturulmuş kural: uygulamaya bağlanır, sunucuda güncellenir
            rid = self.app.db.save_rule(dict(it["simple"]))
            rule = dict(self.app.db.get_rule(rid))
        else:
            rule = dict(rule)
            if it["simple"]:        # sunucudaki güncel hâli esas alınır (Outlook'ta değiştirilmiş olabilir)
                rule.update({k: v for k, v in it["simple"].items() if k != "id"})
        RuleEditor(self.app, rule, on_server_done=self._after_server)
        if self.winfo_exists():
            self.reload()

    def toggle(self):
        it = self._current()
        if not self._toggleable(it):
            return
        value = not it["enabled"]
        if it["local"]:
            r = dict(it["local"])
            r["enabled"] = int(value)
            self.app.db.save_rule(r)
            if r["server"] and it["where"] != "local":
                self.app.push_rule(r["id"], on_done=self._after_server)
        elif it["sid"]:
            self.app.set_server_rule_enabled(it["sid"], value, on_done=self._after_server)
            return
        self.reload()

    def delete(self):
        it = self._current()
        if it is None:
            return
        on_server = it["where"] in ("server",) and it["sid"]
        msg = f"'{it['name']}' kuralı silinsin mi?"
        if on_server:
            msg += "\n\nKural Exchange sunucusundan da silinecek; Outlook'ta ve telefonda da artık çalışmaz."
        if not messagebox.askyesno("Kuralı sil", msg, parent=self):
            return
        if it["local"]:
            self.app.db.delete_rule(it["local"]["id"])
        self.app.db.log("RULE_DELETE", it["name"])
        if on_server:
            self.app.remove_server_rule(it["sid"], on_done=self._after_server)
        self.reload()

    def run_now(self):
        self.app.run_rules_now()


# ================================================================== şablonlar
class TemplatesDialog(_Dialog):
    def __init__(self, app, on_insert=None, initial_body="", parent=None):
        super().__init__(parent or app, "Hızlı metinler", "template", 820, 540,
                         "Sık kullandığınız yanıtları kaydedin ve ileti yazarken tek tıkla ekleyin.")
        self.app, self.on_insert, self.current = app, on_insert, None
        paned = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0)
        paned.pack(fill="both", expand=True, padx=22, pady=(0, 6))
        left = tk.Frame(paned, bg=P.nav)
        self.lb = tk.Listbox(left, activestyle="none", bg=P.nav, fg=P.text, relief="flat", bd=0,
                             highlightthickness=0, font=(F.ui, 10), selectbackground=P.select,
                             selectforeground=P.text)
        self.lb.pack(fill="both", expand=True, padx=4, pady=4)
        self.lb.bind("<<ListboxSelect>>", lambda e: self._load())
        if on_insert:
            self.lb.bind("<Double-1>", lambda e: self._insert_row(e))
            self.lb.bind("<Return>", lambda e: self._insert_row())
        paned.add(left, width=240)
        right = tk.Frame(paned, bg=P.surface)
        _label(right, "Ad").pack(anchor="w", padx=12, pady=(8, 0))
        self.name = tk.StringVar()
        ttk.Entry(right, textvariable=self.name).pack(fill="x", padx=12, pady=(2, 8))
        _label(right, "Metin").pack(anchor="w", padx=12)
        self.body = ScrolledText(right, height=10)
        self.body.pack(fill="both", expand=True, padx=12, pady=(2, 8))
        paned.add(right)
        buttons = [("Kapat", self.destroy, "ghost"), ("Sil", self.delete, "ghost"), ("Yeni", self.new, "ghost"),
                   ("Kaydet", self.save, "ghost")]
        if on_insert:
            # çift tıklama metni ekler, pencere açık kalır; Tamam kapatır
            buttons = [("Tamam", self.destroy, "primary"), ("Ekle", self.insert, "ghost"),
                       ("Sil", self.delete, "ghost"), ("Yeni", self.new, "ghost"), ("Kaydet", self.save, "ghost")]
        bar = self.footer(buttons)
        self.info = tk.Label(bar, text="Çift tıklayarak iletiye ekleyin" if on_insert else "", bg=P.nav,
                             fg=P.muted, font=(F.ui, 9))
        self.info.pack(side="left", padx=14)
        self.inserted = 0
        self.reload()
        if initial_body:
            self.new()
            self.body.text.insert("1.0", initial_body)
        elif self.rows:
            self.lb.selection_set(0)
            self._load()

    def reload(self, select_id=None):
        self.rows = [dict(r) for r in self.app.db.list_templates()]
        self.lb.delete(0, "end")
        for i, r in enumerate(self.rows):
            self.lb.insert("end", "  " + r["name"])
            if r["id"] == select_id:
                self.lb.selection_set(i)

    def _load(self):
        s = self.lb.curselection()
        if not s:
            return
        self.current = self.rows[s[0]]
        self.name.set(self.current["name"])
        self.body.text.delete("1.0", "end")
        self.body.text.insert("1.0", self.current["body"])

    def new(self):
        self.current = None
        self.lb.selection_clear(0, "end")
        self.name.set("")
        self.body.text.delete("1.0", "end")

    def save(self):
        name, body = self.name.get().strip(), self.body.text.get("1.0", "end-1c").strip()
        if not name or not body:
            messagebox.showerror("Hızlı metinler", "Ad ve metin boş olamaz.", parent=self)
            return
        tid = self.app.db.save_template(name, body, self.current["id"] if self.current else None)
        self.reload(select_id=tid)
        self.current = next((r for r in self.rows if r["id"] == tid), None)

    def delete(self):
        if self.current and messagebox.askyesno("Hızlı metinler", f"'{self.current['name']}' silinsin mi?",
                                                parent=self):
            self.app.db.delete_template(self.current["id"])
            self.new()
            self.reload()

    def insert(self):
        """Düzenleyicideki metni ekler (kaydedilmemiş değişiklikler dahil); pencere açık kalır."""
        body = self.body.text.get("1.0", "end-1c").strip()
        if body and self.on_insert:
            self._do_insert(body, self.name.get().strip())

    def _insert_row(self, e=None):
        idx = self.lb.nearest(e.y) if e is not None else (self.lb.curselection() or [None])[0]
        if idx is None or not (0 <= idx < len(self.rows)):
            return "break"
        self.lb.selection_clear(0, "end")
        self.lb.selection_set(idx)
        self._load()
        self._do_insert(self.rows[idx]["body"], self.rows[idx]["name"])
        return "break"

    def _do_insert(self, body: str, name: str):
        self.on_insert(body)
        self.inserted += 1
        self.info.configure(text=f"“{name or 'Metin'}” iletiye eklendi ({self.inserted}). Bitirince Tamam'a basın.",
                            fg=P.brand_text)


# ================================================================== otomatik yanıtlar
class OofDialog(_Dialog):
    def __init__(self, app):
        super().__init__(app, "Otomatik yanıtlar", "plane", 640, 660,
                         "İzinde veya ofis dışındayken size yazanlara otomatik yanıt gönderin. Ayar sunucuda "
                         "tutulur; uygulama kapalıyken de çalışır.")
        self.app = app
        f = tk.Frame(self, bg=P.surface)
        f.pack(fill="both", expand=True, padx=22)
        self.state = tk.StringVar(value="off")
        for val, text in (("off", "Otomatik yanıtları gönderme"), ("on", "Otomatik yanıtları gönder"),
                          ("scheduled", "Yalnızca şu zaman aralığında gönder:")):
            ttk.Radiobutton(f, text=text, value=val, variable=self.state, command=self._toggle).pack(anchor="w",
                                                                                                    pady=1)
        row = tk.Frame(f, bg=P.surface)
        row.pack(fill="x", padx=(24, 0), pady=(2, 8))
        start = datetime.now().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        self.start = tk.StringVar(value=start.strftime("%d.%m.%Y %H:%M"))
        self.end = tk.StringVar(value=(start + timedelta(days=7)).strftime("%d.%m.%Y %H:%M"))
        _label(row, "Başlangıç").pack(side="left")
        self.e_start = ttk.Entry(row, textvariable=self.start, width=17)
        self.e_start.pack(side="left", padx=(6, 14))
        _label(row, "Bitiş").pack(side="left")
        self.e_end = ttk.Entry(row, textvariable=self.end, width=17)
        self.e_end.pack(side="left", padx=6)
        _label(f, "Kuruluşumun içindeki kişilere gönderilecek yanıt").pack(anchor="w", pady=(6, 2))
        self.internal = ScrolledText(f, height=5)
        self.internal.pack(fill="x")
        self.audience = tk.StringVar(value="All")
        ext = tk.Frame(f, bg=P.surface)
        ext.pack(fill="x", pady=(10, 2))
        _label(ext, "Kuruluş dışına:").pack(side="left")
        ttk.Combobox(ext, textvariable=self.audience, state="readonly", width=34,
                     values=["Herkese yanıt ver", "Yalnızca kişilerime yanıt ver", "Kuruluş dışına yanıt verme"]
                     ).pack(side="left", padx=8)
        self._aud_map = {"All": "Herkese yanıt ver", "Known": "Yalnızca kişilerime yanıt ver",
                         "None": "Kuruluş dışına yanıt verme"}
        self.audience.set(self._aud_map["All"])
        self.external = ScrolledText(f, height=5)
        self.external.pack(fill="x", pady=(4, 0))
        self.info = tk.Label(f, text="Sunucudan okunuyor...", bg=P.surface, fg=P.muted, font=(F.ui, 9))
        self.info.pack(anchor="w", pady=(8, 0))
        self.footer([("Kaydet", self.save, "primary"), ("İptal", self.destroy, "ghost")])
        self._toggle()
        if app.demo or not app.backend or not app.backend.supports_oof:
            self.info.configure(text="Bu hesap türünde veya demo modunda otomatik yanıtlar kullanılamaz.")
        elif app.ensure_password():
            app.run_bg(app.backend.get_oof, self._loaded,
                       lambda e: self.winfo_exists() and self.info.configure(text=f"Okunamadı: {e}"))

    def _toggle(self):
        st = "normal" if self.state.get() == "scheduled" else "disabled"
        self.e_start.configure(state=st)
        self.e_end.configure(state=st)

    def _loaded(self, d):
        if not self.winfo_exists():
            return
        self.state.set(d["state"])
        self.audience.set(self._aud_map.get(d["audience"], self._aud_map["All"]))
        for w, txt in ((self.internal, d["internal"]), (self.external, d["external"])):
            w.text.delete("1.0", "end")
            w.text.insert("1.0", txt)
        if d["state"] == "scheduled" and d.get("start") and d.get("end"):
            self.start.set(d["start"].astimezone().strftime("%d.%m.%Y %H:%M"))
            self.end.set(d["end"].astimezone().strftime("%d.%m.%Y %H:%M"))
        if not d["internal"]:
            self.internal.text.insert("1.0", "Merhaba,\n\nŞu anda ofis dışındayım ve e-postalarıma sınırlı "
                                             "erişimim var. Döndüğümde size en kısa sürede yanıt vereceğim.\n\n"
                                             "İyi çalışmalar.")
        self.info.configure(text="Durum: " + {"off": "kapalı", "on": "açık",
                                               "scheduled": "zamanlanmış"}[d["state"]])
        self._toggle()

    def save(self):
        d = {"state": self.state.get(),
             "audience": next(k for k, v in self._aud_map.items() if v == self.audience.get()),
             "internal": self.internal.text.get("1.0", "end-1c").strip(),
             "external": self.external.text.get("1.0", "end-1c").strip()}
        if d["state"] != "off" and not d["internal"]:
            messagebox.showerror("Otomatik yanıtlar", "Yanıt metni boş olamaz.", parent=self)
            return
        if d["state"] == "scheduled":
            s, e = parse_local(self.start.get()), parse_local(self.end.get())
            if not s or not e or s >= e or e <= datetime.now():
                messagebox.showerror("Otomatik yanıtlar", "Geçerli bir başlangıç ve gelecekte bir bitiş zamanı "
                                                           "girin (GG.AA.YYYY SS:DD).", parent=self)
                return
            d["start"], d["end"] = s.astimezone(), e.astimezone()
        if self.app.demo or not self.app.backend or not self.app.backend.supports_oof:
            self.destroy()
            return
        self.info.configure(text="Kaydediliyor...")

        def done(_):
            self.app.db.log("OOF", {"off": "kapatıldı", "on": "açıldı", "scheduled": "zamanlandı"}[d["state"]])
            self.app.set_oof_state(d["state"], d.get("end"))
            if self.winfo_exists():
                self.destroy()
        self.app.run_bg(lambda: self.app.backend.set_oof(d), done,
                        lambda e: messagebox.showerror("Otomatik yanıtlar", str(e), parent=self))


# ================================================================== kısayollar
SHORTCUTS = [
    ("Genel", [("Ctrl+K", "Komut paleti"), ("Ctrl+N", "Yeni e-posta"), ("Ctrl+E", "Arama"),
               ("F9", "Gönder / Al"), ("F5", "Listeyi yenile"), ("Ctrl+Shift+B", "Adres defteri"),
               ("F1", "Bu pencere")]),
    ("İleti", [("Ctrl+R", "Yanıtla"), ("Ctrl+Shift+R", "Tümünü yanıtla"), ("Ctrl+F", "İlet"),
               ("Ctrl+Q / Ctrl+U", "Okundu / Okunmadı"), ("Insert", "Bayrak"), ("Ctrl+P", "Sabitle"),
               ("Ctrl+H", "Ertele"), ("Delete", "Sil"), ("Backspace", "Arşivle")]),
    ("Liste", [("↑ / ↓", "İletiler arasında gezin"), ("Shift+↑ / ↓", "Seçimi genişlet"),
               ("Ctrl+A", "Tümünü seç"), ("Enter", "Ayrı pencerede aç"), ("Sürükle-bırak", "Klasöre taşı")]),
    ("Yazarken", [("Ctrl+Enter", "Gönder"), ("Ctrl+S", "Taslağı kaydet"), ("Tab / Enter", "Öneriyi seç")]),
    ("Arama", [("kimden:ali", "Gönderene göre"), ("kime:ayse", "Alıcıya göre"), ("konu:teklif", "Konuya göre"),
               ("ek:var", "Ekli iletiler"), ("okunmamış / bayraklı", "Duruma göre"),
               ("sonra:01.11.2026", "Tarihten sonra"), ("önce:30.11.2026", "Tarihten önce")]),
]


class ShortcutsDialog(_Dialog):
    def __init__(self, app):
        super().__init__(app, "Klavye kısayolları", "keyboard", 760, 600)
        canvas_frame = tk.Frame(self, bg=P.surface)
        canvas_frame.pack(fill="both", expand=True, padx=22, pady=(0, 16))
        cols = [tk.Frame(canvas_frame, bg=P.surface) for _ in range(2)]
        for i, c in enumerate(cols):
            c.pack(side="left", fill="both", expand=True, padx=(0, 20 if i == 0 else 0))
        for i, (section, items) in enumerate(SHORTCUTS):
            col = cols[0 if i in (0, 1) else 1]
            tk.Label(col, text=section.upper(), bg=P.surface, fg=P.subtle, font=(F.semibold, 8)).pack(
                anchor="w", pady=(10, 4))
            for key, desc in items:
                row = tk.Frame(col, bg=P.surface)
                row.pack(fill="x", pady=1)
                tk.Label(row, text=key, bg=P.nav, fg=P.text, font=("Consolas", 9), padx=6, pady=1).pack(side="left")
                tk.Label(row, text=desc, bg=P.surface, fg=P.text, font=(F.ui, 9)).pack(side="left", padx=8)
