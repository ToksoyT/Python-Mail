"""Ana pencere: ek içinde arama (att_index) — indeksleyiciyi yönetir, sonuç satırlarına "Ekte: <dosya>"
ekler, arama bilgi şeridinde ölçütleri ve indeksleme ilerlemesini gösterir.

Arayüz iş parçacığı yalnızca küçük sorgular yapar (FTS eşleşmeleri, iki sayım); çıkarma işi ayrı süreçtedir.
"""
from __future__ import annotations

import logging
import time

from ..att_index import KIND_LABELS, AttachmentIndexer

log = logging.getLogger(__name__)

START_DELAY_MS = 4_000          # açılışı yavaşlatmasın
RELOAD_EVERY_S = 12             # arama açıkken, yeni indekslenen eklerle sonuç listesi en sık bu aralıkla tazelenir


class AttSearchMixin:
    def _init_att_index(self):
        self.att_indexer = AttachmentIndexer(self.db, content=getattr(self.cfg.company,
                                                                      "search_attachment_content", True))
        self._att_seen = 0
        self._att_reload_at = 0.0
        self.after(START_DELAY_MS, self._start_att_index)

    def _start_att_index(self):
        if not getattr(self, "_closing", False):
            self.att_indexer.start()

    def _shutdown_att_index(self):
        idx = getattr(self, "att_indexer", None)
        if idx is not None:
            idx.stop()

    def wake_att_index(self):
        idx = getattr(self, "att_indexer", None)
        if idx is not None:
            idx.wake()

    # ------------------------------------------------------------------ liste
    def _att_decorate(self, items: list[dict], search: str, filters: dict):
        """Arama sonuçlarında eki eşleşen iletilerin önizlemesine eşleşen ekin adını yazar."""
        if not (search or filters.get("att") or filters.get("kind")) or not items:
            return
        try:
            hits = self.db.att_hits([it["id"] for it in items], search, filters)
        except Exception:  # noqa: BLE001  (bozuk sorgu vb. aramayı engellemesin)
            log.debug("Ek eşleşmeleri okunamadı", exc_info=True)
            return
        for it in items:
            name = hits.get(it["id"])
            if name:
                it["preview"] = f"Ekte: {name} — {it.get('preview') or ''}"

    def _att_criteria(self, filters: dict) -> list[str]:
        out = []
        if filters.get("att"):
            out.append(f"ekte: {filters['att']}")
        if filters.get("kind"):
            out.append(f"tür: {KIND_LABELS.get(filters['kind'], filters['kind'])}")
        if filters.get("period"):
            out.append(f"tarih: {filters['period']}")
        return out

    def _att_status(self, search: str, filters: dict) -> str:
        """İndeksleme sürüyorsa bilgi şeridine eklenecek not."""
        if not (search or filters.get("att") or filters.get("kind")):
            return ""
        try:
            done, total = self.db.att_progress()
        except Exception:  # noqa: BLE001
            return ""
        if total and done < total:
            return f"   •   ekler taranıyor: {done:,}/{total:,}".replace(",", ".")
        return ""

    # ------------------------------------------------------------------ periyodik
    def _att_tick(self):
        """İndeksleyici ilerlediyse ve arama açıksa sonuçları (seyrek) tazeler."""
        idx = getattr(self, "att_indexer", None)
        if idx is None or idx.changed == self._att_seen:
            return
        if not self.search.get().strip():
            self._att_seen = idx.changed
            return
        now = time.monotonic()
        if now < self._att_reload_at:
            return
        self._att_seen = idx.changed
        self._att_reload_at = now + RELOAD_EVERY_S
        self.load_messages(keep_selection=True)
