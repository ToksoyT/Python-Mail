"""Renkli kategoriler: Outlook'un ana kategori listesi ve renk ön ayarları.

Ana liste sunucudan (Exchange: CategoryList, Microsoft 365: masterCategories) okunur ve yerel veritabanında
önbelleğe alınır; böylece açılışta ağ beklenmez. Sunucu listesinde olmayan (bu uygulamada oluşturulan) kategoriler
için seçilen renk yerelde tutulur — iletideki kategori adı yine sunucuya yazılır, Outlook'ta da görünür.
"""
from __future__ import annotations

import json
import time

# Outlook renk ön ayarları (olCategoryColor / Graph preset0..preset24)
PRESETS = {
    0: ("#E7A1A2", "Kırmızı"), 1: ("#F9BA89", "Turuncu"), 2: ("#F7DD8F", "Ten rengi"), 3: ("#FCFA90", "Sarı"),
    4: ("#78D168", "Yeşil"), 5: ("#9FDCC9", "Deniz mavisi"), 6: ("#C6D2B0", "Zeytin yeşili"), 7: ("#9DB7E8", "Mavi"),
    8: ("#B5A1E2", "Mor"), 9: ("#DAAEC2", "Bordo"), 10: ("#DAD9DC", "Çelik"), 11: ("#6B7994", "Koyu çelik"),
    12: ("#BFBFBF", "Gri"), 13: ("#6F6F6F", "Koyu gri"), 14: ("#4F4F4F", "Siyah"), 15: ("#C11A25", "Koyu kırmızı"),
    16: ("#E2620D", "Koyu turuncu"), 17: ("#C79930", "Koyu ten rengi"), 18: ("#B9B300", "Koyu sarı"),
    19: ("#368F2B", "Koyu yeşil"), 20: ("#329B7A", "Koyu deniz mavisi"), 21: ("#778B45", "Koyu zeytin"),
    22: ("#2858A5", "Koyu mavi"), 23: ("#5C3FA3", "Koyu mor"), 24: ("#93446B", "Koyu bordo"),
}
NONE_COLOR = "#E6E6E6"            # ana listede olmayan / rengi olmayan kategori
MASTER_KEY = "category_master"
LOCAL_KEY = "category_local"
MASTER_TTL = 6 * 3600             # sunucu listesi en fazla bu sıklıkla yenilenir


def text_color(bg: str) -> str:
    r, g, b = int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16)
    return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#FFFFFF"


class CategoryStore:
    def __init__(self, db):
        self.db = db
        self.master: list[dict] = []
        self.local: dict[str, int] = {}
        self.fetched = 0.0
        self._index: dict[str, int] = {}
        self._chip_cache: dict[str, tuple] = {}
        self.load()

    # ---------------------------------------------------------------- kalıcılık
    def load(self):
        try:
            data = json.loads(self.db.meta_value(MASTER_KEY) or "{}")
            self.master = list(data.get("items") or [])
            self.fetched = float(data.get("ts") or 0)
        except (ValueError, TypeError):
            self.master, self.fetched = [], 0.0
        try:
            self.local = {k: int(v) for k, v in json.loads(self.db.meta_value(LOCAL_KEY) or "{}").items()}
        except (ValueError, TypeError, AttributeError):
            self.local = {}
        self._reindex()

    def _reindex(self):
        idx = {k.casefold(): v for k, v in self.local.items()}
        idx.update({c["name"].casefold(): int(c.get("color", -1)) for c in self.master})
        self._index = idx
        self._chip_cache.clear()

    def stale(self) -> bool:
        return time.time() - self.fetched > MASTER_TTL

    def set_master(self, items: list[dict]):
        self.master = [{"name": c["name"], "color": int(c.get("color", -1))} for c in items if c.get("name")]
        self.fetched = time.time()
        self.db.set_meta_value(MASTER_KEY, json.dumps({"items": self.master, "ts": self.fetched}))
        self._reindex()

    def add_local(self, name: str, color: int):
        self.local[name] = int(color)
        self.db.set_meta_value(LOCAL_KEY, json.dumps(self.local))
        self._reindex()

    # ---------------------------------------------------------------- sorgu
    def names(self) -> list[str]:
        """Menüde gösterilecek tüm kategoriler: ana liste + yerel + iletilerde geçen."""
        out, seen = [], set()
        for n in [c["name"] for c in self.master] + sorted(self.local, key=str.casefold) + self.db.used_categories():
            if n.casefold() not in seen:
                seen.add(n.casefold())
                out.append(n)
        return out

    def color(self, name: str) -> str:
        c = self._index.get((name or "").casefold(), -1)
        return PRESETS[c][0] if c in PRESETS else NONE_COLOR

    def chip(self, name: str) -> tuple[str, str]:
        """(arka plan, yazı rengi) — liste çiziminde sık çağrılır, önbellekli."""
        got = self._chip_cache.get(name)
        if got is None:
            bg = self.color(name)
            got = self._chip_cache[name] = (bg, text_color(bg))
        return got
