"""Ana pencere: gezinti bölmesinde "Veri dosyaları" (bilgisayardaki .pst dosyaları), PST açma / kaldırma,
indeksleme sürecinin izlenmesi ve pencereye bırakılan dosyalar (.pst açılır, .eml içe alınır, diğerleri yeni
iletiye eklenir)."""
from __future__ import annotations

import logging
import os
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

from .. import pst_index as X
from .theme import F, P, Tooltip, icon

log = logging.getLogger(__name__)


class PstNavMixin:
    def _init_pst(self):
        self.pst_indexer = X.Indexer()
        self._pst_windows: dict = {}
        self._pst_files: list[str] = []
        self._pst_job = None
        self._pst_box = None

    def _build_pst_section(self, parent):
        self._pst_box = tk.Frame(parent, bg=P.nav)
        self._pst_box.pack(fill="x")
        self.after(1500, self._discover_pst)

    def _discover_pst(self):
        if getattr(self, "_closing", False):
            return
        self.run_bg(X.refresh_registry, self._render_pst, lambda e: log.warning("PST arama: %s", e),
                    executor=self.local_executor)

    def _render_pst(self, files=None):
        if files is not None:
            self._pst_files = list(files)
        box = self._pst_box
        if box is None or not box.winfo_exists():
            return
        for w in box.winfo_children():
            w.destroy()
        head = tk.Frame(box, bg=P.nav)
        head.pack(fill="x", padx=18, pady=(18, 4))
        tk.Label(head, text="VERİ DOSYALARI", bg=P.nav, fg=P.subtle, font=(F.semibold, 8)).pack(side="left")
        add = tk.Label(head, text=icon("add"), bg=P.nav, fg=P.muted, cursor="hand2",
                       font=(F.icon, 9) if F.icon else (F.ui, 9))
        add.pack(side="right")
        add.bind("<Button-1>", lambda e: self.add_pst_file())
        Tooltip(add, "Outlook veri dosyası (.pst) aç")
        if not self._pst_files:
            link = tk.Label(box, text="Outlook veri dosyası (.pst) aç…", bg=P.nav, fg=P.muted, cursor="hand2",
                            font=(F.ui, 9), anchor="w")
            link.pack(fill="x", padx=20, pady=(0, 4))
            link.bind("<Button-1>", lambda e: self.add_pst_file())
            return
        from .main_window import NavItem
        for path in self._pst_files:
            item = NavItem(box, path, Path(path).stem, "archive", self.open_pst,
                           on_context=lambda key, e: self._pst_context(key, e))
            item.pack(fill="x")
            try:
                size = os.path.getsize(path)
                Tooltip(item.lbl, f"{path}\n{size / 1048576:.1f} MB — salt okunur açılır")
            except OSError:
                pass

    # ------------------------------------------------------------------ açma / kaldırma
    def open_pst(self, path: str):
        win = self._pst_windows.get(X.norm(path))
        if win is not None:
            try:
                if win.winfo_exists():
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                    return
            except tk.TclError:
                pass
        if not os.path.isfile(path):
            messagebox.showwarning("Veri dosyası", f"Dosya bulunamadı:\n{path}", parent=self)
            self._discover_pst()
            return
        with open(path, "rb") as fh:                    # hızlı biçim denetimi (ilk baytlar)
            head = fh.read(12)
        if head[:4] != b"!BDN":
            messagebox.showerror("Veri dosyası", "Bu dosya bir Outlook veri dosyası (.pst) değil.", parent=self)
            return
        if head[8:10] == b"SO":
            messagebox.showerror("Veri dosyası", "Bu bir çevrimdışı önbellek dosyası (.ost). Yalnızca .pst "
                                 "dosyaları açılabilir; .ost içeriği zaten sunucudaki posta kutunuzdur.",
                                 parent=self)
            return
        from .pst_view import PstWindow
        self._pst_windows[X.norm(path)] = PstWindow(self, path)
        self.db.log("PST_OPEN", path)

    def add_pst_file(self):
        start = next((str(d) for d in X.candidate_dirs() if d.is_dir()), str(Path.home()))
        path = filedialog.askopenfilename(parent=self, title="Outlook veri dosyası aç", initialdir=start,
                                          filetypes=[("Outlook veri dosyası", "*.pst"), ("Tümü", "*.*")])
        if path:
            self._add_and_open_pst(path)

    def _add_and_open_pst(self, path):
        X.add_file(path)
        if X.norm(path) not in {X.norm(p) for p in self._pst_files}:
            self._pst_files.append(path)
            self._render_pst()
        self.open_pst(path)

    def _pst_context(self, path, event):
        m = tk.Menu(self, tearoff=False)
        m.add_command(label="Aç", command=lambda: self.open_pst(path))
        m.add_command(label="Dosya konumunu göster", command=lambda: self._pst_reveal(path))
        m.add_command(label="Önbelleği yeniden oluştur", command=lambda: self._pst_rebuild(path))
        m.add_separator()
        m.add_command(label="Listeden kaldır", command=lambda: self._pst_remove(path))
        m.tk_popup(event.x_root, event.y_root)

    @staticmethod
    def _pst_reveal(path):
        import subprocess
        try:
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            pass

    def _pst_close_window(self, path):
        win = self._pst_windows.get(X.norm(path))
        if win is not None:
            try:
                win.close()
            except tk.TclError:
                pass

    def _pst_rebuild(self, path):
        self._pst_close_window(path)
        self._pst_stop_indexing(path)

        def wipe():
            if not X.delete_cache_files(path, attempts=25):
                raise OSError("önbellek dosyası kullanımda")

        def done(_):
            self.open_pst(path)
        self.run_bg(wipe, done, lambda e: messagebox.showerror(
            "Veri dosyası", f"Önbellek yeniden oluşturulamadı: {e}", parent=self), executor=self.local_executor)

    def _pst_remove(self, path):
        if not messagebox.askyesno("Listeden kaldır",
                                   f"{Path(path).name} listeden kaldırılsın mı?\n\nDosyanın kendisi silinmez; yalnızca "
                                   "bu uygulamadaki önbelleği temizlenir. Yeniden eklemek için + düğmesini kullanın.",
                                   parent=self):
            return
        self._pst_close_window(path)
        self._pst_stop_indexing(path)
        X.remove_file(path, delete_cache=False)
        self._pst_files = [p for p in self._pst_files if X.norm(p) != X.norm(path)]
        self._render_pst()
        self.run_bg(lambda: X.delete_cache_files(path, attempts=25), None,
                    lambda e: log.warning("PST önbelleği silinemedi: %s", e), executor=self.local_executor)

    def _pst_stop_indexing(self, path):
        ix = self.pst_indexer
        ix.queue = [p for p in ix.queue if X.norm(p) != X.norm(path)]
        if ix.current and X.norm(ix.current) == X.norm(path):
            rest = list(ix.queue)
            ix.stop()
            ix.queue = rest
            ix.pump()

    # ------------------------------------------------------------------ indeksleme süreci
    def _pst_poll(self):
        if self._pst_job is not None:
            return

        def tick():
            self._pst_job = None
            if getattr(self, "_closing", False):
                return
            self.pst_indexer.pump()
            if self.pst_indexer.busy or self.pst_indexer.queue:
                self._pst_job = self.after(1000, tick)
        tick()

    def _shutdown_pst(self):
        if self._pst_job:
            try:
                self.after_cancel(self._pst_job)
            except tk.TclError:
                pass
        for win in list(self._pst_windows.values()):
            try:
                win.close()
            except Exception:  # noqa: BLE001
                pass
        self.pst_indexer.stop()

    # ------------------------------------------------------------------ pencereye bırakılan dosyalar
    def _enable_drop(self):
        from .dnd import enable_file_drop
        try:
            self.drop_enabled = enable_file_drop(self, self._files_dropped)
        except Exception:  # noqa: BLE001
            log.exception("Sürükle-bırak etkinleştirilemedi")

    def _files_dropped(self, paths):
        psts = [p for p in paths if p.lower().endswith(".pst") and os.path.isfile(p)]
        emls = [p for p in paths if p.lower().endswith(".eml") and os.path.isfile(p)]
        rest = [p for p in paths if os.path.isfile(p) and p not in psts and p not in emls]
        for p in psts:
            self._add_and_open_pst(p)
        for p in emls:
            self._import_eml_path(p)
        if rest:
            from .compose import ComposeWindow
            win = ComposeWindow(self, signature=self._default_sig("new"))
            win._add_paths(rest)
        if len(paths) > len(psts) + len(emls) + len(rest):
            self.set_status("Klasörler bırakılamaz; yalnızca dosyalar eklenir.")
