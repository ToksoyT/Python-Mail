"""Masaüstü bildirimleri (toast): ekranın sağ altında beliren, kendiliğinden kapanan kartlar."""
from __future__ import annotations

import tkinter as tk

from .theme import F, P, Avatar, icon


class Toast(tk.Toplevel):
    WIDTH = 380

    def __init__(self, manager, title, text="", icon_name="bell", avatar=None, actions=None, timeout=7000,
                 on_click=None, accent=None, countdown=None):
        super().__init__(manager.root)
        self.manager = manager
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.configure(bg=P.shadow)
        accent = accent or P.brand
        card = tk.Frame(self, bg=P.toast_bg)
        card.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Frame(card, bg=accent, width=4).pack(side="left", fill="y")
        body = tk.Frame(card, bg=P.toast_bg)
        body.pack(side="left", fill="both", expand=True, padx=(12, 6), pady=10)
        top = tk.Frame(body, bg=P.toast_bg)
        top.pack(fill="x")
        if avatar:
            Avatar(top, size=34, text=avatar[0], key=avatar[1], bg=P.toast_bg).pack(side="left", padx=(0, 10),
                                                                                  anchor="n")
        else:
            tk.Label(top, text=icon(icon_name), bg=P.toast_bg, fg=accent,
                     font=(F.icon or F.ui, 16)).pack(side="left", padx=(0, 10), anchor="n")
        txt = tk.Frame(top, bg=P.toast_bg)
        txt.pack(side="left", fill="x", expand=True)
        tk.Label(txt, text=title, bg=P.toast_bg, fg=P.text, font=(F.semibold, 10), anchor="w", justify="left",
                 wraplength=self.WIDTH - 120).pack(fill="x")
        self.text_lbl = None
        if text:
            self.text_lbl = tk.Label(txt, text=text, bg=P.toast_bg, fg=P.muted, font=(F.ui, 9), anchor="w",
                                     justify="left", wraplength=self.WIDTH - 120)
            self.text_lbl.pack(fill="x", pady=(2, 0))
        close = tk.Label(top, text=icon("close"), bg=P.toast_bg, fg=P.subtle, cursor="hand2",
                         font=(F.icon or F.ui, 8))
        close.pack(side="right", anchor="n", padx=(6, 0))
        close.bind("<Button-1>", lambda e: self.close())
        if actions:
            row = tk.Frame(body, bg=P.toast_bg)
            row.pack(fill="x", pady=(8, 0))
            for label, cmd in actions:
                b = tk.Label(row, text=label, bg=P.toast_bg, fg=P.brand_text, font=(F.semibold, 9),
                             cursor="hand2", padx=2)
                b.pack(side="left", padx=(0, 14))
                b.bind("<Button-1>", lambda e, c=cmd: (self.close(), c()))
        if on_click:
            for w in (card, body, top, txt) + tuple(txt.winfo_children()):
                w.bind("<Button-1>", lambda e: (self.close(), on_click()), add="+")
                w.configure(cursor="hand2")
        self._timeout = timeout
        self._countdown = countdown       # (metin_şablonu, saniye) — "Gönderiliyor... {n}"
        self._job = None
        self._hover = False
        for w in (self, card, body):
            w.bind("<Enter>", lambda e: setattr(self, "_hover", True), add="+")
            w.bind("<Leave>", lambda e: setattr(self, "_hover", False), add="+")
        self.update_idletasks()
        self.height = self.winfo_reqheight()

    def show_at(self, x, y):
        self.geometry(f"{self.WIDTH}x{self.height}+{x}+{y}")
        self._fade(0.0)
        if self._countdown:
            self._tick(self._countdown[1])
        elif self._timeout:
            self._job = self.after(self._timeout, self._auto_close)

    def _fade(self, a):
        if not self.winfo_exists():
            return
        a = min(1.0, a + 0.2)
        try:
            self.attributes("-alpha", a)
        except tk.TclError:
            return
        if a < 1.0:
            self.after(25, lambda: self._fade(a))

    def _tick(self, n):
        if not self.winfo_exists():
            return
        if n <= 0:
            self.close()
            return
        if self.text_lbl is not None:
            self.text_lbl.configure(text=self._countdown[0].format(n=n))
        self._job = self.after(1000, lambda: self._tick(n - 1))

    def _auto_close(self):
        if self._hover:       # fare üzerindeyken kapanmasın
            self._job = self.after(1500, self._auto_close)
        else:
            self.close()

    def close(self):
        if self._job:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if self.winfo_exists():
            self.destroy()
        self.manager._closed(self)


class ToastManager:
    MAX = 4

    def __init__(self, root):
        self.root = root
        self.toasts: list[Toast] = []

    def show(self, title, text="", **kw) -> Toast | None:
        try:
            t = Toast(self, title, text, **kw)
        except tk.TclError:
            return None
        self.toasts.append(t)
        while len(self.toasts) > self.MAX:
            self.toasts[0].close()
        self._layout(new=t)
        return t

    def _work_area(self):
        try:
            import ctypes
            from ctypes import wintypes
            rect = wintypes.RECT()
            ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)   # SPI_GETWORKAREA
            return rect.right, rect.bottom
        except Exception:  # noqa: BLE001
            return self.root.winfo_screenwidth(), self.root.winfo_screenheight() - 48

    def _layout(self, new=None):
        right, bottom = self._work_area()
        y = bottom - 16
        for t in reversed(self.toasts):
            if not t.winfo_exists():
                continue
            y -= t.height
            x = right - Toast.WIDTH - 16
            if t is new:
                t.show_at(x, y)
            else:
                t.geometry(f"+{x}+{y}")
            y -= 10

    def _closed(self, toast):
        if toast in self.toasts:
            self.toasts.remove(toast)
            self._layout()

    def close_all(self):
        for t in list(self.toasts):
            t.close()
