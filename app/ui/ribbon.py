"""Office tarzı şerit (ribbon) bileşenleri: başlıklı gruplar, büyük / küçük düğmeler, büyük Gönder düğmesi.

Tasarım: açık gri şerit; her grup altında soluk başlık, gruplar arasında tam boy ince çizgi.
Büyük düğme = üstte simge, altta (1-2 satır) metin. Küçük düğme = tek satır simge + metin, gruplarda üst üste dizilir.
"""
from __future__ import annotations

import tkinter as tk

from .theme import F, P, Tooltip, _mix, icon


def ribbon_bg() -> str:
    return P.nav


def _hover_bg() -> str:
    return _mix(ribbon_bg(), "#FFFFFF" if P.dark else "#000000", 0.07)


class _RibbonButton(tk.Frame):
    """Ortak davranış: üzerine gelince vurgu, basılı (toggle) görünümü, komut ya da açılır menü."""

    def __init__(self, master, command=None, menu=None, tooltip=None):
        self.bg = ribbon_bg()
        super().__init__(master, bg=self.bg, cursor="hand2", highlightthickness=1,
                         highlightbackground=self.bg, highlightcolor=self.bg)
        # yanlış konumsal argüman (ör. ipucu metni menü yerine) kurulumda hemen yakalansın
        if menu is not None and not isinstance(menu, tk.Menu):
            raise TypeError(f"menu bir tk.Menu olmalı, {type(menu).__name__} verildi")
        if command is not None and not callable(command):
            raise TypeError("command çağrılabilir olmalı")
        self.command, self.menu = command, menu
        self.on = False
        self.enabled = True
        self.hover = False
        self.parts: list[tk.Label] = []
        self._tip = tooltip

    def _wire(self):
        for w in [self] + self.parts:
            w.bind("<Enter>", lambda e: self._set_hover(True))
            w.bind("<Leave>", lambda e: self._set_hover(False))
            w.bind("<ButtonRelease-1>", self._click)
        if self._tip:
            Tooltip(self, self._tip)
        self._paint()

    def _set_hover(self, on):
        self.hover = on
        self._paint()

    def set(self, on: bool):
        if on != self.on:
            self.on = on
            self._paint()

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        self._paint()

    def _paint(self):
        if self.on:
            bg, border = P.select, P.brand_text
        elif self.hover and self.enabled:
            bg, border = _hover_bg(), _hover_bg()
        else:
            bg, border = self.bg, self.bg
        self.configure(bg=bg, highlightbackground=border, highlightcolor=border)
        for p in self.parts:
            p.configure(bg=bg)
            if not self.enabled:
                p.configure(fg=P.subtle)
            else:
                p.configure(fg=getattr(p, "color", P.text))

    def _click(self, e):
        if not self.enabled:
            return
        x, y = e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty()
        if not (0 <= x <= self.winfo_width() and 0 <= y <= self.winfo_height()):
            return
        # bölünmüş düğme (hem komut hem menü): menü kısmı menüyü, geri kalanı komutu çalıştırır
        if self.menu is not None and (self.command is None or self._on_menu_part(x, y)):
            try:
                self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
            finally:
                self.menu.grab_release()
        elif self.command:
            self.command()

    def _on_menu_part(self, x, y) -> bool:
        return True


class LargeButton(_RibbonButton):
    """Üstte büyük simge, altta metin (Outlook şeridindeki 'Dosya ekle' gibi)."""

    def __init__(self, master, text, icon_name, command=None, tooltip=None, *, menu=None, color=None):
        super().__init__(master, command, menu, tooltip)
        ic = tk.Label(self, text=icon(icon_name), font=(F.icon, 19) if F.icon else (F.ui, 16), bg=self.bg)
        ic.color = color or P.brand_text
        ic.pack(side="top", padx=10, pady=(6, 2))
        self.text_lbl = tk.Label(self, text=text + ("  ▾" if menu is not None else ""), font=(F.ui, 9),
                                 bg=self.bg, justify="center")
        self.text_lbl.color = P.text
        self.text_lbl.pack(side="top", padx=8, pady=(0, 6))
        self.parts = [ic, self.text_lbl]
        self._wire()

    def _on_menu_part(self, x, y) -> bool:
        """Bölünmüş büyük düğme: üstteki simge komutu, alttaki metin (▾) menüyü açar. Metin gizliyse alt üçte bir."""
        if self.text_lbl.winfo_manager():
            return y >= self.text_lbl.winfo_y() - 2
        return y >= self.winfo_height() * 2 // 3

    def set_compact(self, on: bool):
        if on:
            self.text_lbl.pack_forget()
        elif not self.text_lbl.winfo_manager():
            self.text_lbl.pack(side="top", padx=8, pady=(0, 6))


class SmallButton(_RibbonButton):
    """Tek satır: küçük simge + metin. Gruplarda alt alta dizilir."""

    def __init__(self, master, text, icon_name, command=None, tooltip=None, *, menu=None, color=None):
        super().__init__(master, command, menu, tooltip)
        self.ic = tk.Label(self, text=icon(icon_name), font=(F.icon, 11) if F.icon else (F.ui, 10), bg=self.bg,
                           width=2)
        self.ic.color = color or P.brand_text
        self.ic.pack(side="left", padx=(6, 2), pady=3)
        self.full_text = text
        self.text_lbl = tk.Label(self, text=text, font=(F.ui, 9), bg=self.bg, anchor="w")
        self.text_lbl.color = P.text
        self.text_lbl.pack(side="left", padx=(2, 10), pady=3)
        self.parts = [self.ic, self.text_lbl]
        self._wire()

    def set_text(self, text: str):
        self.text_lbl.configure(text=text)


class RibbonGroup(tk.Frame):
    """Şerit grubu: içerik + altta soluk başlık. content'e düğmeler eklenir."""

    def __init__(self, master, caption: str):
        super().__init__(master, bg=ribbon_bg())
        self.content = tk.Frame(self, bg=ribbon_bg())
        self.content.pack(side="top", fill="both", expand=True, padx=4)
        self.caption = tk.Label(self, text=caption, bg=ribbon_bg(), fg=P.muted, font=(F.ui, 8))
        self.caption.pack(side="bottom", pady=(0, 3))

    def column(self) -> tk.Frame:
        """Küçük düğmeleri alt alta dizmek için dikey sütun."""
        col = tk.Frame(self.content, bg=ribbon_bg())
        col.pack(side="left", fill="y", padx=2, pady=(3, 0))
        return col


def separator_color() -> str:
    return _mix(P.border, P.text, 0.30)


def ribbon_separator(master, side="left"):
    sep = tk.Frame(master, bg=separator_color(), width=1)
    sep.pack(side=side, fill="y", padx=6, pady=(6, 4))
    return sep


class SendButton(tk.Frame):
    """Alıcı alanlarının solundaki büyük Gönder düğmesi; alt şeritte gönderme seçenekleri menüsü."""

    def __init__(self, master, command, menu=None, tooltip="Gönder (Ctrl+Enter)"):
        super().__init__(master, bg=P.brand, cursor="hand2")
        self.command, self.menu, self.enabled = command, menu, True
        self.main = tk.Frame(self, bg=P.brand)
        self.main.pack(side="top", fill="both", expand=True)
        self.ic = tk.Label(self.main, text=icon("send"), bg=P.brand, fg="white",
                           font=(F.icon, 15) if F.icon else (F.ui, 14))
        self.ic.pack(side="top", pady=(9, 0))
        self.lbl = tk.Label(self.main, text="Gönder", bg=P.brand, fg="white", font=(F.semibold, 9))
        self.lbl.pack(side="top", padx=14, pady=(0, 7))
        self._main_parts = [self.main, self.ic, self.lbl]
        for w in self._main_parts:
            w.bind("<Enter>", lambda e: self._paint_main(True))
            w.bind("<Leave>", lambda e: self._paint_main(False))
            w.bind("<ButtonRelease-1>", self._click_main)
        Tooltip(self.main, tooltip)
        self.more = None
        if menu is not None:
            tk.Frame(self, bg=_mix(P.brand, "#FFFFFF", 0.25), height=1).pack(side="top", fill="x")
            self.more = tk.Label(self, text=icon("chevron"), bg=P.brand, fg="white",
                                 font=(F.icon, 7) if F.icon else (F.ui, 7), pady=1)
            self.more.pack(side="top", fill="x")
            self.more.bind("<Enter>", lambda e: self.enabled and self.more.configure(bg=P.brand_dark))
            self.more.bind("<Leave>", lambda e: self.more.configure(bg=P.brand if self.enabled else P.subtle))
            self.more.bind("<ButtonRelease-1>", self._click_more)
            Tooltip(self.more, "Gönderme seçenekleri")

    def _paint_main(self, hover):
        if not self.enabled:
            return
        bg = P.brand_dark if hover else P.brand
        for w in self._main_parts:
            w.configure(bg=bg)

    def _inside(self, w, e):
        x, y = e.x_root - w.winfo_rootx(), e.y_root - w.winfo_rooty()
        return 0 <= x <= w.winfo_width() and 0 <= y <= w.winfo_height()

    def _click_main(self, e):
        if self.enabled and self._inside(self.main, e):
            self.command()

    def _click_more(self, e):
        if self.enabled and self.menu is not None and self._inside(self.more, e):
            try:
                self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
            finally:
                self.menu.grab_release()

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        bg = P.brand if enabled else P.subtle
        self.configure(bg=bg, cursor="hand2" if enabled else "arrow")
        for w in self._main_parts + ([self.more] if self.more else []):
            w.configure(bg=bg)
