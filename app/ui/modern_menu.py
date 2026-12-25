"""Modern açılır menüler (sağ tık ve düğme menüleri).

Windows'un eski görünümlü yerel menüsü yerine Fluent tarzı kart çizilir: yuvarlak köşe (Windows 11), gölge,
geniş satırlar, solda simge sütunu, sağda kısayol ve alt menü oku, üzerine gelince marka renginde vurgu ve
sol kenar çizgisi, açılışta kısa kayma + belirme animasyonu.

Kurulum (`install`) tk.Menu.tk_popup'u değiştirir: mevcut menü kodları (add_command, add_cascade,
add_checkbutton, add_radiobutton, postcommand, accelerator, state, image) aynen çalışır; tk.Menu yalnızca
veri modeli olarak kullanılır, komutlar menu.invoke(i) ile çağrılır.

Klavye: ↑ ↓ gezinme, Enter/Boşluk seç, → alt menü, ← / Esc geri, Home/End. Dışarı tıklayınca kapanır.
"""
from __future__ import annotations

import sys
import time
import tkinter as tk
import tkinter.font as tkfont

from .theme import F, ICONS, P, _mix

_native_popup = tk.Menu.tk_popup
_installed = False
_session = None          # açık menü oturumu (aynı anda tek)


def install():
    global _installed
    if _installed:
        return
    _installed = True

    def tk_popup(self, x, y, entry=""):
        open_menu(self, int(x), int(y))
    tk.Menu.tk_popup = tk_popup


def open_menu(menu: tk.Menu, x: int, y: int):
    global _session
    if _session is not None:
        _session.close_all()
    try:
        _session = _Session(menu, x, y)
    except Exception:  # noqa: BLE001 — beklenmedik durumda yerel menüye dön
        import logging
        logging.getLogger(__name__).exception("Modern menü açılamadı")
        _session = None
        _native_popup(menu, x, y)


def is_open() -> bool:
    return _session is not None and bool(_session.stack)


# ================================================================ yardımcılar
def _scale(w) -> float:
    try:
        return max(1.0, w.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        return 1.0


def _work_area_at(w, x, y):
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class MONITORINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                            ("dwFlags", wintypes.DWORD)]
            mon = ctypes.windll.user32.MonitorFromPoint(wintypes.POINT(x, y), 2)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if ctypes.windll.user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
                r = mi.rcWork
                return r.left, r.top, r.right, r.bottom
        except Exception:  # noqa: BLE001
            pass
    return 0, 0, w.winfo_screenwidth(), w.winfo_screenheight()


def _win11_style(win: tk.Toplevel, border: str):
    """Windows 11: yuvarlak köşe + sistem gölgesi + ince kenarlık rengi (eski sürümlerde sessizce yok sayılır)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        pref = ctypes.c_int(2)                                   # DWMWCP_ROUND
        ok = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4) == 0
        r, g, b = (int(border[i:i + 2], 16) for i in (1, 3, 5))
        color = ctypes.c_uint(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(color), 4)
        return ok
    except Exception:  # noqa: BLE001
        return False


def _var_value(menu, name):
    try:
        return str(menu.tk.call("set", name))
    except tk.TclError:
        return None


def _icon_name_for_image(image: str):
    """menu_icons'un ürettiği simge resmi -> Fluent glif adı (glif yazı tipiyle net çizilir)."""
    from .menu_icons import IMAGE_ICON
    return IMAGE_ICON.get(image, False)


class _Item:
    __slots__ = ("index", "kind", "label", "accel", "enabled", "icon", "image", "swatch", "checked", "submenu",
                 "y", "h")

    def __init__(self):
        self.index, self.kind, self.label, self.accel, self.enabled = -1, "command", "", "", False
        self.icon, self.image, self.swatch, self.checked, self.submenu = None, "", "", None, None
        self.y = self.h = 0


def _read_items(menu: tk.Menu) -> list:
    pc = menu.cget("postcommand")
    if pc:
        menu.tk.call(pc)
    end = menu.index("end")
    items = []
    if end is None:
        return items
    for i in range(end + 1):
        kind = menu.type(i)
        if kind == "tearoff":
            continue
        it = _Item()
        it.index, it.kind = i, kind
        if kind == "separator":
            items.append(it)
            continue

        def get(opt):
            try:
                return menu.entrycget(i, opt)
            except tk.TclError:
                return ""
        it.label = str(get("label"))
        it.accel = str(get("accelerator"))
        it.enabled = str(get("state")) != "disabled"
        img = str(get("image"))
        name = _icon_name_for_image(img) if img else None
        it.icon = name if name else None
        it.image = img if (img and name is False) else ""
        bg = str(get("background"))
        it.swatch = bg if (bg and not it.label.strip()) else ""
        it.checked = None
        if kind == "checkbutton":
            v = str(get("variable"))
            it.checked = bool(v) and _var_value(menu, v) == str(get("onvalue"))
        elif kind == "radiobutton":
            v = str(get("variable"))
            it.checked = bool(v) and _var_value(menu, v) == str(get("value"))
        it.submenu = None
        if kind == "cascade":
            sub = str(get("menu"))
            try:
                it.submenu = menu.nametowidget(sub) if sub else None
            except KeyError:
                it.submenu = None
        items.append(it)
    # art arda / baştaki / sondaki ayırıcıları at
    clean = []
    for it in items:
        if it.kind == "separator" and (not clean or clean[-1].kind == "separator"):
            continue
        clean.append(it)
    while clean and clean[-1].kind == "separator":
        clean.pop()
    return clean


# ================================================================ oturum
class _Session:
    """Bir kök menü ve açık alt menüleri; fare yakalama (grab), klavye ve kapanış burada yönetilir."""

    def __init__(self, menu, x, y):
        self.owner = menu
        self.prev_focus = menu.focus_get()
        self.prev_grab = menu.grab_current()
        self.stack: list[_MenuWindow] = []
        self.closed = False
        root = _MenuWindow(self, menu, None, x, y)
        self.stack.append(root)
        root.win.grab_set()
        root.win.focus_force()
        root.win.bind("<FocusOut>", lambda e: root.win.after(80, self._check_focus), add="+")

    def _check_focus(self):
        if self.closed:
            return
        try:
            f = self.stack[0].win.focus_get()
        except (tk.TclError, KeyError, IndexError):
            f = None
        if f is None:                      # başka bir uygulamaya geçildi
            self.close_all()

    def window_at(self, x, y):
        for mw in reversed(self.stack):
            if mw.contains(x, y):
                return mw
        return None

    def close_from(self, level: int):
        while len(self.stack) > level:
            self.stack.pop().destroy()

    def close_all(self, restore=True):
        global _session
        if self.closed:
            return
        self.closed = True
        try:
            self.stack[0].win.grab_release()
        except (tk.TclError, IndexError):
            pass
        self.close_from(0)
        if _session is self:
            _session = None
        if restore:
            try:
                if self.prev_grab is not None and self.prev_grab.winfo_exists():
                    self.prev_grab.grab_set()
            except tk.TclError:
                pass
            try:
                if self.prev_focus is not None and self.prev_focus.winfo_exists():
                    self.prev_focus.focus_set()
            except tk.TclError:
                pass

    def invoke(self, mw, it):
        menu = mw.menu
        self.close_all()
        try:
            menu.invoke(it.index)
        except tk.TclError:
            pass


class _MenuWindow:
    def __init__(self, session: _Session, menu: tk.Menu, parent, x, y, align_right_of=None):
        self.session, self.menu, self.parent = session, menu, parent
        self.items = _read_items(menu)
        if not self.items:
            it = _Item()
            it.index, it.kind, it.label, it.accel, it.enabled = -1, "command", "(Boş)", "", False
            it.icon = it.image = it.swatch = ""
            it.checked = it.submenu = None
            self.items = [it]
        if parent is not None:
            master = parent.win
        else:                                   # tk.Menu kendisi bir üst düzey pencere: sahibine çık
            w = menu
            while isinstance(w, tk.Menu) and w.master is not None:
                w = w.master
            master = w.winfo_toplevel() if not isinstance(w, tk.Menu) else w._root()
        self.win = win = tk.Toplevel(master)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        s = self.s = _scale(win)
        self.f_label = tkfont.Font(family=F.ui, size=10)
        self.f_accel = tkfont.Font(family=F.ui, size=9)
        self.f_icon = (F.icon, 11) if F.icon else (F.ui, 10)
        self.row_h, self.sep_h, self.pad = round(32 * s), round(9 * s), round(5 * s)
        self.icon_w, self.margin = round(38 * s), round(5 * s)
        has_accel = any(getattr(i, "accel", "") for i in self.items if i.kind != "separator")
        has_sub = any(i.kind == "cascade" for i in self.items)
        has_img = any(getattr(i, "image", "") for i in self.items if i.kind != "separator")
        self.img_w = round(22 * s) if has_img else 0
        label_w = max([self.f_label.measure(i.label.strip()) + round((len(i.label) - len(i.label.lstrip(" "))) * 3 * s)
                       for i in self.items if i.kind != "separator"] + [0])
        accel_w = max([self.f_accel.measure(i.accel) for i in self.items if i.kind != "separator"] + [0])
        self.w = max(round(210 * s), self.margin * 2 + self.icon_w + self.img_w + label_w
                     + (round(28 * s) + accel_w if has_accel else 0) + (round(26 * s) if has_sub else round(16 * s)))
        y0 = self.pad
        for it in self.items:
            it.y = y0
            it.h = self.sep_h if it.kind == "separator" else self.row_h
            y0 += it.h
        self.total_h = y0 + self.pad

        # konum: ekrana sığdır (aşağı sığmazsa yukarı, sağa sığmazsa sola)
        L, T, R, B = _work_area_at(win, x, y)
        self.h = min(self.total_h, B - T - round(16 * s))
        if align_right_of is not None:                       # alt menü: üst menünün yanına
            px1, px2, iy = align_right_of
            x = px2 - round(4 * s)
            if x + self.w > R:
                x = px1 - self.w + round(4 * s)
            y = iy - self.pad
        if x + self.w > R:
            x = max(L, R - self.w)
        if y + self.h > B:
            y = max(T, (y - self.h) if align_right_of is None and y - self.h >= T else B - self.h)
        self.x, self.y = x, y

        self.rounded = False
        bg = P.surface if not P.dark else _mix(P.surface, "#FFFFFF", 0.04)
        self.bg = bg
        border = P.border_strong if not P.dark else P.border
        win.configure(bg=border)
        self.cv = cv = tk.Canvas(win, width=self.w, height=self.h, bg=bg, highlightthickness=0, bd=0)
        cv.pack(padx=1, pady=1)
        cv.configure(scrollregion=(0, 0, self.w, self.total_h))
        self.hl = None
        self.active = -1
        self._sub_job = None
        self._draw()
        cv.bind("<Leave>", self._leave)
        for w_ in (win, cv):
            w_.bind("<Motion>", self._motion)
            w_.bind("<ButtonPress>", self._press)
            w_.bind("<ButtonRelease-1>", self._release)
            w_.bind("<MouseWheel>", self._wheel)
        win.bind("<Key>", self._key)
        self._pressed_inside = False

        win.geometry(f"{self.w + 2}x{self.h + 2}+{x}+{y - round(6 * s)}")
        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        win.deiconify()
        win.update_idletasks()
        if _win11_style(win, border):
            self.rounded = True
        win.lift()
        self._t0 = time.monotonic()
        self._animate()

    # ---------------------------------------------------------------- çizim
    def _rrect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.cv.create_polygon(pts, smooth=True, **kw)

    def _draw(self):
        cv, s = self.cv, self.s
        m = self.margin
        self.hl = self._rrect(m, 0, self.w - m, self.row_h, round(5 * s), fill=self.bg, outline="", state="hidden")
        self.bar = cv.create_rectangle(m, 0, m + round(3 * s), self.row_h, fill=P.brand, outline="", state="hidden")
        self.ids = {}
        for n, it in enumerate(self.items):
            cy = it.y + it.h / 2
            if it.kind == "separator":
                cv.create_line(m + round(10 * s), cy, self.w - m - round(10 * s), cy, fill=P.border)
                continue
            fg = P.text if it.enabled else P.subtle
            ifg = _mix(P.text, self.bg, 0.25) if it.enabled else P.border_strong
            ids = {}
            ix = m + self.icon_w / 2
            glyph = None
            if it.checked:
                glyph, ifg = chr(ICONS["check"]) if F.icon else "✓", P.brand_text if it.enabled else ifg
            elif it.icon and F.icon:
                code = _glyph_code(it.icon)
                if code:
                    glyph = chr(code)
                    if it.icon in ("delete", "empty") and it.enabled:
                        ifg = P.danger
            if glyph:
                ids["icon"] = cv.create_text(ix, cy, text=glyph, fill=ifg, font=self.f_icon)
                ids["icon_fg"] = ifg
            lx = m + self.icon_w
            if it.image:
                try:
                    cv.create_image(lx + self.img_w / 2 - round(3 * s), cy, image=it.image)
                except tk.TclError:
                    pass
            lx += self.img_w
            if it.swatch:
                cv.create_rectangle(lx, it.y + round(7 * s), self.w - m - round(12 * s), it.y + it.h - round(7 * s),
                                    fill=it.swatch, outline=P.border)
            lead = len(it.label) - len(it.label.lstrip(" "))      # klasör ağacı girintisi (boşluklarla)
            ids["label"] = cv.create_text(lx + round(lead * 3 * s), cy, text=it.label.strip(), fill=fg,
                                            font=self.f_label, anchor="w")
            ids["fg"] = fg
            right = self.w - m - round(12 * s)
            if it.kind == "cascade":
                cv.create_text(right, cy, text=chr(ICONS["chevron_right"]) if F.icon else "›",
                               fill=_mix(P.text, self.bg, 0.4), font=(F.icon, 8) if F.icon else self.f_label,
                               anchor="e")
            elif it.accel:
                cv.create_text(right, cy, text=it.accel, fill=P.subtle if it.enabled else P.border_strong,
                               font=self.f_accel, anchor="e")
            self.ids[n] = ids

    def _animate(self):
        """~140 ms: aşağı doğru kayarak belirme."""
        try:
            if not self.win.winfo_exists():
                return
        except tk.TclError:
            return
        t = min(1.0, (time.monotonic() - self._t0) / 0.14)
        e = 1 - (1 - t) ** 3
        try:
            self.win.attributes("-alpha", 0.25 + 0.75 * e if t < 1 else 1.0)
        except tk.TclError:
            pass
        dy = round(6 * self.s * (1 - e))
        self.win.geometry(f"+{self.x}+{self.y - dy}")
        if t < 1:
            self.win.after(12, self._animate)

    # ---------------------------------------------------------------- etkin satır
    def _index_at(self, y):
        yy = self.cv.canvasy(y)
        for n, it in enumerate(self.items):
            if it.y <= yy < it.y + it.h:
                return n if it.kind != "separator" and it.enabled else -1
        return -1

    def set_active(self, n, open_sub=True):
        if n == self.active:
            return
        old = self.ids.get(self.active)
        if old:
            self.cv.itemconfigure(old["label"], fill=old["fg"])
            if "icon" in old:
                self.cv.itemconfigure(old["icon"], fill=old["icon_fg"])
        self.active = n
        if self._sub_job:
            self.win.after_cancel(self._sub_job)
            self._sub_job = None
        if n < 0:
            self.cv.itemconfigure(self.hl, state="hidden")
            self.cv.itemconfigure(self.bar, state="hidden")
            return
        it = self.items[n]
        m, s = self.margin, self.s
        hl_bg = _mix(P.brand, self.bg, 0.86 if not P.dark else 0.72)
        self.cv.delete(self.hl)
        self.hl = self._rrect(m, it.y + 1, self.w - m, it.y + it.h - 1, round(5 * s), fill=hl_bg, outline="")
        self.cv.tag_lower(self.hl)
        self.cv.coords(self.bar, m + round(1 * s), it.y + round(8 * s), m + round(4 * s), it.y + it.h - round(8 * s))
        self.cv.itemconfigure(self.bar, state="normal")
        self.cv.tag_raise(self.bar)
        ids = self.ids.get(n, {})
        if "label" in ids:
            self.cv.itemconfigure(ids["label"], fill=P.text)
        if "icon" in ids:
            self.cv.itemconfigure(ids["icon"], fill=P.brand_text)
        self._see(it)
        level = self.session.stack.index(self) + 1 if self in self.session.stack else 1
        if it.kind == "cascade":
            if open_sub:
                self._sub_job = self.win.after(220, lambda: self.open_sub(n))
        else:
            self.session.close_from(level)

    def _see(self, it):
        if self.total_h <= self.h:
            return
        top = self.cv.canvasy(0)
        if it.y < top:
            self.cv.yview_moveto(it.y / self.total_h)
        elif it.y + it.h > top + self.h:
            self.cv.yview_moveto((it.y + it.h - self.h) / self.total_h)

    def open_sub(self, n, focus_first=False):
        self._sub_job = None
        it = self.items[n]
        if it.submenu is None or self.session.closed:
            return
        level = self.session.stack.index(self) + 1
        if len(self.session.stack) > level and self.session.stack[level].menu is it.submenu:
            return
        self.session.close_from(level)
        iy = self.win.winfo_rooty() + 1 + round(it.y - self.cv.canvasy(0))
        x1 = self.win.winfo_rootx()
        sub = _MenuWindow(self.session, it.submenu, self, 0, 0, align_right_of=(x1, x1 + self.w + 2, iy))
        self.session.stack.append(sub)
        if focus_first:
            sub.move(1)

    # ---------------------------------------------------------------- olaylar
    def contains(self, x, y):
        try:
            wx, wy = self.win.winfo_rootx(), self.win.winfo_rooty()
            return wx <= x < wx + self.w + 2 and wy <= y < wy + self.h + 2
        except tk.TclError:
            return False

    def _motion(self, e):
        # ekran koordinatına göre: yakalama (grab) olayı başka pencereye yönlendirse de doğru menü bulunur
        mw = self._route(e)
        if mw is not None:
            mw.set_active(mw._index_at(e.y_root - mw.win.winfo_rooty() - 1))
        return "break"

    def _leave(self, e):
        it = self.items[self.active] if 0 <= self.active < len(self.items) else None
        if it is not None and it.kind == "cascade":
            return                                   # alt menüye geçerken vurgu kalsın
        self.set_active(-1)

    def _route(self, e):
        """Grab nedeniyle başka pencereye ait olay buraya gelebilir: işaretçinin altındaki menüyü bul."""
        return self.session.window_at(e.x_root, e.y_root)

    def _press(self, e):
        mw = self._route(e)
        if mw is None:
            self.session.close_all()
            return "break"
        self.session._pressed = True
        return "break"

    def _release(self, e):
        mw = self._route(e)
        if mw is None or not getattr(self.session, "_pressed", False):
            return "break"
        y = e.y_root - mw.win.winfo_rooty() - 1
        n = mw._index_at(y)
        if n < 0:
            return "break"
        it = mw.items[n]
        if it.kind == "cascade":
            mw.set_active(n, open_sub=False)
            mw.open_sub(n)
        elif it.index >= 0:
            self.session.invoke(mw, it)
        return "break"

    def _wheel(self, e):
        mw = self._route(e) or self
        if mw.total_h > mw.h:
            mw.cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
        return "break"

    def move(self, step):
        idx = [n for n, it in enumerate(self.items) if it.kind != "separator" and it.enabled]
        if not idx:
            return
        if self.active not in idx:
            n = idx[0] if step > 0 else idx[-1]
        else:
            n = idx[(idx.index(self.active) + step) % len(idx)]
        self.set_active(n, open_sub=False)

    def _key(self, e):
        top = self.session.stack[-1]
        k = e.keysym
        if k == "Down":
            top.move(1)
        elif k == "Up":
            top.move(-1)
        elif k == "Home":
            top.active = -1
            top.move(1)
        elif k == "End":
            top.active = -1
            top.move(-1)
        elif k in ("Return", "KP_Enter", "space"):
            if 0 <= top.active < len(top.items):
                it = top.items[top.active]
                if it.kind == "cascade":
                    top.open_sub(top.active, focus_first=True)
                else:
                    self.session.invoke(top, it)
        elif k == "Right":
            if 0 <= top.active < len(top.items) and top.items[top.active].kind == "cascade":
                top.open_sub(top.active, focus_first=True)
        elif k == "Left":
            if len(self.session.stack) > 1:
                self.session.close_from(len(self.session.stack) - 1)
        elif k == "Escape":
            if len(self.session.stack) > 1:
                self.session.close_from(len(self.session.stack) - 1)
            else:
                self.session.close_all()
        return "break"

    def destroy(self):
        if self._sub_job:
            try:
                self.win.after_cancel(self._sub_job)
            except tk.TclError:
                pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass


def _glyph_code(name):
    from .menu_icons import _EXTRA
    return _EXTRA.get(name) or ICONS.get(name)
