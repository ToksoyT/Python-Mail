"""Outlook veri dosyası (.pst) görüntüleyici: klasör ağacı, ileti listesi ve okuma bölmesi (salt okunur).

PST dosyasına hiç yazılmaz. İletiler ayrı süreçte önbelleğe indekslenir (pst_index); liste indeksleme sürerken
de kullanılabilir. Henüz çevrilmemiş bir ileti açılırsa yalnızca o ileti beklemeden (arka planda) çevrilir.
Yanıtla / İlet etkin hesapla yapılır; okundu işareti yalnızca önbellekte tutulur.
"""
from __future__ import annotations

import logging
import os
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import pst_index as X
from ..utils import date_group, display_name, display_names, email_of, format_date_short, parse_search, safe_filename
from .message_list import MessageList
from .reading_pane import ReadingPane
from .theme import F, P, IconButton, SearchBox, hline

log = logging.getLogger(__name__)

POLL_MS = 900


class _PstApp:
    """Okuma bölmesi için uygulama görünümü: veritabanı PST önbelleği, geri kalan her şey ana pencere."""

    def __init__(self, app, win):
        self._app, self._win = app, win

    @property
    def db(self):
        return self._win.db

    def __getattr__(self, name):
        return getattr(self._app, name)

    def folder_label(self, key):
        return self._win.folder_names.get(key, key)

    def show_thread_message(self, mid):
        self._win.show_message(mid)


class PstWindow(tk.Toplevel):
    def __init__(self, app, path: str):
        super().__init__(app)
        self.app, self.path = app, path
        self.db = X.open_cache(path)
        self.view = _PstApp(app, self)
        self.folder_names: dict[str, str] = {}
        self.current = None
        self._sig = None
        self._list_sig = None
        self._poll_job = None
        self._closed = False
        self._reader = None
        self.exec = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pst-view")
        self._pending: set[int] = set()

        self.configure(bg=P.surface)
        self.title(f"{Path(path).name} — Outlook veri dosyası")
        self.geometry(f"1320x840+{app.winfo_rootx() + 60}+{app.winfo_rooty() + 40}")
        self.minsize(900, 560)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<Escape>", self._escape)
        for seq in ("<Control-e>", "<Control-E>", "<Control-f>", "<Control-F>"):
            self.bind(seq, lambda e: (self.search.entry.focus_set(), "break")[1])
        app.pst_indexer.request(path, front=True)
        app._pst_poll()
        self._poll()

    # ------------------------------------------------------------------ arayüz
    def _build(self):
        bar = tk.Frame(self, bg=P.surface)
        bar.pack(fill="x", padx=12, pady=8)
        IconButton(bar, "Yanıtla", "reply", lambda: self._reply(False)).pack(side="left")
        IconButton(bar, "Tümünü Yanıtla", "reply_all", lambda: self._reply(True)).pack(side="left")
        IconButton(bar, "İlet", "forward", self._forward).pack(side="left")
        IconButton(bar, "Ekleri kaydet", "download", self._save_attachments).pack(side="left")
        IconButton(bar, ".eml kaydet", "save", self._export_eml).pack(side="left")
        IconButton(bar, "Dosya konumu", "open", self._open_location).pack(side="left")

        # arama çubuğu: kendi satırında, tam genişlik (düğmeler yeri doldurunca kaybolmasın)
        srow = tk.Frame(self, bg=P.surface)
        srow.pack(fill="x", padx=14, pady=(0, 8))
        self.search_all = tk.BooleanVar(value=True)
        opts = tk.Frame(srow, bg=P.surface)
        opts.pack(side="right", padx=(10, 0))
        for text, val in (("Tüm veri dosyası", True), ("Bu klasör", False)):
            ttk.Radiobutton(opts, text=text, value=val, variable=self.search_all,
                            command=lambda: self.load(keep=False) if self.search.get() else None).pack(
                side="left", padx=(0, 8))
        self.search = SearchBox(srow, "Bu veri dosyasında ara — konu, kişi, metin   (Ctrl+E)", width=40,
                                on_change=lambda _: self._debounced_search())
        self.search.pack(side="left", fill="x", expand=True)
        self.search.entry.bind("<Return>", lambda e: (self.load(keep=False), "break")[1])
        self.search.entry.bind("<Down>", lambda e: (self.msg_list.focus_set(), "break")[1])
        self.search_info = tk.Label(self, text="", bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w")
        self._search_job = None
        self.state_lbl = tk.Label(self, text="", bg=P.info_bg, fg=P.brand_darker, font=(F.ui, 9), anchor="w",
                                  padx=14, pady=5)
        hline(self)

        paned = tk.PanedWindow(self, orient="horizontal", bg=P.border, sashwidth=1, bd=0, opaqueresize=True)
        paned.pack(fill="both", expand=True)
        self.paned = paned
        left = tk.Frame(paned, bg=P.nav)
        tk.Label(left, text="KLASÖRLER", bg=P.nav, fg=P.subtle, font=(F.semibold, 8), anchor="w").pack(
            fill="x", padx=14, pady=(12, 4))
        style = ttk.Style(self)
        style.configure("Pst.Treeview", background=P.nav, fieldbackground=P.nav, foreground=P.text,
                        borderwidth=0, rowheight=30, font=(F.ui, 10))
        style.map("Pst.Treeview", background=[("selected", P.select)], foreground=[("selected", P.text)])
        self.tree = ttk.Treeview(left, show="tree", style="Pst.Treeview", selectmode="browse")
        self.tree.pack(fill="both", expand=True, padx=(6, 0))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_folder())
        paned.add(left, minsize=180, width=240)

        mid = tk.Frame(paned, bg=P.surface)
        self.title_lbl = tk.Label(mid, text="", bg=P.surface, fg=P.text, font=(F.semibold, 14), anchor="w")
        self.title_lbl.pack(fill="x", padx=16, pady=(12, 6))
        self.msg_list = MessageList(mid, on_select=self._on_select, on_open=self._open_window,
                                    compact=not self.app.cfg.ui.show_preview)
        self.msg_list.pack(fill="both", expand=True)
        paned.add(mid, minsize=320, width=440)

        right = tk.Frame(paned, bg=P.surface)
        self.pane = ReadingPane(right, self.view, show_actions=False)
        self.pane.pack(fill="both", expand=True)
        paned.add(right, minsize=360)
        self.pane.clear("Okumak için bir ileti seçin")

    # ------------------------------------------------------------------ durum / klasörler
    def _poll(self):
        self._poll_job = None
        if self._closed:
            return
        try:
            prog = X.progress(self.db)
        except Exception:  # noqa: BLE001
            prog = {"state": "new", "total": 0, "done": 0, "error": "", "name": ""}
        st = prog["state"]
        if prog["name"]:
            self.title(f"{prog['name']} — {Path(self.path).name}")
        if st == "error":
            self._show_state(f"Bu dosya açılamadı: {prog['error']}", error=True)
        elif st in ("new", "listing"):
            self._show_state("Veri dosyası okunuyor…")
        elif st == "bodies" and prog["total"]:
            pct = int(prog["done"] * 100 / max(1, prog["total"]))
            self._show_state(f"İletiler hazırlanıyor: {prog['done']} / {prog['total']} (%{pct}) — "
                             "liste kullanılabilir, açtığınız ileti hemen hazırlanır")
        else:
            self._show_state("")
        folders = self.db.list_user_folders()
        sig = tuple((f["key"], f["name"], f["parent"]) for f in folders)
        if sig != self._sig:
            self._sig = sig
            self._render_tree(folders)
        if self.current:
            self._reload_if_changed()
        if st not in ("done", "error"):
            self._poll_job = self.after(POLL_MS, self._poll)

    def _show_state(self, text, error=False):
        if text:
            self.state_lbl.configure(text=text, fg=P.danger_fg if error else P.brand_darker,
                                     bg=P.danger_bg if error else P.info_bg)
            if not self.state_lbl.winfo_manager():
                self.state_lbl.pack(fill="x", before=self.paned)
        else:
            self.state_lbl.pack_forget()

    def _render_tree(self, folders):
        counts = {r[0]: (r[1], r[2]) for r in self.db._all(
            "SELECT folder, COUNT(*), SUM(is_read=0) FROM messages GROUP BY folder")}
        sel = self.current
        self.tree.delete(*self.tree.get_children())
        self.folder_names = {f["key"]: f["name"] for f in folders}
        roots = []
        for f in folders:
            parent = f["parent"] if f["parent"] in self.folder_names else ""
            n, unread = counts.get(f["key"], (0, 0))
            text = f"  {f['name']}" + (f"   ({unread})" if unread else "")
            self.tree.insert(parent, "end", iid=f["key"], text=text, open=True)
            if not parent:
                roots.append(f["key"])
        if not folders:
            return
        if sel not in self.folder_names:
            # kök ("Kişisel Klasörler" / "Outlook veri dosyasının üstü") boşsa iletisi olan ilk klasörü aç
            first = next((f["key"] for f in folders if counts.get(f["key"], (0, 0))[0]), folders[0]["key"])
            sel = first
        self.tree.selection_set(sel)
        self.tree.see(sel)

    def _on_folder(self):
        sel = self.tree.selection()
        if not sel:
            return
        if sel[0] != self.current:
            self.current = sel[0]
            if self.search.get() and self.search_all.get():
                self.search.set("")              # tüm dosyada aramadan klasöre dönüş
            self.load(keep=False)

    # ------------------------------------------------------------------ liste
    def _escape(self, e):
        """Esc: önce aramayı temizler, arama boşsa pencereyi kapatır."""
        if self.search.get():
            self.search.set("")
            self.load(keep=False)
            return "break"
        if e.widget is self.search.entry:
            return "break"
        self.close()
        return "break"

    def _debounced_search(self):
        if self._search_job:
            self.after_cancel(self._search_job)
        self._search_job = self.after(250, lambda: self.load(keep=False))

    def _reload_if_changed(self):
        sig = self.db._one("SELECT COUNT(*), SUM(raw IS NULL) FROM messages WHERE folder=?", (self.current,))
        if tuple(sig) != self._list_sig:
            self.load(keep=True)

    def load(self, keep=True):
        if not self.current:
            return
        query = self.search.get()
        search, filters = parse_search(query) if query else ("", {})
        scope = "*" if (query and self.search_all.get()) else self.current
        rows = self.db.list_messages(scope, search, "date", True, filters=filters)
        self._list_sig = tuple(self.db._one("SELECT COUNT(*), SUM(raw IS NULL) FROM messages WHERE folder=?",
                                            (self.current,)))
        items = []
        for r in rows:
            sent = "gönderilmiş" in self.folder_names.get(r["folder"], "").casefold() or \
                "sent" in self.folder_names.get(r["folder"], "").casefold()
            who = display_names(r["to_addrs"]) if sent else display_name(r["sender"])
            items.append({
                "id": r["id"], "who": who or "(bilinmeyen)", "key": email_of(r["to_addrs"] if sent else r["sender"]),
                "subject": r["subject"], "preview": r["preview"] or "",
                "date_str": format_date_short(r["date"]), "group": date_group(r["date"]),
                "unread": not r["is_read"], "flagged": bool(r["is_flagged"]), "att": bool(r["has_attachments"]),
                "importance": r["importance"], "pinned": False, "snoozed": False, "cls": "",
                "folder_label": self.folder_names.get(r["folder"], "") if scope == "*" else "", "cats": (),
            })
        name = self.folder_names.get(self.current, "")
        self.title_lbl.configure(text=f"Arama sonuçları ({len(rows)})" if query else name)
        self._paint_search_info(query, len(rows), scope)
        self.msg_list.set_empty_text("Sonuç bulunamadı" if query else "Bu klasör boş")
        self.msg_list.set_rows(items, True, keep=keep)
        if not items:
            self.pane.clear("Sonuç bulunamadı" if query else "Bu klasör boş")

    def _paint_search_info(self, query, n, scope):
        if not query:
            self.search_info.pack_forget()
            return
        where = "tüm veri dosyasında" if scope == "*" else f"'{self.folder_names.get(scope, '')}' klasöründe"
        text = f"{n} sonuç {where}   ·   ipucu: kimden:ali  kime:ayse  konu:teklif  ek:var  sonra:01.01.2024"
        pending = self.db._one("SELECT COUNT(*) FROM messages WHERE raw IS NULL")[0]
        if pending:
            text += f"   ·   {pending} iletinin metni henüz hazırlanıyor (bunlarda yalnızca konu ve kişide aranır)"
        self.search_info.configure(text=text)
        if not self.search_info.winfo_manager():
            self.search_info.pack(fill="x", padx=18, pady=(0, 4), before=self.paned)

    def _on_select(self, ids):
        if not ids:
            self.pane.clear("Okumak için bir ileti seçin")
            return
        if len(ids) > 1:
            self.pane.clear(f"{len(ids)} ileti seçildi")
            return
        self.show_message(ids[0])

    def show_message(self, mid: int):
        row = self.db.get_message(mid)
        if row is None:
            return
        if row["raw"] is None:
            self.pane.clear("İleti hazırlanıyor…")
            self._convert(mid, row["uid"])
            return
        if self.pane.msg_id != mid:
            self.pane.show(row)
        if not row["is_read"]:
            with self.db.lock:
                self.db.conn.execute("UPDATE messages SET is_read=1 WHERE id=?", (mid,))
                self.db.conn.commit()
            self.msg_list.update_row(mid, unread=False)

    def _convert(self, mid, nid):
        if mid in self._pending:
            return
        self._pending.add(mid)
        path, db = self.path, self.db

        def job():
            if self._reader is None:
                from ..pst import PSTReader
                self._reader = PSTReader(path)
            raw, info = X.convert_message(self._reader, nid)
            with db.lock:
                if db.conn.execute("SELECT raw IS NULL FROM messages WHERE id=?", (mid,)).fetchone()[0]:
                    X._update_from_mime(db, mid, raw, info)
                db.conn.commit()

        def done(_):
            self._pending.discard(mid)
            if self._closed:
                return
            if self.msg_list.selection() == [mid]:
                self.show_message(mid)
            self.load(keep=True)

        def failed(e):
            self._pending.discard(mid)
            if not self._closed:
                self.pane.clear(f"İleti okunamadı: {e}")
        self.app.run_bg(job, done, failed, executor=self.exec)

    def _open_window(self, ids):
        """Çift tıklama: iletiyi ayrı pencerede açar (okuma bölmesiyle aynı görünüm)."""
        if not ids:
            return
        row = self.db.get_message(ids[0])
        if row is None:
            return
        if row["raw"] is None:
            self._convert(row["id"], row["uid"])
            return
        win = tk.Toplevel(self)
        win.configure(bg=P.surface)
        win.title(row["subject"] or "(Konu yok)")
        win.geometry(f"960x760+{self.winfo_rootx() + 80}+{self.winfo_rooty() + 40}")
        bar = tk.Frame(win, bg=P.surface)
        bar.pack(fill="x", padx=12, pady=8)
        IconButton(bar, "Yanıtla", "reply", lambda: self.app.reply(row=row)).pack(side="left")
        IconButton(bar, "Tümünü Yanıtla", "reply_all",
                   lambda: self.app.reply(reply_all=True, row=row)).pack(side="left")
        IconButton(bar, "İlet", "forward", lambda: self.app.forward(row=row)).pack(side="left")
        IconButton(bar, "Kapat", "cancel", win.destroy).pack(side="right")
        hline(win)
        pane = ReadingPane(win, self.view, show_actions=False)
        pane.pack(fill="both", expand=True)
        pane.show(row)
        win.bind("<Escape>", lambda e: win.destroy())

    # ------------------------------------------------------------------ eylemler
    def _row(self):
        ids = self.msg_list.selection()
        if not ids:
            return None
        row = self.db.get_message(ids[0])
        if row is not None and row["raw"] is None:
            messagebox.showinfo("Veri dosyası", "İleti hazırlanıyor, birkaç saniye sonra yeniden deneyin.", parent=self)
            self._convert(row["id"], row["uid"])
            return None
        return row

    def _reply(self, reply_all):
        row = self._row()
        if row is not None:
            self.app.reply(reply_all=reply_all, row=row)

    def _forward(self):
        row = self._row()
        if row is not None:
            self.app.forward(row=row)

    def _save_attachments(self):
        row = self._row()
        if row is None:
            return
        from ..mail_service import extract_attachments
        atts = extract_attachments(row["raw"]) if row["has_attachments"] else []
        if not atts:
            messagebox.showinfo("Ekleri kaydet", "Bu iletide ek yok.", parent=self)
            return
        self.app.save_attachment_list(atts)

    def _export_eml(self):
        row = self._row()
        if row is None or not row["raw"]:
            return
        name = safe_filename((row["subject"] or "ileti")[:80]) + ".eml"
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".eml", initialfile=name,
                                            filetypes=[("E-posta iletisi", "*.eml")])
        if path:
            Path(path).write_bytes(row["raw"])
            self.app.set_status(f"Kaydedildi: {path}")

    def _open_location(self):
        import subprocess
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.path)])
        except OSError:
            pass

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._poll_job:
            try:
                self.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        reader, db = self._reader, self.db

        def cleanup():
            if reader is not None:
                reader.close()
            db.close()
        try:
            self.exec.submit(cleanup)
        except RuntimeError:
            pass
        self.exec.shutdown(wait=False)
        self.app._pst_windows.pop(X.norm(self.path), None)
        self.destroy()
