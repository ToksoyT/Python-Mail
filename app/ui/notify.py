"""Yeni posta uyarıları: ses, ekran ortasında yanıp sönen e-posta simgesi, görev çubuğu yanıp sönmesi.

Hiçbiri odağı çalmaz: orta uyarı penceresi etkinleşmez (WS_EX_NOACTIVATE), yazdığınız yere klavye gitmeye
devam eder. Ses eşzamansız çalar (arayüzü bekletmez); art arda gelen bildirimlerde en fazla 2 sn'de bir çalar.
"""
from __future__ import annotations

import logging
import math
import struct
import sys
import time
import tkinter as tk
import wave
from pathlib import Path

from .theme import F, P, _mix, icon

log = logging.getLogger(__name__)

# (anahtar, görünen ad, Windows ses takma adları — ilk bulunan çalınır)
SOUNDS = [
    ("chime", "Kurumsal Posta zili", ()),
    ("mail", "Windows yeni posta sesi", ("Notification.Mail", "MailBeep")),
    ("default", "Windows bildirim sesi", ("Notification.Default", "SystemNotification")),
    ("reminder", "Windows hatırlatıcı sesi", ("Notification.Reminder", "SystemAsterisk")),
    ("custom", "Özel ses dosyası (.wav)", ()),
]
SOUND_LABELS = {k: label for k, label, _ in SOUNDS}
_last_sound = [0.0]


# ================================================================ ses
def _chime_file() -> Path:
    """Yumuşak iki tonlu zil (bir kez üretilip veri klasöründe saklanır; Windows ses düzeninden bağımsız)."""
    from ..config import DATA_DIR
    p = Path(DATA_DIR) / "sounds" / "chime.wav"
    if p.is_file():
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    rate = 44100
    frames = bytearray()
    total = int(rate * 0.75)
    for i in range(total):
        t = i / rate
        v = 0.0
        for freq, start, length in ((880.0, 0.0, 0.35), (1318.5, 0.12, 0.6)):
            if start <= t < start + length:
                lt = t - start
                env = min(1.0, lt / 0.008) * math.exp(-lt * 7.0)
                v += 0.32 * env * (math.sin(2 * math.pi * freq * lt) + 0.25 * math.sin(4 * math.pi * freq * lt))
        frames += struct.pack("<h", int(max(-1.0, min(1.0, v)) * 30000))
    tmp = p.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    tmp.replace(p)
    return p


def _alias_has_sound(alias: str) -> bool:
    """Windows ses düzeninde bu olaya bir ses dosyası atanmış mı (Sessiz düzende boştur)."""
    try:
        import winreg
        for app in (".Default", "Explorer"):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    rf"AppEvents\Schemes\Apps\{app}\{alias}\.Current") as k:
                    if (winreg.QueryValueEx(k, "")[0] or "").strip():
                        return True
            except OSError:
                continue
    except Exception:  # noqa: BLE001
        pass
    return False


def play_sound(kind: str = "chime", custom_file: str = "", force: bool = False) -> bool:
    """Bildirim sesini eşzamansız çalar. force=False iken 2 sn içinde tekrar çalmaz. Çaldıysa True."""
    if sys.platform != "win32":
        return False
    now = time.monotonic()
    if not force and now - _last_sound[0] < 2.0:
        return False
    _last_sound[0] = now
    import winsound
    flags_file = winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT
    try:
        if kind == "custom" and custom_file and Path(custom_file).is_file():
            winsound.PlaySound(custom_file, flags_file)
            return True
        for key, _label, aliases in SOUNDS:
            if key == kind:
                for alias in aliases:
                    if _alias_has_sound(alias):
                        winsound.PlaySound(alias, winsound.SND_ALIAS | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
                        return True
        winsound.PlaySound(str(_chime_file()), flags_file)   # varsayılan / Windows sesi tanımsızsa zil
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("Bildirim sesi çalınamadı: %s", e)
        try:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:  # noqa: BLE001
            pass
        return False


# ================================================================ Windows yardımcıları
def _hwnd(win: tk.Misc) -> int:
    try:
        import ctypes
        return ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
    except Exception:  # noqa: BLE001
        return 0


def flash_taskbar(win: tk.Misc, count: int = 0):
    """Görev çubuğu düğmesini turuncu yanıp söndürür; pencere öne gelince kendiliğinden durur."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("hwnd", wintypes.HWND), ("dwFlags", wintypes.DWORD),
                        ("uCount", wintypes.UINT), ("dwTimeout", wintypes.DWORD)]
        FLASHW_ALL, FLASHW_TIMERNOFG = 0x3, 0xC
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), _hwnd(win), FLASHW_ALL | FLASHW_TIMERNOFG, count, 0)
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001
        pass


def _work_area(win: tk.Misc):
    """Ana pencerenin bulunduğu ekranın çalışma alanı (x, y, genişlik, yükseklik)."""
    try:
        import ctypes
        from ctypes import wintypes

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]
        mon = ctypes.windll.user32.MonitorFromWindow(_hwnd(win), 2)     # MONITOR_DEFAULTTONEAREST
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        if ctypes.windll.user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right - r.left, r.bottom - r.top
    except Exception:  # noqa: BLE001
        pass
    return 0, 0, win.winfo_screenwidth(), win.winfo_screenheight()


def _no_activate(win: tk.Toplevel):
    """Pencere tıklanabilir kalır ama odağı almaz, görev çubuğunda görünmez."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = _hwnd(win)
        GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW = -20, 0x08000000, 0x00000080
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:  # noqa: BLE001
        pass


# ================================================================ ekran ortası uyarısı
def _ellipsize(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


class CenterMailAlert(tk.Toplevel):
    """Ekranın ortasında, orta büyüklükte yanıp sönen e-posta simgesi (3-5 sn). Tıklayınca iletiye gider.

    Zaten açıkken yeni ileti gelirse yeni pencere açılmaz: sayı ve metin güncellenir, süre yeniden başlar.
    """
    W, H = 300, 230

    def __init__(self, master, seconds: float = 4.0, on_click=None):
        super().__init__(master)
        self.withdraw()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.on_click = on_click
        self.seconds = max(2.0, float(seconds))
        self.count = 0
        self._job = None
        s = max(1.0, self.winfo_fpixels("1i") / 96.0)
        self.w, self.h = round(self.W * s), round(self.H * s)
        self.s = s
        key = "#010203"                                  # köşeleri yuvarlak göstermek için saydam renk
        self.configure(bg=key)
        try:
            self.attributes("-transparentcolor", key)
        except tk.TclError:
            key = P.surface
        self.cv = tk.Canvas(self, width=self.w, height=self.h, bg=key, highlightthickness=0, bd=0, cursor="hand2")
        self.cv.pack()
        self._draw_static()
        self.cv.bind("<Button-1>", self._clicked)
        self.cv.bind("<Enter>", lambda e: self._hold(True))
        self.cv.bind("<Leave>", lambda e: self._hold(False))
        self._hover = False

    # ---------------------------------------------------------------- çizim
    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
               x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
        return self.cv.create_polygon(pts, smooth=True, **kw)

    def _draw_static(self):
        s, w, h = self.s, self.w, self.h
        self._round_rect(4 * s, 6 * s, w - 2 * s, h - 2 * s, 22 * s, fill=_mix(P.text, P.surface, 0.75), outline="")
        self.card = self._round_rect(2 * s, 2 * s, w - 4 * s, h - 6 * s, 22 * s, fill=P.surface,
                                     outline=P.brand, width=max(1, round(2 * s)))
        cx = w / 2
        self.halo = self.cv.create_oval(cx - 46 * s, 22 * s, cx + 46 * s, 114 * s, fill=P.brand_light, outline="")
        self.glyph = self.cv.create_text(cx, 68 * s, text=icon("mail"), fill=P.brand,
                                         font=(F.icon or F.ui, -round(46 * s)))
        self.badge = self.cv.create_oval(cx + 22 * s, 24 * s, cx + 50 * s, 52 * s, fill=P.danger, outline=P.surface,
                                         width=max(1, round(2 * s)))
        self.badge_txt = self.cv.create_text(cx + 36 * s, 38 * s, text="1", fill="white",
                                             font=(F.semibold, -round(13 * s)))
        self.title_txt = self.cv.create_text(cx, 136 * s, text="Yeni e-posta", fill=P.text,
                                             font=(F.semibold, -round(17 * s)))
        self.from_txt = self.cv.create_text(cx, 164 * s, text="", fill=P.text, font=(F.ui, -round(13 * s)))
        self.subj_txt = self.cv.create_text(cx, 186 * s, text="", fill=P.muted, font=(F.ui, -round(12 * s)))

    # ---------------------------------------------------------------- gösterim
    def show(self, count: int, sender: str = "", subject: str = "", account: str = ""):
        self.count += max(1, count)
        n = self.count
        self.cv.itemconfigure(self.badge_txt, text=str(n) if n < 100 else "99+")
        title = "Yeni e-posta" if n == 1 else f"{n} yeni e-posta"
        self.cv.itemconfigure(self.title_txt, text=title)
        who = f"{sender}  ·  {account}" if (sender and account) else (sender or account)
        self.cv.itemconfigure(self.from_txt, text=_ellipsize(who, 38))
        sub = _ellipsize(subject or "(Konu yok)", 42) if sender else ""
        self.cv.itemconfigure(self.subj_txt, text=sub)
        if not self.winfo_viewable():
            x, y, w, h = _work_area(self.master)
            self.geometry(f"{self.w}x{self.h}+{x + (w - self.w) // 2}+{y + (h - self.h) // 2}")
            try:
                self.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
            self.deiconify()
            self.update_idletasks()
            _no_activate(self)
            self.lift()
        self._t0 = time.monotonic()
        if self._job is None:
            self._tick()

    def _tick(self):
        """~30 kare/sn: belirme, yanıp sönme (simge ve hale nabız gibi), sonda kaybolma."""
        if not self.winfo_exists():
            return
        t = time.monotonic() - self._t0
        if self._hover:
            self._t0 = time.monotonic() - min(t, 0.6)       # fare üzerindeyken kapanmaz
            t = min(t, 0.6)
        fade_in, fade_out = 0.25, 0.45
        if t >= self.seconds:
            self.close()
            return
        alpha = 0.97
        if t < fade_in:
            alpha *= t / fade_in
        elif t > self.seconds - fade_out:
            alpha *= max(0.0, (self.seconds - t) / fade_out)
        pulse = 0.5 + 0.5 * math.cos(t * 2 * math.pi / 0.9)       # 0.9 sn'de bir yanıp söner
        self.cv.itemconfigure(self.glyph, fill=_mix(P.brand, P.brand_light, 0.75 * (1 - pulse)))
        self.cv.itemconfigure(self.halo, fill=_mix(P.surface, P.brand_light if not P.dark else P.brand,
                                                   0.35 + 0.65 * pulse))
        try:
            self.attributes("-alpha", alpha)
        except tk.TclError:
            pass
        self._job = self.after(33, self._tick)

    def _hold(self, on):
        self._hover = on

    def _clicked(self, _):
        cb = self.on_click
        self.close()
        if cb:
            cb()

    def close(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        try:
            self.destroy()
        except tk.TclError:
            pass
