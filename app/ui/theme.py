"""Kurumsal tema: renk paleti, ttk stilleri, Fluent ikonları ve özel bileşenler."""
from __future__ import annotations

import re
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from types import SimpleNamespace

LIGHT = dict(
    bg="#F5F5F5", surface="#FFFFFF", nav="#F0F0F0", border="#E0E0E0", border_strong="#C7C7C7",
    hover="#F2F2F2", nav_hover="#E6E6E6", text="#242424", muted="#616161", subtle="#8A8A8A", danger="#C4314B",
    warn_bg="#FFF4CE", warn_fg="#835B00", success="#107C10", flag_bg="#FFF8E5", pin_bg="#F3F9FF",
    line="#EDEDED", scroll="#D6D6D6", scroll_active="#B0B0B0", zebra="#FAFAFA", link="#0563C1",
    quote="#555555", tip_bg="#323130", danger_bg="#FDE7E9", danger_fg="#A4262C", lock_bg="#F3EEFB",
    lock_fg="#5C2E91", fav_fg="#986F0B", ext_fg="#5C2E91", header_sub="#D6E6F7", toast_bg="#FFFFFF",
    success_bg="#DFF6DD", success_fg="#0E700E", card="#FFFFFF", shadow="#D0D0D0",
)
DARK = dict(
    bg="#1B1B1B", surface="#242424", nav="#1E1E1E", border="#3A3A3A", border_strong="#555555",
    hover="#2E2E2E", nav_hover="#2C2C2C", text="#F0F0F0", muted="#B5B5B5", subtle="#8F8F8F", danger="#F1707B",
    warn_bg="#3D3417", warn_fg="#F2D27A", success="#6CCB5F", flag_bg="#33301F", pin_bg="#1F2A36",
    line="#303030", scroll="#4A4A4A", scroll_active="#6A6A6A", zebra="#2A2A2A", link="#6CB8F6",
    quote="#A0A0A0", tip_bg="#3C3C3C", danger_bg="#442726", danger_fg="#F1A7AD", lock_bg="#2E2640",
    lock_fg="#C9B4F0", fav_fg="#E9C46A", ext_fg="#C9A5F0", header_sub="#C9DDF2", toast_bg="#2B2B2B",
    success_bg="#1F3A1E", success_fg="#9AD88F", card="#2B2B2B", shadow="#111111",
)
P = SimpleNamespace(brand="#0F6CBD", brand_dark="#0C5A9E", brand_darker="#0A3F6F", brand_light="#EBF3FC",
                    select="#CFE4FA", info_bg="#EBF3FC", drop="#DCEBFA", brand_text="#0F6CBD", dark=False,
                    **LIGHT)

# Sınıflandırma çipleri: (açık tema bg, fg), (koyu tema bg, fg)
_CHIPS = {"Şirket İçi": (("#E6F4EA", "#1E5631"), ("#1E3A26", "#9BD8AE")),
          "Gizli": (("#FDE7D9", "#8A3B00"), ("#45301F", "#F5B98A")),
          "Çok Gizli": (("#FADBD8", "#7B1113"), ("#4A2424", "#F4A3A6")),
          "Genel": (("#EEF2F7", "#33475B"), ("#2C3440", "#B8C7D9"))}


def chip_colors(name: str) -> tuple[str, str]:
    pair = _CHIPS.get(name)
    if not pair:
        return (P.nav, P.muted)
    return pair[1] if P.dark else pair[0]
F = SimpleNamespace(ui="Segoe UI", semibold="Segoe UI Semibold", light="Segoe UI Light", icon=None)

ICONS = {
    "add": 0xE710, "delete": 0xE74D, "mail": 0xE715, "send": 0xE724, "settings": 0xE713, "sync": 0xE895,
    "search": 0xE721, "attach": 0xE723, "flag": 0xE7C1, "forward": 0xE72A, "reply": 0xE97A,
    "reply_all": 0xE8C2, "read": 0xE8C3, "people": 0xE716, "contact": 0xE77B, "folder": 0xE8B7,
    "edit": 0xE70F, "important": 0xE8C9, "save": 0xE74E, "cancel": 0xE711, "lock": 0xE72E,
    "move": 0xE8DE, "archive": 0xE7B8, "signout": 0xF3B1, "shield": 0xEA18, "warning": 0xE7BA,
    "info": 0xE946, "help": 0xE897, "page": 0xE7C3, "junk": 0xE733, "refresh": 0xE72C, "filter": 0xE71C, "sort": 0xE8CB,
    "more": 0xE712, "globe": 0xE774, "org": 0xE821, "signature": 0xEE56, "drafts": 0xE70B,
    "sent": 0xE725, "accept": 0xE8FB, "group": 0xE902, "import": 0xE8B5, "export": 0xEDE1,
    "star": 0xE734, "star_fill": 0xE735, "building": 0xEC08, "nav": 0xE700, "history": 0xE81C,
    "server": 0xE968, "download": 0xE896, "open": 0xE8A7, "chevron": 0xE70D, "chevron_right": 0xE76C, "add_friend": 0xE8FA,
    "view": 0xE890, "hide": 0xED1A, "key": 0xE8D7, "inbox": 0xE715, "trash": 0xE74D, "unread": 0xE715,
    "circle": 0xEA3B, "pin": 0xE718, "pinned": 0xE840, "clock": 0xE823, "moon": 0xE708, "sun": 0xE706,
    "rules": 0xE71C, "template": 0xE8A5, "bell": 0xEA8F, "outbox": 0xE8BD, "plane": 0xE709,
    "keyboard": 0xE765, "print": 0xE749, "command": 0xE756, "flash": 0xE945, "calendar": 0xE787,
    "undo": 0xE7A7, "check": 0xE73E, "close": 0xE8BB, "focus": 0xE7B3, "phone": 0xE717, "cellphone": 0xE8EA,
    "zoom_in": 0xE8A3, "zoom_out": 0xE71F, "fit": 0xE9A6, "back": 0xE72B, "chevron_left": 0xE76B,
    "photo": 0xEB9F, "pdf": 0xEA90, "bold": 0xE8DD, "italic": 0xE8DB, "underline": 0xE8DC, "link": 0xE71B,
    "color": 0xE790, "code": 0xE943, "preview": 0xE8A1, "text_doc": 0xE8A5,
    "chat": 0xE8BD, "tag": 0xE8EC, "conversation": 0xE8F2, "table": 0xE80A, "slides": 0xE7F4,
    "stopwatch": 0xE916, "gripper": 0xE76F, "chevron_up": 0xE70E, "power": 0xE7E8, "copy": 0xE8C8, "database": 0xE8F1, "switch": 0xE8AB,
}
FALLBACK = {"add": "+", "delete": "✖", "mail": "✉", "send": "➤", "settings": "⚙", "sync": "⟳", "search": "⌕",
            "attach": "⧉", "flag": "⚑", "forward": "➜", "reply": "↩", "reply_all": "↩", "read": "✉",
            "people": "☷", "folder": "▣", "archive": "▣", "junk": "⊘", "warning": "⚠", "info": "ℹ", "help": "?",
            "important": "!", "chevron": "▾", "chevron_right": "▸", "more": "⋯", "star": "☆", "star_fill": "★", "circle": "●",
            "pin": "📌", "pinned": "📌", "clock": "⏰", "moon": "☾", "sun": "☀", "bell": "🔔", "close": "✕", "phone": "☎", "cellphone": "☎",
            "check": "✓", "undo": "↶", "zoom_in": "+", "zoom_out": "−", "fit": "⤢", "back": "←",
            "chevron_left": "◂", "photo": "▣", "pdf": "▤", "bold": "B", "italic": "I", "underline": "U",
            "link": "⛓", "color": "◐", "code": "</>", "preview": "◉", "text_doc": "≡", "chat": "☰", "tag": "◆",
            "conversation": "☰", "table": "▦", "slides": "▭", "stopwatch": "⏱",
            "gripper": "≡", "chevron_up": "▴", "view": "◉", "hide": "◌"}


def icon(name: str) -> str:
    if F.icon and name in ICONS:
        return chr(ICONS[name])
    return FALLBACK.get(name, "•")


def _mix(c1: str, c2: str, t: float) -> str:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(a, b))


def asset_path(name: str):
    """assets/ altındaki dosya: exe'de paketin içinden (_MEIPASS), kaynak koddan çalışırken proje/assets."""
    import sys
    from pathlib import Path
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent))
    p = base / "assets" / name
    return p if p.is_file() else None


def app_icon_path():
    return asset_path("app.ico")


def _set_app_icon(root: tk.Misc):
    p = app_icon_path()
    if p is not None:
        try:
            root.iconbitmap(default=str(p))     # default=: sonradan açılan tüm pencereler de bu simgeyi alır
        except tk.TclError:
            pass


def apply_theme(root: tk.Misc, brand: str | None = None, mode: str | None = None) -> ttk.Style:
    _set_app_icon(root)
    fams = set(tkfont.families(root))
    F.icon = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), None)
    from .menu_icons import install as _install_menu_icons
    _install_menu_icons()
    from .modern_menu import install as _install_modern_menu
    _install_modern_menu()
    if "Segoe UI" not in fams:
        F.ui = F.semibold = F.light = "TkDefaultFont"
    elif "Segoe UI Semibold" not in fams:
        F.semibold = "Segoe UI"
    if mode in ("light", "dark"):
        P.dark = mode == "dark"
        for k, v in (DARK if P.dark else LIGHT).items():
            setattr(P, k, v)
    if brand and len(brand) == 7 and brand.startswith("#"):
        P.brand = brand.upper()
    P.brand_dark = _mix(P.brand, "#000000", 0.16)
    P.brand_darker = _mix(P.brand, "#000000", 0.38)
    if P.dark:
        P.brand_light = _mix(P.brand, P.surface, 0.80)
        P.select = _mix(P.brand, P.surface, 0.62)
        P.drop = _mix(P.brand, P.surface, 0.45)
        P.info_bg = _mix(P.brand, P.surface, 0.78)
        P.brand_text = _mix(P.brand, "#FFFFFF", 0.45)     # koyu zeminde okunur marka rengi
    else:
        P.brand_light = _mix(P.brand, "#FFFFFF", 0.92)
        P.select = _mix(P.brand, "#FFFFFF", 0.80)
        P.drop = _mix(P.brand, "#FFFFFF", 0.85)
        P.info_bg = P.brand_light
        P.brand_text = P.brand

    base = (F.ui, 10)
    small = (F.ui, 9)
    style = ttk.Style(root)
    style.theme_use("clam")
    root.option_add("*Font", base)
    root.option_add("*TCombobox*Listbox.font", base)
    root.option_add("*TCombobox*Listbox.selectBackground", P.select)
    root.option_add("*TCombobox*Listbox.selectForeground", P.text)
    root.option_add("*Menu.font", base)
    root.option_add("*Menu.activeBackground", P.select)
    root.option_add("*Menu.activeForeground", P.text)
    root.option_add("*Menu.background", P.surface)
    root.option_add("*Menu.relief", "flat")
    root.option_add("*Listbox.relief", "flat")
    root.option_add("*Listbox.highlightThickness", 1)
    root.option_add("*Listbox.highlightColor", P.border)
    root.option_add("*Listbox.highlightBackground", P.border)
    root.option_add("*Listbox.selectBackground", P.select)
    root.option_add("*Listbox.selectForeground", P.text)
    root.option_add("*Text.highlightThickness", 0)
    root.option_add("*Text.background", P.surface)
    root.option_add("*Text.foreground", P.text)
    root.option_add("*Text.insertBackground", P.text)
    root.option_add("*Text.selectBackground", P.select)
    root.option_add("*Text.selectForeground", P.text)
    root.option_add("*Listbox.background", P.surface)
    root.option_add("*Listbox.foreground", P.text)
    root.option_add("*Menu.foreground", P.text)
    root.option_add("*Entry.background", P.surface)
    root.option_add("*Entry.foreground", P.text)
    root.option_add("*Entry.insertBackground", P.text)
    root.option_add("*Toplevel.background", P.surface)
    root.option_add("*Checkbutton.background", P.surface)
    root.option_add("*Checkbutton.foreground", P.text)
    root.option_add("*Checkbutton.selectColor", P.surface)
    root.option_add("*Checkbutton.activeBackground", P.surface)
    root.option_add("*Checkbutton.activeForeground", P.text)
    try:
        root.configure(bg=P.surface)
    except tk.TclError:
        pass

    style.configure(".", background=P.surface, foreground=P.text, font=base, bordercolor=P.border,
                    focuscolor=P.brand, troughcolor=P.bg, selectbackground=P.select, selectforeground=P.text,
                    lightcolor=P.surface, darkcolor=P.border, insertcolor=P.text)
    style.configure("TFrame", background=P.surface)
    style.configure("Nav.TFrame", background=P.nav)
    style.configure("Bg.TFrame", background=P.bg)
    style.configure("TLabel", background=P.surface, foreground=P.text)
    style.configure("Nav.TLabel", background=P.nav)
    style.configure("Muted.TLabel", foreground=P.muted, font=small)
    style.configure("Small.TLabel", font=small)
    style.configure("Title.TLabel", font=(F.semibold, 16))
    style.configure("Subject.TLabel", font=(F.semibold, 16))
    style.configure("Section.TLabel", font=(F.semibold, 11))
    style.configure("From.TLabel", font=(F.semibold, 10))
    style.configure("Placeholder.TLabel", foreground=P.subtle, font=(F.ui, 12))
    style.configure("Status.TLabel", background=P.nav, foreground=P.muted, font=small)
    style.configure("Error.TLabel", foreground=P.danger, font=small)

    style.configure("TButton", background=P.surface, foreground=P.text, bordercolor=P.border_strong,
                    lightcolor=P.surface, darkcolor=P.surface, padding=(14, 5), relief="flat", focusthickness=0)
    style.map("TButton", background=[("disabled", P.surface), ("pressed", P.select), ("active", P.hover)],
              foreground=[("disabled", P.subtle)], bordercolor=[("focus", P.brand)])
    style.configure("Primary.TButton", background=P.brand, foreground="white", bordercolor=P.brand,
                    lightcolor=P.brand, darkcolor=P.brand, font=(F.semibold, 10), padding=(16, 6))
    style.map("Primary.TButton", background=[("disabled", P.border), ("pressed", P.brand_darker),
                                              ("active", P.brand_dark)],
              lightcolor=[("active", P.brand_dark)], darkcolor=[("active", P.brand_dark)],
              bordercolor=[("active", P.brand_dark)])
    style.configure("Tool.TButton", padding=(10, 4))

    for w in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(w, fieldbackground=P.surface, bordercolor=P.border_strong, lightcolor=P.surface,
                        darkcolor=P.surface, padding=(7, 5), arrowcolor=P.muted, background=P.surface)
        style.map(w, bordercolor=[("focus", P.brand)], lightcolor=[("focus", P.brand)],
                  fieldbackground=[("readonly", P.surface), ("disabled", P.bg)])
    style.configure("Flat.TEntry", bordercolor=P.surface, lightcolor=P.surface, darkcolor=P.surface, padding=(4, 6))
    style.map("Flat.TEntry", bordercolor=[("focus", P.surface)], lightcolor=[("focus", P.surface)])

    for w in ("TCheckbutton", "TRadiobutton"):
        style.configure(w, background=P.surface, indicatorbackground=P.surface, indicatorforeground="white",
                        indicatormargin=(0, 0, 6, 0), upperbordercolor=P.border_strong, lowerbordercolor=P.border_strong)
        style.map(w, indicatorbackground=[("selected", P.brand), ("active", P.hover)],
                  background=[("active", P.surface)])
    style.configure("Nav.TCheckbutton", background=P.nav)
    style.map("Nav.TCheckbutton", background=[("active", P.nav)],
              indicatorbackground=[("selected", P.brand), ("active", P.hover)])

    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Treeview", background=P.surface, fieldbackground=P.surface, foreground=P.text,
                    rowheight=32, borderwidth=0, relief="flat", font=base)
    style.map("Treeview", background=[("selected", P.select)], foreground=[("selected", P.text)])
    style.configure("Treeview.Heading", background=P.surface, foreground=P.muted, font=(F.semibold, 9),
                    relief="flat", borderwidth=0, padding=(8, 6), bordercolor=P.border, lightcolor=P.surface,
                    darkcolor=P.border)
    style.map("Treeview.Heading", background=[("active", P.hover)])
    style.configure("Nav.Treeview", background=P.nav, fieldbackground=P.nav, rowheight=34, font=base)
    style.map("Nav.Treeview", background=[("selected", P.select)], foreground=[("selected", P.text)])

    style.configure("TNotebook", background=P.surface, bordercolor=P.border, tabmargins=(0, 0, 0, 0))
    style.configure("TNotebook.Tab", background=P.surface, foreground=P.muted, padding=(16, 8), bordercolor=P.surface,
                    lightcolor=P.surface, font=(F.ui, 10))
    style.map("TNotebook.Tab", foreground=[("selected", P.brand)], background=[("selected", P.surface)],
              lightcolor=[("selected", P.brand)], font=[("selected", (F.semibold, 10))])

    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", gripcount=0, background=P.scroll, troughcolor=P.surface,
                        bordercolor=P.surface, lightcolor=P.scroll, darkcolor=P.scroll, arrowcolor=P.subtle,
                        arrowsize=10, relief="flat")
        style.map(f"{orient}.TScrollbar", background=[("active", P.scroll_active)])
    style.configure("TPanedwindow", background=P.border)
    style.configure("Sash", sashthickness=1, gripcount=0, background=P.border)
    style.configure("TProgressbar", background=P.brand, troughcolor=P.brand_light, bordercolor=P.brand_light,
                    lightcolor=P.brand, darkcolor=P.brand, thickness=3)
    style.configure("TSeparator", background=P.border)
    style.configure("TMenubutton", background=P.surface, bordercolor=P.border_strong, arrowcolor=P.muted,
                    padding=(10, 5), relief="flat")
    style.map("TMenubutton", background=[("active", P.hover)])
    style.configure("TLabelframe", background=P.surface, bordercolor=P.border)
    style.configure("TLabelframe.Label", background=P.surface, foreground=P.muted, font=(F.semibold, 9))
    style.configure("TCombobox", foreground=P.text, selectbackground=P.surface, selectforeground=P.text)
    style.map("TCombobox", fieldbackground=[("readonly", P.surface)], foreground=[("readonly", P.text)],
              selectbackground=[("readonly", P.surface)], selectforeground=[("readonly", P.text)])
    root.option_add("*TCombobox*Listbox.background", P.surface)
    root.option_add("*TCombobox*Listbox.foreground", P.text)
    style.configure("TSpinbox", foreground=P.text)
    return style


def style_toplevel(win: tk.Toplevel):
    win.configure(bg=P.surface)


# =============================================================== bileşenler
class IconButton(tk.Frame):
    """Düz (flat) simge + metin düğmesi. variant: ghost | primary | header | subtle"""

    def __init__(self, master, text="", icon_name=None, command=None, variant="ghost", menu=None,
                 tooltip=None, icon_size=12, font=None, padx=10, pady=5, bg=None):
        self.variant = variant
        self.colors = self._colors(variant, bg or _bg_of(master))
        super().__init__(master, bg=self.colors[0], cursor="hand2")
        self.command, self.menu, self.enabled = command, menu, True
        self.parts = []
        if icon_name:
            lbl = tk.Label(self, text=icon(icon_name), bg=self.colors[0], fg=self.colors[2],
                           font=(F.icon, icon_size) if F.icon else (F.ui, icon_size))
            lbl.pack(side="left", padx=(padx, 0 if text else padx), pady=pady)
            lbl.kind = "icon"
            self.parts.append(lbl)
        if text:
            lbl = tk.Label(self, text=text, bg=self.colors[0], fg=self.colors[3],
                           font=font or ((F.semibold, 10) if variant == "primary" else (F.ui, 10)))
            lbl.pack(side="left", padx=(6 if icon_name else padx, padx), pady=pady)
            lbl.kind = "text"
            self.parts.append(lbl)
        if menu is not None:
            lbl = tk.Label(self, text=icon("chevron"), bg=self.colors[0], fg=self.colors[2],
                           font=(F.icon, 7) if F.icon else (F.ui, 8))
            lbl.pack(side="left", padx=(0, padx))
            lbl.kind = "icon"
            self.parts.append(lbl)
            self._chevron = lbl
        for w in [self] + self.parts:
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
            w.bind("<ButtonRelease-1>", self._click)
        if tooltip:
            Tooltip(self, tooltip)

    @staticmethod
    def _colors(variant, parent_bg):
        # (normal_bg, hover_bg, icon_fg, text_fg)
        if variant == "primary":
            return P.brand, P.brand_dark, "white", "white"
        if variant == "header":
            return P.brand, P.brand_dark, "white", "white"
        hover = P.hover if parent_bg == P.surface else _mix(parent_bg, "#FFFFFF" if P.dark else "#000000", 0.06)
        if variant == "subtle":
            return parent_bg, hover, P.muted, P.text
        return parent_bg, hover, P.brand_text, P.text

    def _paint(self, bg):
        self.configure(bg=bg)
        for p in self.parts:
            p.configure(bg=bg)

    def _enter(self, _):
        if self.enabled:
            self._paint(self.colors[1])

    def _leave(self, _):
        self._paint(self.colors[0])

    def _click(self, event):
        if not self.enabled:
            return
        x, y = event.x_root - self.winfo_rootx(), event.y_root - self.winfo_rooty()
        if not (0 <= x <= self.winfo_width() and 0 <= y <= self.winfo_height()):
            return
        # bölünmüş düğme (hem komut hem menü): ok kısmı menüyü, geri kalanı komutu çalıştırır
        split = self.menu is not None and self.command is not None
        on_chevron = split and x >= self._chevron.winfo_x() - 4
        if self.menu is not None and (not split or on_chevron):
            self.menu.tk_popup(self.winfo_rootx(), self.winfo_rooty() + self.winfo_height())
            self.menu.grab_release()
        elif self.command:
            self.command()

    def set_enabled(self, enabled: bool):
        self.enabled = enabled
        for p in self.parts:
            if p.kind == "icon":
                p.configure(fg=self.colors[2] if enabled else P.border_strong)
            else:
                p.configure(fg=self.colors[3] if enabled else P.subtle)
        self.configure(cursor="hand2" if enabled else "")

    def set_text(self, text):
        for p in self.parts:
            if p.kind == "text":
                p.configure(text=text)
                break


def _bg_of(widget) -> str:
    try:
        return widget.cget("bg")
    except tk.TclError:
        try:
            return ttk.Style().lookup(widget.cget("style") or widget.winfo_class(), "background") or P.surface
        except tk.TclError:
            return P.surface


class Avatar(tk.Canvas):
    PALETTE = ["#0F6CBD", "#8764B8", "#038387", "#CA5010", "#4F6BED", "#498205", "#C239B3", "#986F0B",
               "#D13438", "#005B70"]

    def __init__(self, master, size=36, text="?", key="", bg=None):
        super().__init__(master, width=size, height=size, highlightthickness=0, bd=0, bg=bg or _bg_of(master))
        self.size = size
        self.set(text, key)

    def set(self, name: str, key: str = ""):
        self.delete("all")
        s = self.size
        color = self.PALETTE[sum(map(ord, key or name or "?")) % len(self.PALETTE)]
        self.create_oval(1, 1, s - 1, s - 1, fill=color, outline=color)
        self.create_text(s / 2, s / 2, text=email_initials(key) or initials(name), fill="white",
                         font=(F.semibold, max(8, int(s * 0.33))))


_TR_UPPER = str.maketrans("iı", "İI")


def _upper_tr(s: str) -> str:
    return s.translate(_TR_UPPER).upper()


def initials(name: str) -> str:
    parts = [p for p in (name or "").replace(".", " ").replace("_", " ").split() if p[:1].isalpha()]
    if not parts:
        return _upper_tr((name or "?")[:1])
    return _upper_tr(parts[0][0] + (parts[-1][0] if len(parts) > 1 else ""))


def email_initials(addr: str) -> str:
    """isim.soyisim@alan.com -> "İS". Adresin yerel kısmı en az iki ad parçası içermiyorsa "" (ada dönülür)."""
    if not addr or "@" not in addr:
        return ""
    local = addr.strip().split("@", 1)[0]
    parts = [p for p in re.split(r"[._\-+]+", local) if p[:1].isalpha()]
    if len(parts) < 2:
        return ""
    return _upper_tr(parts[0][0] + parts[-1][0])


def avatar_color(key: str) -> str:
    return Avatar.PALETTE[sum(map(ord, key or "?")) % len(Avatar.PALETTE)]


class SearchBox(tk.Frame):
    def __init__(self, master, placeholder="Ara", width=40, on_change=None, bg=None):
        bg = bg or P.surface
        super().__init__(master, bg=bg, highlightthickness=1, highlightbackground=P.border,
                         highlightcolor=P.brand)
        self.var = tk.StringVar()
        self.placeholder = placeholder
        tk.Label(self, text=icon("search"), bg=bg, fg=P.brand_text,
                 font=(F.icon, 11) if F.icon else (F.ui, 11)).pack(side="left", padx=(10, 4))
        self.entry = tk.Entry(self, textvariable=self.var, relief="flat", bd=0, width=width, bg=bg, fg=P.text,
                              font=(F.ui, 10), insertbackground=P.text)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(2, 4))
        self.clear_btn = tk.Label(self, text=icon("cancel"), bg=bg, fg=P.muted, cursor="hand2",
                                  font=(F.icon, 8) if F.icon else (F.ui, 9))
        self.clear_btn.bind("<Button-1>", lambda e: self.clear())
        self._ph = False
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<FocusOut>", self._focus_out)
        self.entry.bind("<Escape>", lambda e: self.clear())
        self._show_placeholder()
        if on_change:
            self.var.trace_add("write", lambda *_: (None if self._ph else on_change(self.get())))
        self.var.trace_add("write", lambda *_: self._toggle_clear())

    def get(self) -> str:
        return "" if self._ph else self.var.get().strip()

    def clear(self):
        if not self._ph:
            self.var.set("")
        self.entry.focus_set()

    def set(self, text: str):
        """Program içinden arama metni yazar (yer tutucu durumunu doğru yönetir)."""
        if not text:
            if not self._ph:
                self.var.set("")
                if self.focus_get() is not self.entry:
                    self._show_placeholder()
            return
        if self._ph:
            self._ph = False
            self.entry.configure(fg=P.text)
        self.var.set(text)

    def _toggle_clear(self):
        if self.var.get() and not self._ph:
            self.clear_btn.pack(side="right", padx=8)
        else:
            self.clear_btn.pack_forget()

    def _show_placeholder(self):
        if not self.var.get():
            self._ph = True
            self.entry.configure(fg=P.subtle)
            self.var.set(self.placeholder)

    def _focus_in(self, _):
        if self._ph:
            self._ph = False
            self.var.set("")
            self.entry.configure(fg=P.text)

    def _focus_out(self, _):
        if not self.var.get():
            self._show_placeholder()

    def focus_set(self):
        self.entry.focus_set()


class Banner(tk.Frame):
    @staticmethod
    def style(kind):
        return {"warning": (P.warn_bg, P.warn_fg, "warning"),
                "info": (P.info_bg, P.brand_text if P.dark else P.brand_darker, "info"),
                "danger": (P.danger_bg, P.danger_fg, "shield"),
                "lock": (P.lock_bg, P.lock_fg, "lock"),
                "success": (P.success_bg, P.success_fg, "accept"),
                "follow": (P.flag_bg, P.danger_fg, "flag"),
                "await": (P.info_bg, P.brand_text if P.dark else P.brand_darker, "stopwatch")}[kind]

    def __init__(self, master, text, kind="warning", action=None):
        bg, fg, ic = self.style(kind)
        super().__init__(master, bg=bg)
        tk.Label(self, text=icon(ic), bg=bg, fg=fg, font=(F.icon, 11) if F.icon else (F.ui, 11)).pack(
            side="left", padx=(14, 8), pady=7)
        if action:   # (etiket, komut) — ör. "Kapat"
            a = tk.Label(self, text=action[0], bg=bg, fg=fg, font=(F.semibold, 9), cursor="hand2")
            a.pack(side="right", padx=14)
            a.bind("<Button-1>", lambda e: action[1]())
        lbl = tk.Label(self, text=text, bg=bg, fg=fg, font=(F.ui, 9), anchor="w", justify="left", wraplength=600)
        lbl.pack(side="left", fill="x", expand=True, pady=7, padx=(0, 12))
        self.bind("<Configure>", lambda e: lbl.configure(wraplength=max(150, e.width - 60)))


class LinkLabel(tk.Label):
    def __init__(self, master, text, command, bg=None, font=None, fg=None):
        super().__init__(master, text=text, fg=fg or P.brand_text, bg=bg or _bg_of(master), cursor="hand2",
                         font=font or (F.ui, 9))
        self._font = font or (F.ui, 9)
        self.bind("<Button-1>", lambda e: command())
        self.bind("<Enter>", lambda e: self.configure(font=(*self._font[:2], "underline")))
        self.bind("<Leave>", lambda e: self.configure(font=self._font))


class Tooltip:
    def __init__(self, widget, text):
        self.widget, self.text, self.tip, self.job = widget, text, None, None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _):
        self._cancel()
        self.job = self.widget.after(600, self._show)

    def _cancel(self):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None

    def _show(self):
        if self.tip or not self.widget.winfo_exists():
            return
        x = self.widget.winfo_rootx() + 4
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, bg=P.tip_bg, fg="white", font=(F.ui, 9), padx=8, pady=4).pack()

    def _hide(self, _=None):
        self._cancel()
        if self.tip:
            self.tip.destroy()
            self.tip = None


def hline(master, color=None, **pack):
    f = tk.Frame(master, height=1, bg=color or P.border)
    f.pack(fill="x", **pack)
    return f


def vline(master, color=None, **pack):
    f = tk.Frame(master, width=1, bg=color or P.border)
    f.pack(side="left", fill="y", **pack)
    return f
