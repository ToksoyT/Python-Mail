"""Ana pencere: renkli kategoriler ve konuşma görünümü."""
from __future__ import annotations

import logging
import tkinter as tk
from tkinter import messagebox, ttk

from ..categories import PRESETS, CategoryStore
from ..database import join_categories, split_categories
from .theme import F, P

log = logging.getLogger(__name__)
NO_CONVERSATION = ("DRAFTS", "OUTBOX", "SNOOZED")


class OrganizeMixin:
    """MainWindow'a karışır: self.db, self.cfg, self.backend, self.msg_list, self.reading gerekir."""

    # ================================================================ kategoriler
    def _init_categories(self):
        self.categories = CategoryStore(self.db)

    def refresh_category_master(self, force=False):
        """Sunucudaki ana kategori listesini (renkleri) arka planda yeniler; en fazla 6 saatte bir."""
        b = self.backend
        if not self.online or b is None or not getattr(b, "supports_categories", False):
            return
        if not force and not self.categories.stale():
            return

        def done(items):
            if items:
                self.categories.set_master(items)
                self.msg_list._redraw()
                if self.reading.row is not None:
                    self.reading._show_categories(self.reading.row)
        self.run_bg(b.category_master, done, lambda e: log.info("Kategori listesi alınamadı: %s", e),
                    executor=self.dir_executor)

    def category_menu(self, parent, ids=None) -> tk.Menu:
        """Seçili (ya da verilen) iletiler için onay kutulu kategori menüsü."""
        m = tk.Menu(parent, tearoff=False)
        self._fill_category_menu(m, ids)
        return m

    def _fill_category_menu(self, m: tk.Menu, ids=None):
        m.delete(0, "end")
        ids = list(ids) if ids is not None else self.action_ids()
        if not ids:
            m.add_command(label="(İleti seçilmedi)", state="disabled")
            return
        rows = self.db.get_categories(ids)
        current = [set(c.casefold() for c in split_categories(r["categories"])) for r in rows]
        names = self.categories.names()
        self._cat_vars = []
        for name in names[:40]:
            on = bool(current) and all(name.casefold() in c for c in current)
            var = tk.BooleanVar(value=on)
            self._cat_vars.append(var)
            bg, _fg = self.categories.chip(name)
            m.add_checkbutton(label=f"  {name}", variable=var, selectcolor=P.text,
                              image=self._swatch(bg), compound="left",
                              command=lambda n=name, v=var, i=tuple(ids): self.categorize(i, n, v.get()))
        if names:
            m.add_separator()
        m.add_command(label="Yeni kategori...", command=lambda i=tuple(ids): self.new_category(i))
        m.add_command(label="Tüm kategorileri temizle", command=lambda i=tuple(ids): self.clear_categories(i),
                      state="normal" if any(current) else "disabled")
        if getattr(self.backend, "supports_categories", False) and not self.demo:
            m.add_separator()
            m.add_command(label="Renkleri sunucudan yenile", command=lambda: self.refresh_category_master(True))

    def _swatch(self, color: str) -> tk.PhotoImage:
        cache = self.__dict__.setdefault("_swatches", {})
        img = cache.get(color)
        if img is None:
            img = tk.PhotoImage(master=self, width=14, height=14)
            img.put(color, to=(1, 1, 13, 13))
            img.put(P.border_strong, to=(0, 0, 14, 1))
            img.put(P.border_strong, to=(0, 13, 14, 14))
            img.put(P.border_strong, to=(0, 0, 1, 14))
            img.put(P.border_strong, to=(13, 0, 14, 14))
            cache[color] = img
        return img

    def categorize(self, ids, name: str, on: bool):
        """Kategoriyi ekler / kaldırır: yerelde anında, sunucuda arka planda."""
        changes = {}
        for r in self.db.get_categories(ids):
            cats = split_categories(r["categories"])
            has = any(c.casefold() == name.casefold() for c in cats)
            if on and not has:
                cats.append(name)
            elif not on and has:
                cats = [c for c in cats if c.casefold() != name.casefold()]
            else:
                continue
            changes[r["id"]] = cats
        self._apply_categories(changes)
        verb = "eklendi" if on else "kaldırıldı"
        self.set_status(f"'{name}' kategorisi {len(changes)} iletiye {verb}." if changes else "Değişiklik yok.")

    def clear_categories(self, ids):
        self._apply_categories({r["id"]: [] for r in self.db.get_categories(ids) if r["categories"]})

    def _apply_categories(self, changes: dict):
        if not changes:
            return
        groups: dict[str, list] = {}
        for mid, cats in changes.items():
            groups.setdefault(join_categories(cats), []).append(mid)
        meta = {r["id"]: r for r in self.db.get_meta(list(changes))}
        for joined, mids in groups.items():
            self.db.set_categories(mids, split_categories(joined))
            for mid in mids:
                self.msg_list.update_row(mid, cats=split_categories(joined))
            items = [(meta[m]["folder"], meta[m]["uid"]) for m in mids if m in meta and meta[m]["uid"] is not None]
            b = self.backend
            if items and b is not None and getattr(b, "supports_categories", False):
                self._remote(b.set_categories, items, split_categories(joined))
        if self.reading.msg_id in changes:
            row = self.db.get_message_view(self.reading.msg_id)
            if row:
                self.reading.row = row
                self.reading._show_categories(row)
        self.db.log("CATEGORY", f"{len(changes)} ileti")

    def new_category(self, ids=()):
        dlg = NewCategoryDialog(self, self.categories)
        if not dlg.result:
            return
        name, color = dlg.result
        known = {c["name"].casefold() for c in self.categories.master}
        if name.casefold() not in known:
            self.categories.add_local(name, color)
        if ids:
            self.categorize(ids, name, True)

    # ================================================================ konuşma görünümü
    @property
    def conversation_on(self) -> bool:
        return bool(getattr(self.cfg.ui, "conversation_view", False))

    def toggle_conversation_view(self, value=None):
        value = (not self.conversation_on) if value is None else bool(value)
        self.cfg.ui.conversation_view = value
        try:
            self.cfg.save()
        except Exception:  # noqa: BLE001
            pass
        if hasattr(self, "_view_conv"):
            self._view_conv.set(value)
        self.load_messages()
        if self.reading.row is not None:
            self.reading._show_thread(self.reading.row)
        self.set_status("Konuşma görünümü açık: aynı konudaki iletiler tek satırda." if value
                        else "Konuşma görünümü kapalı.")

    def _group_conversations(self, rows) -> list:
        """Tarihe göre sıralı satırları konuşmalara indirger: her konuşmanın en yeni iletisi temsilcidir."""
        if not self.conversation_on or self.current_folder in NO_CONVERSATION:
            return [(r, None) for r in rows]
        out, by_key = [], {}
        for r in rows:
            key = r["thread_key"]
            if not key:
                out.append((r, None))
                continue
            g = by_key.get(key)
            if g is None:
                g = by_key[key] = {"ids": [], "unread": 0, "flag": False, "att": False}
                out.append((r, g))
            g["ids"].append(r["id"])
            if not r["is_read"]:
                g["unread"] += 1
            g["flag"] = g["flag"] or bool(r["is_flagged"])
            g["att"] = g["att"] or bool(r["has_attachments"])
        return out

    def action_ids(self) -> list[int]:
        """Toplu eylemler için seçim: konuşma görünümünde seçili konuşmaların bu listedeki tüm iletileri."""
        ids = self.selected_ids()
        if not self.conversation_on:
            return ids
        out = []
        for i in ids:
            members = (self.msg_list.rows.get(i) or {}).get("members")
            out.extend(members or [i])
        return list(dict.fromkeys(out))

    def show_thread_message(self, mid: int):
        """Konuşma şeridinden bir ileti seçildi: gövde değişir, liste seçimi korunur."""
        row = self.db.get_message_view(mid)
        if not row:
            return
        if row["folder"] == "DRAFTS":
            self.open_draft(self.db.get_message(mid))
            return
        self.reading.show(row)
        if not row["is_read"]:
            self._set_read([mid], True)


class NewCategoryDialog(tk.Toplevel):
    def __init__(self, app, store: CategoryStore):
        super().__init__(app)
        self.result = None
        self.title("Yeni kategori")
        self.configure(bg=P.surface)
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text="Ad", bg=P.surface, fg=P.text, font=(F.ui, 10)).grid(row=0, column=0, sticky="w",
                                                                              padx=16, pady=(16, 4))
        self.name_var = tk.StringVar()
        e = ttk.Entry(self, textvariable=self.name_var, width=32)
        e.grid(row=0, column=1, sticky="ew", padx=(0, 16), pady=(16, 4))
        tk.Label(self, text="Renk", bg=P.surface, fg=P.text, font=(F.ui, 10)).grid(row=1, column=0, sticky="nw",
                                                                                padx=16, pady=6)
        grid = tk.Frame(self, bg=P.surface)
        grid.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=6)
        self.color = 7
        self._cells = {}
        for n, (hex_, label) in PRESETS.items():
            cell = tk.Label(grid, bg=hex_, width=3, height=1, cursor="hand2", relief="flat",
                            highlightthickness=2, highlightbackground=P.surface)
            cell.grid(row=n // 9, column=n % 9, padx=2, pady=2)
            cell.bind("<Button-1>", lambda ev, c=n: self._pick(c))
            from .theme import Tooltip
            Tooltip(cell, label)
            self._cells[n] = cell
        self._pick(self.color)
        tk.Label(self, text="Kategori adı iletiye sunucuda da yazılır (Outlook ve telefonda görünür). Rengi "
                            "Outlook'un ana listesinde yoksa yalnızca bu uygulamada görünür.",
                 bg=P.surface, fg=P.muted, font=(F.ui, 8), wraplength=360, justify="left").grid(
            row=2, column=0, columnspan=2, sticky="w", padx=16, pady=(4, 8))
        bar = tk.Frame(self, bg=P.surface)
        bar.grid(row=3, column=0, columnspan=2, sticky="e", padx=16, pady=(0, 14))
        ttk.Button(bar, text="Tamam", command=self._ok).pack(side="right")
        ttk.Button(bar, text="İptal", command=self.destroy).pack(side="right", padx=6)
        self.bind("<Return>", lambda ev: self._ok())
        self.bind("<Escape>", lambda ev: self.destroy())
        self._store = store
        e.focus_set()
        self.grab_set()
        self.wait_window()

    def _pick(self, n):
        self.color = n
        for k, cell in self._cells.items():
            cell.configure(highlightbackground=P.text if k == n else P.surface)

    def _ok(self):
        name = self.name_var.get().strip().replace(";", ",")
        if not name:
            return
        if len(name) > 60:
            messagebox.showwarning("Yeni kategori", "Kategori adı en fazla 60 karakter olabilir.", parent=self)
            return
        self.result = (name, self.color)
        self.destroy()

