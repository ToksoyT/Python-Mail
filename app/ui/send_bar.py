"""Outlook tarzı 'Gönderimi geri al' çubuğu: ana pencerenin sol altında, ters renkli (koyu) bilgi kartı.

Durumlar: bekliyor (geri sayım halkası + Geri al / Şimdi gönder) -> gönderiliyor (dönen halka) ->
gönderildi (yeşil onay + Görüntüle, birkaç saniyede kaybolur) / gönderilemedi (kırmızı + Yeniden dene).
Birden çok ileti aynı anda bekliyorsa kartlar alt alta yığılır. Ctrl+Z en son bekleyen gönderimi geri alır.

Kuyruk mantığı main_features (Giden Kutusu) tarafındadır; bu modül yalnızca görünüm ve etkileşimdir.
Animasyon yalnızca bekleyen/gönderilen kart varken çalışır (~25 kare/sn, tek tuval güncellemesi).
"""
from __future__ import annotations

import math
import time
import tkinter as tk

from .theme import F, P, _mix, icon

TEXT_INPUTS = {"Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox"}


def _ellipsize(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def recipients_text(recipients) -> str:
    """'Kime: Ayşe Yılmaz +2'. recipients: Kime başlığı (str) ya da adres listesi."""
    from email.utils import getaddresses
    items = [recipients] if isinstance(recipients, str) else list(recipients or [])
    rs = [(n, a) for n, a in getaddresses([str(x) for x in items if x]) if a or n]
    if not rs:
        return ""
    name, addr = rs[0]
    first = name.strip().strip('"') or addr.split("@")[0]
    return f"Kime: {first}" + (f" +{len(rs) - 1}" if len(rs) > 1 else "")


class SendBar(tk.Frame):
    def __init__(self, stack, mid, subject, recipients, delay):
        self.stack = stack
        app = stack.app
        s = self.s = max(1.0, app.winfo_fpixels("1i") / 96.0)
        self.card = _mix(P.text, P.surface, 0.06)          # ters renk: açık temada koyu, koyu temada açık kart
        self.fg = P.surface
        self.sub = _mix(P.surface, self.card, 0.32)
        self.link = P.brand if P.dark else _mix(P.brand, P.surface, 0.45)
        self.track = _mix(self.card, P.surface, 0.22)
        super().__init__(app, bg=_mix(self.card, "#000000", 0.25) if not P.dark else P.border)
        self.mid = mid
        self.subject = subject or "(Konu yok)"
        self.to_text = recipients_text(recipients)
        self.total = max(0.1, float(delay))
        self.deadline = time.monotonic() + self.total
        self.state = "pending"
        self._job = None
        self._hide_job = None
        self._hover = False
        self._spin = 0.0
        self._slide = 1.0

        inner = tk.Frame(self, bg=self.card)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        self.inner = inner
        d = self.d = round(34 * s)
        self.ring = tk.Canvas(inner, width=d, height=d, bg=self.card, highlightthickness=0)
        self.ring.pack(side="left", padx=(round(14 * s), round(12 * s)), pady=round(12 * s))
        self.actions = tk.Frame(inner, bg=self.card)
        self.actions.pack(side="right", padx=(round(8 * s), round(10 * s)))
        txt = tk.Frame(inner, bg=self.card)
        txt.pack(side="left", fill="x", expand=True)
        self.title = tk.Label(txt, bg=self.card, fg=self.fg, font=(F.semibold, 10), anchor="w")
        self.title.pack(fill="x")
        self.detail = tk.Label(txt, bg=self.card, fg=self.sub, font=(F.ui, 9), anchor="w")
        self.detail.pack(fill="x")
        for w in (self, inner, txt, self.title, self.detail, self.ring, self.actions):
            w.bind("<Enter>", lambda e: setattr(self, "_hover", True), add="+")
            w.bind("<Leave>", self._leave, add="+")
        self._set_pending()

    # ---------------------------------------------------------------- yardımcılar
    def _leave(self, e):
        x, y = self.winfo_pointerxy()
        inside = (self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                  and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())
        self._hover = inside

    def _buttons(self, items, closable=False):
        for w in self.actions.winfo_children():
            w.destroy()
        for text, cmd in items:
            b = tk.Label(self.actions, text=text, bg=self.card, fg=self.link, font=(F.semibold, 10), cursor="hand2",
                         padx=round(8 * self.s), pady=round(6 * self.s))
            b.pack(side="left")
            hover = _mix(self.card, self.fg, 0.12)
            b.bind("<Enter>", lambda e, w=b: w.configure(bg=hover), add="+")
            b.bind("<Leave>", lambda e, w=b: w.configure(bg=self.card), add="+")
            b.bind("<ButtonRelease-1>", lambda e, c=cmd: c())
        if closable:
            x = tk.Label(self.actions, text=icon("close"), bg=self.card, fg=self.sub, font=(F.icon or F.ui, 9),
                         cursor="hand2", padx=round(8 * self.s), pady=round(6 * self.s))
            x.pack(side="left", padx=(round(4 * self.s), 0))
            x.bind("<ButtonRelease-1>", lambda e: self.stack.remove(self.mid))
        self.stack.layout()

    def _ring(self, frac=None, spin=None, badge=None, number=None):
        c, d, s = self.ring, self.d, self.s
        c.delete("all")
        w = max(2, round(3 * s))
        p = w + 1
        if badge:                                     # dolu daire + simge (gönderildi / hata)
            color, glyph = badge
            c.create_oval(1, 1, d - 1, d - 1, fill=color, outline="")
            c.create_text(d / 2, d / 2, text=icon(glyph), fill="white", font=(F.icon or F.ui, round(11)))
            return
        c.create_oval(p, p, d - p, d - p, outline=self.track, width=w)
        if frac is not None and frac > 0:
            ext = -359.9 * min(1.0, frac)
            c.create_arc(p, p, d - p, d - p, start=90, extent=ext, style="arc", outline=self.link, width=w)
        if spin is not None:
            c.create_arc(p, p, d - p, d - p, start=spin, extent=-100, style="arc", outline=self.link, width=w)
        if number is not None:
            c.create_text(d / 2, d / 2 + 0.5, text=str(number), fill=self.fg, font=(F.semibold, 10))
        else:
            c.create_text(d / 2, d / 2, text=icon("send"), fill=self.fg, font=(F.icon or F.ui, 10))

    def _loop(self):
        self._job = None
        if not self.winfo_exists():
            return
        if self._slide > 0:                                    # girişte aşağıdan kayarak gelir
            self._slide = max(0.0, self._slide - 0.25)
            self.stack.layout()
        if self.state == "pending":
            left = self.deadline - time.monotonic()
            if left <= 0:
                self._set_sending()
                return
            n = math.ceil(left)
            self._ring(frac=left / self.total, number=n)
        elif self.state == "sending":
            self._spin = (self._spin - 14) % 360
            self._ring(spin=self._spin)
        else:
            if self._slide <= 0:
                return
        self._job = self.after(40, self._loop)

    def _detail(self):
        parts = [_ellipsize(self.subject, 60)]
        if self.to_text:
            parts.append(_ellipsize(self.to_text, 30))
        return "   ·   ".join(parts)

    def _restart(self):
        if self._job is None:
            self._job = self.after(40, self._loop)

    # ---------------------------------------------------------------- durumlar
    def _set_pending(self):
        self.state = "pending"
        self.title.configure(text="Gönderiliyor…")
        self.detail.configure(text=self._detail())
        self._buttons([("Geri al", lambda: self.stack.undo(self.mid)),
                       ("Şimdi gönder", lambda: self.stack.send_now(self.mid))])
        self._restart()

    def _set_sending(self):
        self.state = "sending"
        self.title.configure(text="Gönderiliyor…")
        self.detail.configure(text=self._detail())
        self._buttons([])
        self._restart()

    def sending(self):
        if self.state != "sending":
            self._set_sending()

    def sent(self, on_view=None):
        self.state = "sent"
        self.title.configure(text="Gönderildi")
        self.detail.configure(text=self._detail())
        self._ring(badge=(P.success, "check"))
        self._buttons([("Görüntüle", lambda: (self.stack.remove(self.mid), on_view()))] if on_view else [],
                      closable=True)
        self._hide_job = self.after(4500, self._auto_hide)

    def failed(self, error, on_retry=None, on_open=None):
        self.state = "failed"
        self.title.configure(text="Gönderilemedi: " + _ellipsize(self.subject, 40))
        self.detail.configure(text=_ellipsize(str(error), 90))
        self._ring(badge=(P.danger, "warning"))
        items = []
        if on_retry:
            items.append(("Yeniden dene", on_retry))
        if on_open:
            items.append(("Giden Kutusu", lambda: (self.stack.remove(self.mid), on_open())))
        self._buttons(items, closable=True)

    def retry(self):
        if self._hide_job:
            self.after_cancel(self._hide_job)
            self._hide_job = None
        self._set_sending()

    def _auto_hide(self):
        self._hide_job = None
        if self._hover:                                       # fare üzerindeyken kaybolmasın
            self._hide_job = self.after(1500, self._auto_hide)
        else:
            self.stack.remove(self.mid)

    def stop(self):
        for j in (self._job, self._hide_job):
            if j:
                try:
                    self.after_cancel(j)
                except tk.TclError:
                    pass
        self._job = self._hide_job = None


def ask_pending_close(app, count: int):
    """Kapanırken henüz gönderilmemiş ileti varsa sorar: 'send' | 'leave' | None (vazgeç)."""
    from .features import _Dialog
    from .theme import P as _P
    dlg = _Dialog(app, "Gönderilmeyi bekleyen ileti", "send", 470, 230,
                  subtitle=(f"Gönderimi geri alma süresi dolmamış {count} ileti var." if count > 1 else
                            "Gönderimi geri alma süresi dolmamış bir ileti var.")
                  + " Şimdi gönderilebilir ya da Giden Kutusu'nda bekletilebilir; bekletilen ileti bu hesap "
                    "yeniden açıldığında gönderilir.")
    dlg.result = None

    def choose(v):
        dlg.result = v
        dlg.destroy()
    dlg.footer([("Vazgeç", lambda: choose(None), "ghost"),
                ("Giden Kutusu'nda bırak", lambda: choose("leave"), "ghost"),
                ("Gönder ve devam et", lambda: choose("send"), "primary")])
    dlg.configure(bg=_P.surface)
    dlg.grab_set()
    dlg.focus_set()
    dlg.bind("<Return>", lambda e: choose("send"))
    app.wait_window(dlg)
    return dlg.result


class SendBarStack:
    GAP = 8

    def __init__(self, app):
        self.app = app
        self.bars: dict[int, SendBar] = {}
        app.bind("<Control-z>", self._ctrl_z, add="+")
        app.bind("<Control-Z>", self._ctrl_z, add="+")

    # ---- dışarıya açık
    def add(self, mid, subject, recipients, delay):
        self.remove(mid)
        try:
            bar = SendBar(self, mid, subject, recipients, delay)
        except tk.TclError:
            return None
        self.bars[mid] = bar
        self.layout()
        return bar

    def get(self, mid) -> SendBar | None:
        bar = self.bars.get(mid)
        if bar is not None and not bar.winfo_exists():
            self.bars.pop(mid, None)
            return None
        return bar

    def remove(self, mid):
        bar = self.bars.pop(mid, None)
        if bar is not None:
            bar.stop()
            try:
                bar.destroy()
            except tk.TclError:
                pass
            self.layout()

    def pending(self) -> list[int]:
        """Henüz gönderilmemiş (bekleyen veya gönderilmekte olan) iletiler."""
        return [m for m, b in list(self.bars.items()) if b.winfo_exists() and b.state in ("pending", "sending")]

    def undo(self, mid):
        self.app.cancel_outgoing(mid)

    def send_now(self, mid):
        bar = self.get(mid)
        if bar is not None:
            bar.sending()
        self.app._send_now(mid)

    def close_all(self):
        for mid in list(self.bars):
            self.remove(mid)

    # ---- yerleşim
    def layout(self):
        app = self.app
        try:
            sb = getattr(app, "status_frame", None)
            bottom = (sb.winfo_height() if sb is not None and sb.winfo_ismapped() else 0)
        except tk.TclError:
            bottom = 0
        s = max(1.0, app.winfo_fpixels("1i") / 96.0)
        width = min(round(600 * s), max(round(360 * s), app.winfo_width() - round(40 * s)))
        y = bottom + round(16 * s)
        for mid in sorted(self.bars, reverse=True):             # en yeni en altta
            bar = self.bars[mid]
            if not bar.winfo_exists():
                continue
            h = bar.winfo_reqheight()
            off = round(bar._slide * (h + y))                  # giriş kaydırması
            bar.place(x=round(16 * s), rely=1.0, y=-(y - off), anchor="sw", width=width)
            bar.lift()
            y += h + self.GAP

    # ---- klavye
    def _ctrl_z(self, e):
        try:
            focus = self.app.focus_get()
        except (KeyError, tk.TclError):
            focus = None
        if focus is not None and focus.winfo_class() in TEXT_INPUTS:
            return None                                         # metin kutusunda normal 'geri al' çalışsın
        waiting = [m for m in self.pending() if self.bars[m].state == "pending"]
        if not waiting:
            return None
        self.undo(max(waiting))
        return "break"
