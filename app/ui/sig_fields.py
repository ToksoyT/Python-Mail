"""İmza bilgileri listesi: kaydırılabilir, satırlar tutamaçtan (≡) sürüklenerek ya da sağ tık / Alt+↑↓ ile
yeniden sıralanır, göz simgesiyle alan imzada gizlenir. Ayarlar > İmza sekmesi ve İmza düzenleyici kullanır."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import signatures as S
from .theme import F, P, icon

RAW_KEY = {"name": "display_name", "company": "company_name"}
LABELS = {"name": "Ad Soyad", "title": "Unvan", "department": "Departman", "company": "Şirket",
          "phone": "Telefon", "mobile": "Cep telefonu", "email": "E-posta", "website": "Web sitesi",
          "address": "Adres"}


class FieldList(tk.Frame):
    def __init__(self, master, variables: dict, email: str, order=None, hidden=None, on_change=None,
                 bg=None, label_width=12):
        bg = bg or P.surface
        super().__init__(master, bg=bg)
        self.bg = bg
        self.vars = variables                  # ham anahtar -> StringVar (display_name, title, ...)
        self.email = email
        self.order = S.norm_order(order)
        self.hidden = [k for k in (hidden or []) if k in S.DEFAULT_ORDER]
        self.on_change = on_change
        self._drag = None
        self.rows: dict[str, dict] = {}

        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self._sync())
        self.canvas.bind("<Configure>", lambda e: self._sync(width=e.width))
        self._wheel_bind(self.canvas)
        self._wheel_bind(self.inner)
        self.inner.columnconfigure(2, weight=1)

        for k in S.DEFAULT_ORDER:
            self._make_row(k, label_width)
        self.reset_link = tk.Label(self.inner, text="Varsayılan sıraya dön", bg=bg, fg=P.brand_text,
                                   font=(F.ui, 8, "underline"), cursor="hand2")
        self.reset_link.bind("<Button-1>", lambda e: self.reset_order())
        self._wheel_bind(self.reset_link)
        self._relayout()

    # ------------------------------------------------------------------ satırlar
    def _make_row(self, k, label_width):
        bg = self.bg
        grip = tk.Label(self.inner, text=icon("gripper"), bg=bg, fg=P.muted, cursor="fleur",
                        font=(F.icon or F.ui, 9), padx=2)
        lbl = tk.Label(self.inner, text=LABELS[k], bg=bg, fg=P.text, font=(F.ui, 9), anchor="w",
                       width=label_width, cursor="fleur")
        if k == "email":
            entry = tk.Label(self.inner, text=self.email or "(demo)", bg=bg, fg=P.muted, font=(F.ui, 9), anchor="w")
        else:
            entry = ttk.Entry(self.inner, textvariable=self.vars[RAW_KEY.get(k, k)])
            entry.bind("<Alt-Up>", lambda e, k=k: (self.move(k, -1), "break")[1])
            entry.bind("<Alt-Down>", lambda e, k=k: (self.move(k, 1), "break")[1])
        eye = tk.Label(self.inner, bg=bg, fg=P.muted, font=(F.icon or F.ui, 10), cursor="hand2", padx=4)
        eye.bind("<Button-1>", lambda e, k=k: self.toggle_hidden(k))
        for w in (grip, lbl):
            w.bind("<ButtonPress-1>", lambda e, k=k: self._drag_start(k))
            w.bind("<B1-Motion>", self._drag_motion)
            w.bind("<ButtonRelease-1>", lambda e: self._drag_end())
        for w in (grip, lbl, eye):
            w.bind("<Button-3>", lambda e, k=k: self._menu(e, k))
        for w in (grip, lbl, entry, eye):
            self._wheel_bind(w)
        self.rows[k] = {"grip": grip, "label": lbl, "entry": entry, "eye": eye}
        self._paint(k)

    def _paint(self, k):
        r = self.rows[k]
        hid = k in self.hidden
        dragging = self._drag == k
        bg = P.select if dragging else self.bg
        for w in r.values():
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass
        r["label"].configure(fg=P.muted if hid else P.text,
                             font=(F.ui, 9, "overstrike") if hid else (F.ui, 9))
        r["eye"].configure(text=icon("hide" if hid else "view"), fg=P.muted if hid else P.brand_text)

    def _relayout(self):
        for i, k in enumerate(self.order):
            r = self.rows[k]
            r["grip"].grid(row=i, column=0, sticky="w", pady=2)
            r["label"].grid(row=i, column=1, sticky="w", padx=(0, 6), pady=2)
            r["entry"].grid(row=i, column=2, sticky="ew", pady=2)
            r["eye"].grid(row=i, column=3, sticky="e", padx=(4, 0), pady=2)
        self.reset_link.grid(row=len(self.order), column=0, columnspan=4, sticky="w", pady=(6, 2))
        self.reset_link.configure(fg=P.brand_text if self.order != S.DEFAULT_ORDER else P.muted)

    # ------------------------------------------------------------------ sıralama
    def _changed(self):
        if self.on_change:
            self.on_change()

    def move(self, k, delta=0, to=None):
        i = self.order.index(k)
        j = to if to is not None else max(0, min(len(self.order) - 1, i + delta))
        if i == j:
            return
        self.order.insert(j, self.order.pop(i))
        self._relayout()
        self._see(k)
        self._changed()

    def set_order(self, order, hidden=None):
        self.order = S.norm_order(order)
        if hidden is not None:
            self.hidden = [k for k in hidden if k in S.DEFAULT_ORDER]
        for k in self.rows:
            self._paint(k)
        self._relayout()

    def reset_order(self):
        if self.order == S.DEFAULT_ORDER:
            return
        self.order = list(S.DEFAULT_ORDER)
        self._relayout()
        self._changed()

    def toggle_hidden(self, k):
        if k in self.hidden:
            self.hidden.remove(k)
        else:
            self.hidden.append(k)
        self._paint(k)
        self._changed()

    def _menu(self, e, k):
        m = tk.Menu(self, tearoff=False)
        i, n = self.order.index(k), len(self.order)
        m.add_command(label="Yukarı taşı      Alt+↑", command=lambda: self.move(k, -1),
                      state="normal" if i > 0 else "disabled")
        m.add_command(label="Aşağı taşı       Alt+↓", command=lambda: self.move(k, 1),
                      state="normal" if i < n - 1 else "disabled")
        m.add_command(label="En başa", command=lambda: self.move(k, to=0), state="normal" if i > 0 else "disabled")
        m.add_command(label="En sona", command=lambda: self.move(k, to=n - 1),
                      state="normal" if i < n - 1 else "disabled")
        m.add_separator()
        m.add_command(label="İmzada göster" if k in self.hidden else "İmzada gizle",
                      command=lambda: self.toggle_hidden(k))
        m.tk_popup(e.x_root, e.y_root)

    # ------------------------------------------------------------------ sürükle-bırak
    def _drag_start(self, k):
        self._drag = k
        self._moved = False
        self._paint(k)

    def _drag_motion(self, e):
        k = self._drag
        if k is None:
            return
        y = e.y_root
        top, bottom = self.canvas.winfo_rooty(), self.canvas.winfo_rooty() + self.canvas.winfo_height()
        if y < top + 10:                                   # kenara gelince liste kendiliğinden kayar
            self.canvas.yview_scroll(-1, "units")
        elif y > bottom - 10:
            self.canvas.yview_scroll(1, "units")
        others = [o for o in self.order if o != k]

        def center(o):
            w = self.rows[o]["label"]
            return w.winfo_rooty() + w.winfo_height() / 2
        target = sum(1 for o in others if y > center(o))
        cur = self.order.index(k)
        if target != cur:
            self.order = others[:target] + [k] + others[target:]
            self._relayout()
            self._moved = True

    def _drag_end(self):
        k, self._drag = self._drag, None
        if k is None:
            return
        self._paint(k)
        if getattr(self, "_moved", False):
            self._changed()

    # ------------------------------------------------------------------ kaydırma
    def _sync(self, width=None):
        if width is not None:
            self.canvas.itemconfigure(self._win, width=width)
        h = self.inner.winfo_reqheight()
        self.canvas.configure(scrollregion=(0, 0, 0, h), height=h)
        need = h > self.canvas.winfo_height() + 1 and self.canvas.winfo_height() > 1
        if need and not self.sb.winfo_ismapped():
            self.sb.pack(side="right", fill="y", before=self.canvas)
        elif not need and self.sb.winfo_ismapped():
            self.sb.pack_forget()
            self.canvas.yview_moveto(0)

    def _wheel_bind(self, w):
        w.bind("<MouseWheel>", self._wheel, add="+")

    def _wheel(self, e):
        if self.sb.winfo_ismapped():
            self.canvas.yview_scroll(-1 * (e.delta // 120 or (1 if e.delta > 0 else -1)), "units")
            return "break"
        return None

    def _see(self, k):
        if not self.sb.winfo_ismapped():
            return
        self.update_idletasks()
        w = self.rows[k]["label"]
        h = max(1, self.inner.winfo_height())
        y = w.winfo_y()
        top, bot = self.canvas.yview()
        if y / h < top or (y + w.winfo_height()) / h > bot:
            self.canvas.yview_moveto(max(0.0, (y - 20) / h))
