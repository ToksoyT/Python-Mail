"""Menü simgeleri: Fluent glifleri küçük resimlere çizilir ve tüm tk.Menu öğelerine otomatik eklenir.

Kurulum (`install`) tk.Menu.add / insert'i sarar: komut ve alt menü öğeleri etiketlerine göre uygun simgeyi
alır (ör. "Yanıtla" -> yanıt oku). Eşleşmeyen öğelere boş simge konur ki metinler hizalı kalsın.
Öğeye özel simge: add_command(..., icon="folder"); simgesiz: icon="".
Resimler kök pencere başına önbelleğe alınır (tema değişince yeni pencereyle yeniden çizilir).
"""
from __future__ import annotations

import os
import re
import tkinter as tk

from .theme import F, ICONS, P, _mix

# (anahtar ifade, simge) — sıra önemlidir: daha özel ifadeler önce
_RULES = [
    ("hemen gönder", "send"), ("gönderimi zamanla", "clock"), ("gönder / al", "sync"),
    ("tümünü yanıtla", "reply_all"), ("yanıtla", "reply"), ("yeni e-posta", "add"), ("yeni posta", "add"),
    ("yeni alt klasör", "folder_add"), ("yeni kategori", "tag"), ("hesap ekle", "add_friend"),
    ("hesabı kaldır", "delete"), ("bu hesaba geç", "switch"), ("şimdi denetle", "sync"),
    ("eşitle", "sync"), ("sunucudan yenile", "refresh"), ("yeniden oluştur", "refresh"),
    ("önbelleği sıfırla", "refresh"), ("tümünü okunmadı", "unread"), ("tümünü okundu", "read"),
    ("okunmadı", "unread"), ("okundu", "read"), ("tamamlandı", "check"), ("bayrağı kaldır", "flag_off"),
    ("bayrak", "flag"), ("takip", "flag"), ("yanıt bekle", "stopwatch"), ("hatırlat", "bell"),
    ("sabitle", "pin"), ("ertele", "clock"), ("kategori", "tag"), ("yukarı taşı", "chevron_up"),
    ("aşağı taşı", "chevron"), ("en başa", "up_arrow"), ("en sona", "down_arrow"), ("taşı", "move"),
    ("arşivle", "archive"), ("önemsiz", "junk"), ("boşalt", "empty"), ("kişi kartı", "contact"),
    ("iletileri bul", "search"), ("kural", "rules"), ("eklerini kaydet", "attach"), ("ekleri kaydet", "attach"),
    ("kaydet", "save"), (".eml dosyası aç", "import"), ("veri dosyası", "folder"),
    ("dosya konumu", "folder"), ("listeden kaldır", "close"), ("imzayı kaldır", "cancel"),
    ("hesap ve şirket", "settings"), ("ayarlar", "settings"), ("oturumu kapat", "signout"),
    ("oturum aç", "key"), ("çıkış", "power"), ("adres defteri", "people"), ("denetim kaydı", "history"),
    ("imza", "signature"), ("hızlı metin", "flash"), ("otomatik yanıt", "plane"), ("komut paleti", "command"),
    ("açık tema", "sun"), ("koyu tema", "moon"), ("geri bildirim", "chat"), ("bt destek", "help"),
    ("klavye", "keyboard"), ("hakkında", "info"), ("tabloyu kopyala", "table"), ("kopyala", "copy"),
    ("tümünü seç", "select_all"), ("düz metne", "text_doc"), ("tarayıcıda aç", "globe"), ("önizle", "preview"),
    ("tabloyu sil", "delete"), ("klasörü sil", "delete"), ("yeniden adlandır", "rename"),
    ("imzada gizle", "hide"), ("imzada göster", "view"), ("özel tarih", "calendar"), ("bugün", "calendar"),
    ("yarın", "calendar"), ("hafta", "calendar"), ("tarih yok", "calendar"), ("diğer renkler", "color"),
    ("sıralama yönü", "sort"), ("koşullu bölüm", "code"), ("içe aktar", "import"), ("dışa aktar", "export"),
    ("yazdır", "print"),
]
_EXACT = {"aç": "open", "ilet": "forward", "sil": "delete", "yenile": "refresh", "kes": "cut",
          "yapıştır": "paste"}
_DANGER = {"delete", "empty"}

# Temel ICONS tablosunda olmayan, yalnızca menülerde kullanılan glifler (Segoe Fluent Icons / MDL2)
_EXTRA = {"copy": 0xE8C8, "select_all": 0xE8B3, "cut": 0xE8C6, "paste": 0xE77F, "rename": 0xE8AC,
          "folder_add": 0xE8F4, "switch": 0xE8AB, "flag_off": 0xE7C1, "empty": 0xE74D, "power": 0xE7E8,
          "database": 0xE8F1, "up_arrow": 0xE74A, "down_arrow": 0xE74B}

IMAGE_ICON: dict = {}        # PhotoImage adı -> glif adı (None = boş hizalama resmi); modern menü kullanır
_FONT_FILES = ("SegoeIcons.ttf", "segmdl2.ttf")
_font_path = None
_installed = False


def icon_for(label: str) -> str | None:
    """Etikete uygun simge adı; bulunamazsa None."""
    t = (label or "").replace("İ", "i").replace("I", "ı")       # Türkçe büyük/küçük harf ("İlet" -> "ilet")
    t = re.sub(r"\s+", " ", t.replace("…", "").replace("...", "")).strip().casefold()
    t = re.sub(r"\s*\(.*?\)$", "", t)          # "Tümünü okundu ... (12)" -> sayı eki yok sayılır
    if not t:
        return None
    if t in _EXACT:
        return _EXACT[t]
    for key, name in _RULES:
        if key in t:
            return name
    return None


def _find_font():
    global _font_path
    if _font_path is None:
        root = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        local = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts")
        _font_path = next((os.path.join(d, f) for f in _FONT_FILES for d in (root, local)
                           if os.path.isfile(os.path.join(d, f))), "")
    return _font_path


def _scale(widget) -> float:
    try:
        return max(1.0, widget.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        return 1.0


def image(widget, name: str | None, color: str | None = None):
    """Menü için simge resmi (PhotoImage). name None ise aynı boyutta boş resim (hizalama için)."""
    root = widget._root()
    cache = root.__dict__.setdefault("_menu_icon_cache", {})
    s = _scale(root)
    px = round(16 * s)
    pad = round(8 * s)
    color = color or (P.danger if name in _DANGER else _mix(P.text, P.surface, 0.18))
    key = (name, color, px)
    if key in cache:
        return cache[key]
    img = None
    code = _EXTRA.get(name) or ICONS.get(name) if name else None
    path = _find_font() if code else ""
    try:
        from PIL import Image, ImageDraw, ImageFont, ImageTk
        canvas = Image.new("RGBA", (px + pad, px), (0, 0, 0, 0))
        if code and path:
            font = ImageFont.truetype(path, px)
            d = ImageDraw.Draw(canvas)
            ch = chr(code)
            x0, y0, x1, y1 = d.textbbox((0, 0), ch, font=font)
            d.text(((px - (x1 - x0)) / 2 - x0, (px - (y1 - y0)) / 2 - y0), ch, font=font, fill=color)
        img = ImageTk.PhotoImage(canvas, master=root)
    except Exception:  # noqa: BLE001 — Pillow yoksa / yazı tipi açılamazsa simgesiz devam
        img = None
    cache[key] = img
    if img is not None:
        IMAGE_ICON[str(img)] = name
    return img


def _decorate(menu, item_type: str, kw: dict) -> dict:
    name = kw.pop("icon", None)
    if item_type not in ("command", "cascade") or "image" in kw or "background" in kw or not F.icon:
        return kw
    label = str(kw.get("label", ""))
    if name is None:
        stripped = label.lstrip()
        if stripped[:1] in ("✓", "+") and stripped[1:2] in (" ", "\u00a0"):
            name = "check" if stripped[0] == "✓" else "add"
            stripped = stripped[1:].lstrip()
        kw["label"] = stripped                 # boşlukla yapılan eski hizalamalar artık gereksiz
        name = name or icon_for(stripped)
    img = image(menu, name or None)
    if img is not None:
        kw["image"] = img
        kw["compound"] = "left"
    return kw


def install():
    """tk.Menu'yü bir kez sarar (tüm pencereler ve sağ tık menüleri için)."""
    global _installed
    if _installed:
        return
    _installed = True
    orig_add, orig_insert = tk.Menu.add, tk.Menu.insert

    def add(self, itemType, cnf=None, **kw):
        return orig_add(self, itemType, _decorate(self, itemType, {**(cnf or {}), **kw}))

    def insert(self, index, itemType, cnf=None, **kw):
        return orig_insert(self, index, itemType, _decorate(self, itemType, {**(cnf or {}), **kw}))

    tk.Menu.add, tk.Menu.insert = add, insert
