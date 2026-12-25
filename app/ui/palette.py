"""Komut paleti (Ctrl+K): komutlar, klasörler, kişiler ve ileti araması tek kutuda."""
from __future__ import annotations

import tkinter as tk

from ..database import fold_text
from .theme import F, P, icon


class CommandPalette(tk.Toplevel):
    """items_fn(sorgu) -> [(simge, başlık, açıklama, komut)]"""
    WIDTH, ROW = 620, 44

    def __init__(self, app, items_fn):
        super().__init__(app)
        self.app, self.items_fn = app, items_fn
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.configure(bg=P.border_strong)
        x = app.winfo_rootx() + (app.winfo_width() - self.WIDTH) // 2
        y = app.winfo_rooty() + 90
        self.geometry(f"{self.WIDTH}x{self.ROW * 9 + 64}+{x}+{y}")
        frame = tk.Frame(self, bg=P.surface)
        frame.pack(fill="both", expand=True, padx=1, pady=1)
        top = tk.Frame(frame, bg=P.surface)
        top.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(top, text=icon("command"), bg=P.surface, fg=P.brand_text, font=(F.icon or F.ui, 14)).pack(
            side="left", padx=(0, 10))
        self.var = tk.StringVar()
        self.entry = tk.Entry(top, textvariable=self.var, relief="flat", bd=0, bg=P.surface, fg=P.text,
                              insertbackground=P.text, font=(F.ui, 13))
        self.entry.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Label(top, text="Esc", bg=P.nav, fg=P.muted, font=(F.ui, 8), padx=6).pack(side="right")
        tk.Frame(frame, bg=P.border, height=1).pack(fill="x")
        self.canvas = tk.Canvas(frame, bg=P.surface, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.items, self.index = [], 0
        self.var.trace_add("write", lambda *_: self.refresh())
        self.entry.bind("<Down>", lambda e: self._move(1))
        self.entry.bind("<Up>", lambda e: self._move(-1))
        self.entry.bind("<Return>", lambda e: self._run(self.index))
        self.entry.bind("<Escape>", lambda e: self.destroy())
        self.canvas.bind("<Button-1>", lambda e: self._run(e.y // self.ROW))
        self.canvas.bind("<Motion>", self._hover)
        self.bind("<FocusOut>", lambda e: self.after(150, self._maybe_close))
        self.refresh()
        self.entry.focus_force()

    def _maybe_close(self):
        try:
            if self.winfo_exists() and self.focus_get() is None:
                self.destroy()
        except (KeyError, tk.TclError):
            pass

    def refresh(self):
        self.items = self.items_fn(self.var.get().strip())[:9]
        self.index = 0
        self._draw()

    def _draw(self):
        c = self.canvas
        c.delete("all")
        W = self.WIDTH - 2
        if not self.items:
            c.create_text(W / 2, 40, text="Sonuç yok", fill=P.muted, font=(F.ui, 10))
        for i, (ic, title, desc, _) in enumerate(self.items):
            y = i * self.ROW
            if i == self.index:
                c.create_rectangle(6, y + 2, W - 6, y + self.ROW - 2, fill=P.select, outline="")
                c.create_rectangle(6, y + 10, 9, y + self.ROW - 10, fill=P.brand, outline="")
            c.create_text(30, y + self.ROW / 2, text=icon(ic), font=(F.icon or F.ui, 13), fill=P.brand_text)
            c.create_text(56, y + 14, text=title, anchor="nw", font=(F.ui, 10), fill=P.text)
            if desc:
                c.create_text(W - 18, y + self.ROW / 2, text=desc, anchor="e", font=(F.ui, 8), fill=P.subtle)

    def _move(self, d):
        if self.items:
            self.index = (self.index + d) % len(self.items)
            self._draw()
        return "break"

    def _hover(self, e):
        i = e.y // self.ROW
        if 0 <= i < len(self.items) and i != self.index:
            self.index = i
            self._draw()

    def _run(self, i):
        if 0 <= i < len(self.items):
            cmd = self.items[i][3]
            self.destroy()
            self.app.after(10, cmd)
        return "break"


def fuzzy(query: str, text: str) -> bool:
    """Tüm sorgu sözcükleri metinde geçiyorsa eşleşir (Türkçe duyarsız)."""
    q = fold_text(query).split()
    t = fold_text(text)
    return all(w in t for w in q)
