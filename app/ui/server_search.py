"""Sunucuda arama: yerel sonuçlar anında gösterilir; yazmayı bıraktıktan kısa süre sonra aynı ölçütle sunucuda
da aranır, önbellekte olmayan (eski / indirilmemiş) iletiler arka planda indirilip listeye eklenir.

- Tek iş parçacığı; yeni sorgu eskisini geçersiz kılar (sonucu gelirse yok sayılır)
- Aynı sorgu için sunucuya bir kez gidilir (liste yenilense de tekrar aranmaz)
- Çevrimdışı / parola girilmemişken parola sorulmaz, yalnızca bilgi gösterilir
"""
from __future__ import annotations

import logging
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor

from ..backend_base import LOCAL_FOLDERS, server_searchable
from .theme import F, P, LinkLabel

log = logging.getLogger(__name__)

SERVER_SEARCH_DELAY_MS = 900
SERVER_SEARCH_LIMIT = 60


def server_terms(text: str, filters: dict) -> tuple[str, dict]:
    """Yerel arama süzgeçlerini sunucu aramasına uyarlar: 'ek:fiyat' sunucuda serbest metin olarak aranır
    (Exchange / Microsoft 365 ek adlarını ve içeriklerini kendi dizininde arar), tür süzgeci 'ekli' olur;
    sonuçlar listeye düşünce yerel ek indeksi tam süzgeci uygular."""
    f = dict(filters)
    att = str(f.pop("att", "") or "")
    kind = f.pop("kind", None)
    f.pop("period", None)
    if att or kind:
        f["has_att"] = True
    return " ".join(x for x in ((text or "").strip(), att.strip()) if x), f

class ServerSearchMixin:
    def _init_server_search(self):
        self._srv = {"key": None, "state": None, "found": 0, "added": 0}
        self._srv_job = None
        self.srv_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="search")

    def _build_server_search_ui(self, bar):
        self.search_srv_lbl = tk.Label(bar, text="", bg=P.info_bg, fg=P.muted, font=(F.ui, 9))
        self.search_srv_lbl.pack(side="left", padx=(0, 6), pady=5)
        self.search_srv_retry = LinkLabel(bar, "Yeniden ara", self._retry_server_search, bg=P.info_bg)

    # ------------------------------------------------------------------ yardımcılar
    def _server_search_folders(self, scope: str) -> list[str]:
        if scope == "*":
            user = [f["key"] for f in self.db.list_user_folders()]
            return ["INBOX", "SENT", "ARCHIVE"] + user + ["DRAFTS", "TRASH"]
        if scope in LOCAL_FOLDERS or scope.startswith("U:"):
            return [scope]
        return []

    def _server_search_ok(self) -> bool:
        b = getattr(self, "backend", None)
        return not self.demo and b is not None and getattr(b, "supports_server_search", False)

    # ------------------------------------------------------------------ akış
    def _search_after_local(self, text: str, filters: dict, scope: str):
        """load_messages her çalıştığında çağrılır."""
        if not text and not filters:
            self._cancel_server_search()
            self._srv["key"] = None
            return
        folders = self._server_search_folders(scope)
        if not (self._server_search_ok() and folders and server_searchable(*server_terms(text, filters))):
            self._cancel_server_search()
            self._srv.update(key=None, state=None)
            self._paint_server_search()
            return
        key = (text, tuple(sorted((k, str(v)) for k, v in filters.items())), tuple(folders))
        if self._srv["key"] == key:
            self._paint_server_search()
            return
        self._cancel_server_search()
        self._srv = {"key": key, "state": "wait", "found": 0, "added": 0}
        self._paint_server_search()
        self._srv_job = self.after(SERVER_SEARCH_DELAY_MS,
                                   lambda: self._run_server_search(key, text, dict(filters), folders))

    def _cancel_server_search(self):
        if self._srv_job:
            try:
                self.after_cancel(self._srv_job)
            except tk.TclError:
                pass
            self._srv_job = None

    def _retry_server_search(self):
        key = self._srv.get("key")
        if not key:
            return
        if not self.online and not self.ensure_password():
            return
        from ..utils import parse_search
        text, filters = parse_search(self.search.get())       # filtrelerin özgün değerleri (bool / tarih)
        self._run_server_search(key, text, filters, list(key[2]))

    def _run_server_search(self, key, text, filters, folders):
        self._srv_job = None
        if self._srv.get("key") != key or getattr(self, "_closing", False):
            return
        if not self.online:
            self._srv["state"] = "offline"
            self._paint_server_search()
            return
        self._srv["state"] = "running"
        self._paint_server_search()
        backend = self.backend

        s_text, s_filters = server_terms(text, filters)

        def job():
            return backend.server_search(s_text, s_filters, folders, SERVER_SEARCH_LIMIT)

        def done(res):
            if self._srv.get("key") != key or getattr(self, "_closing", False):
                return
            found, added = res
            self._srv.update(state="done", found=found, added=added)
            if added:
                self.wake_att_index()                         # getirilen iletilerin ekleri de indekslensin
                self.load_messages(keep_selection=True)       # yeni sonuçlar listeye düşer
                self.refresh_folders()
            else:
                self._paint_server_search()

        def failed(e):
            if self._srv.get("key") != key:
                return
            log.info("Sunucu araması başarısız: %s", e)
            self._srv["state"] = "error"
            self._paint_server_search()
        self.run_bg(job, done, failed, executor=self.srv_executor)

    def _paint_server_search(self):
        lbl = getattr(self, "search_srv_lbl", None)
        if lbl is None:
            return
        s = self._srv
        state = s.get("state") if s.get("key") else None
        text = {
            "wait": "•  Sunucuda aranacak…",
            "running": "•  Sunucuda aranıyor…",
            "offline": "•  Sunucuda aramak için bağlanın",
            "error": "•  Sunucuda aranamadı",
        }.get(state, "")
        if state == "done":
            if s["added"]:
                text = f"•  Sunucudan {s['added']} ileti daha bulundu"
            elif s["found"]:
                text = "•  Sunucudaki sonuçların tümü listede"
            else:
                text = "•  Sunucuda başka sonuç yok"
        lbl.configure(text=text, fg=P.danger if state == "error" else P.muted)
        if state in ("offline", "error"):
            self.search_srv_retry.pack(side="left", pady=5)
        else:
            self.search_srv_retry.pack_forget()

    def _shutdown_server_search(self):
        self._cancel_server_search()
        self.srv_executor.shutdown(wait=False, cancel_futures=True)
