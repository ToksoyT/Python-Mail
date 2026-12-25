"""Ortak arayüz bileşenleri."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk

from ..utils import URL_RE
from .theme import P

NAV_KEYS = {"Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "ISO_Left_Tab", "Shift_L", "Shift_R",
            "Control_L", "Control_R", "Alt_L", "Alt_R", "Left", "Right", "Home", "End", "Caps_Lock"}


class AutocompleteEntry(ttk.Entry):
    """Virgül/; ile ayrılmış alıcı listesinde son terimi adres defterinden tamamlar."""

    def __init__(self, master, suggest_fn, remote_fn=None, **kw):
        super().__init__(master, **kw)
        self.suggest_fn = suggest_fn
        # remote_fn(term, callback): şirket dizininde (GAL) arka planda arar, callback(items) ile döner
        self.remote_fn = remote_fn
        self._remote_job = None
        self.popup: tk.Toplevel | None = None
        self.listbox: tk.Listbox | None = None
        self._values: list[str] = []
        self.bind("<KeyRelease>", self._on_key, add="+")
        self.bind("<Down>", self._on_down)
        self.bind("<Up>", self._on_up)
        self.bind("<Return>", self._on_return)
        self.bind("<Tab>", self._on_tab)
        self.bind("<Escape>", lambda e: self.hide())
        self.bind("<FocusOut>", lambda e: self.after(200, self._maybe_hide), add="+")
        self.bind("<Destroy>", lambda e: self._destroy_popup(), add="+")

    # ---- yardımcılar
    def _token(self):
        text = self.get()[: self.index(tk.INSERT)]
        start = max(text.rfind(","), text.rfind(";")) + 1
        return start, text[start:].strip()

    def visible(self) -> bool:
        return bool(self.popup and self.popup.winfo_exists() and self.popup.winfo_viewable())

    def hide(self):
        if self.popup and self.popup.winfo_exists():
            self.popup.withdraw()

    def _destroy_popup(self):
        if self.popup and self.popup.winfo_exists():
            self.popup.destroy()
        self.popup = None

    def _maybe_hide(self):
        try:
            focus = self.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if focus is not self.listbox and focus is not self:
            self.hide()

    # ---- olaylar
    def _on_key(self, event):
        if event.keysym in NAV_KEYS:
            return
        _, term = self._token()
        if self._remote_job:
            self.after_cancel(self._remote_job)
            self._remote_job = None
        if len(term) < 1:
            self.hide()
            return
        items = self.suggest_fn(term)
        if items:
            self._show(items)
        else:
            self.hide()
        if self.remote_fn and len(term) >= 2:
            self._remote_job = self.after(300, lambda: self._remote(term))

    def _remote(self, term):
        self._remote_job = None

        def merge(remote_items):
            try:
                if not self.winfo_exists() or self._token()[1] != term or self.focus_get() is not self:
                    return
            except (KeyError, tk.TclError):
                return
            local = self.suggest_fn(term)
            seen = {v.lower() for _, v in local}
            seen |= {v.split("<")[-1].rstrip(">").lower() for _, v in local}
            extra = [(l, v) for l, v in remote_items
                     if v.lower() not in seen and v.split("<")[-1].rstrip(">").lower() not in seen]
            if local or extra:
                self._show(local + extra[:12])
        self.remote_fn(term, merge)

    def _on_down(self, _):
        if self.visible():
            cur = self.listbox.curselection()
            idx = min((cur[0] + 1) if cur else 0, self.listbox.size() - 1)
            self._select_index(idx)
            return "break"

    def _on_up(self, _):
        if self.visible():
            cur = self.listbox.curselection()
            idx = max((cur[0] - 1) if cur else 0, 0)
            self._select_index(idx)
            return "break"

    def _on_return(self, _):
        if self.visible():
            cur = self.listbox.curselection()
            self._choose(cur[0] if cur else 0)
            return "break"

    def _on_tab(self, _):
        if self.visible():
            cur = self.listbox.curselection()
            self._choose(cur[0] if cur else 0)
            return "break"

    def _select_index(self, idx):
        self.listbox.selection_clear(0, tk.END)
        self.listbox.selection_set(idx)
        self.listbox.activate(idx)
        self.listbox.see(idx)

    def _show(self, items):
        self._values = [v for _, v in items]
        if not self.popup or not self.popup.winfo_exists():
            self.popup = tk.Toplevel(self)
            self.popup.wm_overrideredirect(True)
            self.popup.attributes("-topmost", True)
            self.listbox = tk.Listbox(self.popup, activestyle="none", exportselection=False,
                                      font=("Segoe UI", 10), relief="solid", borderwidth=1,
                                      selectbackground=P.select, selectforeground=P.text)
            self.listbox.pack(fill="both", expand=True)
            self.listbox.bind("<Button-1>", lambda e: self._choose(self.listbox.nearest(e.y)))
            self.listbox.bind("<Motion>", lambda e: self._select_index(self.listbox.nearest(e.y)))
        self.listbox.delete(0, tk.END)
        for label, _ in items:
            self.listbox.insert(tk.END, label)
        self.listbox.configure(height=min(10, len(items)), width=max(50, max(len(l) for l, _ in items) + 2))
        x, y = self.winfo_rootx(), self.winfo_rooty() + self.winfo_height()
        self.popup.geometry(f"+{x}+{y}")
        self.popup.deiconify()
        self.popup.lift()
        self._select_index(0)

    def _choose(self, index):
        if index < 0 or index >= len(self._values):
            return
        value = self._values[index]
        start, _ = self._token()
        full, cursor = self.get(), self.index(tk.INSERT)
        head = full[:start].rstrip()
        rest = full[cursor:]
        nxt = min([p for p in (rest.find(","), rest.find(";")) if p >= 0], default=-1)
        rest = rest[nxt + 1:].strip() if nxt >= 0 else ""
        new_head = (head + " " if head else "") + value + ", "
        self.delete(0, tk.END)
        self.insert(0, new_head + rest)
        self.icursor(len(new_head))
        self.hide()
        self.focus_set()


class ScrolledText(ttk.Frame):
    """Dikey kaydırma çubuklu tk.Text; URL'ler tıklanabilir yapılabilir."""

    def __init__(self, master, **text_kw):
        super().__init__(master)
        self.text = tk.Text(self, wrap="word", relief="flat", borderwidth=0, undo=True,
                            font=("Segoe UI", 10), padx=12, pady=8, **text_kw)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.text.tag_configure("link", foreground=P.link, underline=True)
        self.text.tag_configure("quote", foreground=P.quote)
        self.text.tag_bind("link", "<Enter>", lambda e: self.text.configure(cursor="hand2"))
        self.text.tag_bind("link", "<Leave>", lambda e: self.text.configure(cursor=""))
        self.text.tag_bind("link", "<Button-1>", self._open_link)

    def set_readonly_text(self, content: str):
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", tk.END)
        t.insert("1.0", content)
        # Alıntı satırları ve bağlantılar
        for i, line in enumerate(content.split("\n"), 1):
            if line.startswith(">"):
                t.tag_add("quote", f"{i}.0", f"{i}.end")
        for m in URL_RE.finditer(content):
            t.tag_add("link", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
        t.configure(state="disabled")
        t.yview_moveto(0)

    def _open_link(self, _):
        rng = self.text.tag_prevrange("link", "current+1c")
        if rng:
            url = self.text.get(*rng).rstrip(".,;)>")
            if url.startswith("www."):
                url = "https://" + url
            webbrowser.open(url)


def center_window(win: tk.Toplevel, parent: tk.Misc, width: int, height: int):
    parent.update_idletasks()
    # küçük / ölçekli ekranlarda pencere ekrandan taşmasın (alt kısım ve düğmeler hep görünür kalsın)
    sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
    width, height = min(width, sw - 40), min(height, sh - 90)
    px, py = parent.winfo_rootx(), parent.winfo_rooty()
    pw, ph = parent.winfo_width(), parent.winfo_height()
    x = px + max(0, (pw - width) // 2)
    y = py + max(0, (ph - height) // 3)
    x = max(0, min(x, sw - width - 10))
    y = max(0, min(y, sh - height - 60))
    win.geometry(f"{width}x{height}+{x}+{y}")
