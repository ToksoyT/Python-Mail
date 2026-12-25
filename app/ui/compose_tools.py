"""Yazma penceresi araçları: ekran alıntısı, tarayıcıda önizleme / yazdırma.

Ekran alıntısı: yazma penceresi gizlenir, tüm ekranların görüntüsü alınır, üzerinde sürükleyerek bölge seçilir;
seçim PNG olarak iletiye eklenir (Outlook'taki 'Ekran Alıntısı').
Önizle / Yazdır: iletinin alıcıya gidecek HTML'i (satır içi resimler data: adresi olarak) başlık bilgileriyle
geçici bir dosyaya yazılır ve varsayılan tarayıcıda açılır; yazdırmada tarayıcının yazdırma penceresi açılır.
"""
from __future__ import annotations

import base64
import ctypes
import html
import io
import logging
import os
import re
import tempfile
import time
import tkinter as tk
import webbrowser
from datetime import datetime
from email import message_from_bytes, policy
from pathlib import Path

from .theme import F, P

log = logging.getLogger(__name__)


# =============================================================== ekran alıntısı
def _virtual_screen() -> tuple[int, int, int, int]:
    """Tüm monitörleri kapsayan sanal ekran (x, y, genişlik, yükseklik) — fiziksel piksel."""
    try:
        m = ctypes.windll.user32.GetSystemMetrics
        return m(76), m(77), m(78), m(79)
    except Exception:  # noqa: BLE001
        return 0, 0, 0, 0


class ScreenClip(tk.Toplevel):
    """Tam ekran, kenarlıksız seçim katmanı. on_done(png_bayt | None) çağrılır."""

    MIN = 8

    def __init__(self, master, shot, origin, on_done):
        super().__init__(master)
        from PIL import ImageEnhance, ImageTk
        self.shot, self.on_done = shot, on_done
        x, y = origin
        w, h = shot.size
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.configure(cursor="crosshair")
        dim = ImageEnhance.Brightness(shot.convert("RGB")).enhance(0.55)
        self._dim = ImageTk.PhotoImage(dim, master=self)
        self._full = ImageTk.PhotoImage(shot.convert("RGB"), master=self)
        self.cv = tk.Canvas(self, width=w, height=h, highlightthickness=0, bd=0, cursor="crosshair")
        self.cv.pack(fill="both", expand=True)
        self.cv.create_image(0, 0, image=self._dim, anchor="nw")
        self.cv.create_text(w // 2, 40, text="Eklemek istediğiniz bölgeyi sürükleyerek seçin  ·  Esc: vazgeç",
                            fill="white", font=(F.semibold, 13))
        self._clear = self.cv.create_image(0, 0, image=self._full, anchor="nw", state="hidden")
        self.rect = self.cv.create_rectangle(0, 0, 0, 0, outline=P.brand, width=2, state="hidden")
        self.size_lbl = self.cv.create_text(0, 0, text="", fill="white", anchor="sw", font=(F.ui, 10))
        self.start = None
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.bind("<Escape>", lambda e: self._finish(None))
        self.bind("<Button-3>", lambda e: self._finish(None))
        self.after(30, self._grab)

    def _grab(self):
        try:
            self.focus_force()
            self.grab_set()
        except tk.TclError:
            pass

    def _press(self, e):
        self.start = (e.x, e.y)

    def _drag(self, e):
        if not self.start:
            return
        x0, y0 = self.start
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        self.cv.coords(self.rect, l, t, r, b)
        self.cv.itemconfigure(self.rect, state="normal")
        # seçili bölge parlak görünür: tam görüntü kırpılarak gösterilir
        self.cv.itemconfigure(self._clear, state="normal")
        self.cv.coords(self._clear, 0, 0)
        self.cv.tag_raise(self.rect)
        self._clip_bright(l, t, r, b)
        self.cv.coords(self.size_lbl, l, t - 4)
        self.cv.itemconfigure(self.size_lbl, text=f"{r - l} × {b - t}")
        self.cv.tag_raise(self.size_lbl)

    def _clip_bright(self, l, t, r, b):
        from PIL import ImageTk
        if r - l < 2 or b - t < 2:
            return
        crop = self.shot.crop((l, t, r, b)).convert("RGB")
        self._bright = ImageTk.PhotoImage(crop, master=self)
        self.cv.itemconfigure(self._clear, image=self._bright)
        self.cv.coords(self._clear, l, t)

    def _release(self, e):
        if not self.start:
            return
        x0, y0 = self.start
        l, t, r, b = min(x0, e.x), min(y0, e.y), max(x0, e.x), max(y0, e.y)
        if r - l < self.MIN or b - t < self.MIN:
            self.start = None
            return
        buf = io.BytesIO()
        self.shot.crop((l, t, r, b)).convert("RGB").save(buf, "PNG", optimize=True)
        self._finish(buf.getvalue())

    def _finish(self, data):
        try:
            self.grab_release()
        except tk.TclError:
            pass
        cb, self.on_done = self.on_done, None
        self.destroy()
        if cb:
            cb(data)


def start_screen_clip(win: tk.Toplevel, on_done):
    """Pencereyi gizler, ekranın görüntüsünü alır ve seçim katmanını açar."""
    try:
        from PIL import ImageGrab
    except ImportError:
        on_done(None)
        return
    state = win.state()
    win.withdraw()
    win.update()

    def shoot():
        try:
            time.sleep(0.05)
            img = ImageGrab.grab(all_screens=True)
        except Exception:  # noqa: BLE001
            log.exception("Ekran görüntüsü alınamadı")
            img = None

        def done(data):
            if state == "zoomed":
                win.state("zoomed")
            else:
                win.deiconify()
            win.lift()
            win.focus_force()
            on_done(data)
        if img is None:
            done(None)
            return
        x, y, w, h = _virtual_screen()
        if not w or (w, h) != img.size:
            x, y = 0, 0
        ScreenClip(win.master, img, (x, y), done)
    win.after(300, shoot)          # pencerenin ekrandan gerçekten kalkması için


# =============================================================== önizleme / yazdırma
def _inline_cids(doc: str, msg) -> str:
    """cid: başvurularını data: adreslerine çevirir (tarayıcı satır içi resimleri gösterebilsin)."""
    images = {}
    for part in msg.walk():
        cid = (part.get("Content-ID") or "").strip("<> ")
        if cid and part.get_content_maintype() == "image":
            data = part.get_payload(decode=True) or b""
            images[cid] = f"data:{part.get_content_type()};base64,{base64.b64encode(data).decode()}"
    if not images:
        return doc
    return re.sub(r"cid:([^\"'\s>)]+)", lambda m: images.get(m.group(1), m.group(0)), doc)


def message_page(msg_bytes: bytes, auto_print: bool = False) -> str:
    """İletiden yazdırılabilir tam sayfa HTML: üstte başlık bilgileri, altta gövde."""
    m = message_from_bytes(msg_bytes, policy=policy.default)
    body = m.get_body(("html", "plain"))
    if body is None:
        content = ""
    elif body.get_content_type() == "text/html":
        content = _inline_cids(body.get_content(), m)
    else:
        content = f"<pre style='white-space:pre-wrap;font-family:Calibri,Segoe UI,sans-serif'>" \
                  f"{html.escape(body.get_content())}</pre>"
    rows = []
    for label, key in (("Kimden", "From"), ("Kime", "To"), ("Bilgi", "Cc"), ("Gizli", "Bcc")):
        if m.get(key):
            rows.append(f"<tr><th>{label}</th><td>{html.escape(str(m[key]))}</td></tr>")
    rows.append(f"<tr><th>Tarih</th><td>{datetime.now():%d.%m.%Y %H:%M}</td></tr>")
    atts = [p.get_filename() for p in m.iter_attachments() if p.get_filename()]
    if atts:
        rows.append(f"<tr><th>Ekler</th><td>{html.escape(', '.join(atts))}</td></tr>")
    subject = html.escape(str(m.get("Subject") or "(Konu yok)"))
    head = (f"<div class='kp-head'><h1>{subject}</h1><table>{''.join(rows)}</table></div>")
    style = ("<style>.kp-head{font-family:'Segoe UI',Calibri,sans-serif;border-bottom:2px solid #444;"
             "margin:0 0 18px;padding:0 0 10px}.kp-head h1{font-size:20px;margin:0 0 8px}"
             ".kp-head th{text-align:left;color:#555;font-weight:600;padding:1px 14px 1px 0;vertical-align:top}"
             ".kp-head td{padding:1px 0}@media print{body{margin:12mm}}</style>")
    script = "<script>window.onload=function(){setTimeout(function(){window.print()},300)}</script>" \
        if auto_print else ""
    low = content.lower()
    if "<body" in low:
        i = low.index("<body")
        j = content.index(">", i) + 1
        return content[:j] + style + head + content[j:] + script
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{subject}</title>{style}</head>" \
           f"<body>{head}{content}{script}</body></html>"


_TEMP_FILES: list[str] = []


def open_in_browser(page: str, name: str = "ileti") -> str:
    """Sayfayı geçici dosyaya yazar ve tarayıcıda açar; dosya yolu döner (uygulama kapanınca silinir)."""
    fd, path = tempfile.mkstemp(prefix=f"kp_{name}_", suffix=".html")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        if "charset" not in page[:500].lower():
            f.write("<meta charset='utf-8'>")
        f.write(page)
    _TEMP_FILES.append(path)
    webbrowser.open(Path(path).as_uri())
    return path


def cleanup_temp_files():
    for p in _TEMP_FILES:
        try:
            os.remove(p)
        except OSError:
            pass
    _TEMP_FILES.clear()
