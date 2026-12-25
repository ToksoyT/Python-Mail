"""Taslakların sunucuya eşitlenmesi: kaydedilen taslak sunucudaki Taslaklar klasörüne yazılır, böylece Outlook'ta
ve telefonda da görünür. Tüm sunucu işleri tek iş parçacığında sırayla yürür (aynı taslağın iki kopyası oluşmaz).

Her yazma penceresi paylaşılan bir kutu ({"uid": ...}) tutar: iş sırası geldiğinde sunucudaki eski taslak
kutudan okunur, yenisi yazılır, eskisi silinir. Çevrimdışıyken kaydedilen taslaklar ve silinemeyen eski
kopyalar bir sonraki eşitlemede tamamlanır.
"""
from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger(__name__)
PENDING_KEY = "draft_pending_deletes"


class DraftSync:
    def __init__(self, app):
        self.app = app
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="drafts")

    # ---------------------------------------------------------------- durum
    @property
    def enabled(self) -> bool:
        b = self.app.backend
        return bool(b is not None and getattr(b, "supports_server_drafts", False) and self.app.online)

    def shutdown(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def _queue_delete(self, uid):
        db = self.app.db
        try:
            items = json.loads(db.meta_value(PENDING_KEY) or "[]")
        except ValueError:
            items = []
        if uid not in items:
            items.append(uid)
        db.set_meta_value(PENDING_KEY, json.dumps(items[-200:]))

    def _run(self, job, done=None, error=None):
        def err(e):
            log.warning("Taslak eşitleme: %s", e)
            if error:
                error(e)
        self.app.run_bg(job, done, err, executor=self.executor)

    # ---------------------------------------------------------------- yazma penceresi
    def upload(self, holder: dict, local_id: int, raw: bytes, on_saved=None):
        """Taslağı sunucuya yazar; önceki sunucu kopyasını (holder['uid']) siler.
        on_saved(yerel_id): yerel satır sunucu kimliğine bağlandıktan sonra (kimlik değişmiş olabilir)."""
        if not self.enabled:
            return
        backend = self.app.backend

        def job():
            with backend.folder_lock("DRAFTS"):
                old = holder.get("uid")
                try:
                    new = backend.save_draft(raw)
                except Exception:
                    if old is not None:           # eski kopya sonra silinsin; yerel taslak yeniden yüklenecek
                        self._queue_delete(old)
                        holder["uid"] = None
                    raise
                holder["uid"] = new
                if old is not None and old != new:
                    try:
                        backend.delete_permanent([("DRAFTS", old)])
                    except Exception as e:  # noqa: BLE001
                        log.info("Eski taslak silinemedi, sonra denenecek: %s", e)
                        self._queue_delete(old)
                # kilit altında: araya giren bir eşitleme yerel kopyayı 'sunucuda yok' diye silmesin
                rid = self.app.db.set_uid(local_id, "DRAFTS", new) if new is not None else None
            return new, rid

        def done(result):
            new, rid = result
            if new is None:                       # IMAP (UIDPLUS yok): eşitleme Message-ID ile birleştirir
                self.app.sync_folder_bg("DRAFTS")
                return
            if rid is not None and on_saved:
                on_saved(rid)

        def error(e):
            try:
                self.app.set_status(f"Taslak sunucuya kaydedilemedi (yerelde saklandı): {e}")
            except Exception:  # noqa: BLE001
                pass
        self._run(job, done, error)

    def discard(self, holder: dict):
        """Pencere gönderildi ya da atıldı: sunucudaki taslak (ve sırada bekleyen yüklemelerin sonucu) silinir."""
        backend = self.app.backend
        if backend is None or not getattr(backend, "supports_server_drafts", False):
            uid = holder.get("uid")
            holder["uid"] = None
            if uid is not None and backend is not None:
                self.app._remote(backend.delete_permanent, [("DRAFTS", uid)])
            return

        def job():
            uid = holder.get("uid")
            holder["uid"] = None
            if uid is None:
                return
            if not self.app.online:
                self._queue_delete(uid)
                return
            try:
                with backend.folder_lock("DRAFTS"):
                    backend.delete_permanent([("DRAFTS", uid)])
            except Exception as e:  # noqa: BLE001
                log.info("Taslak silinemedi, sonra denenecek: %s", e)
                self._queue_delete(uid)
        self._run(job)

    # ---------------------------------------------------------------- bekleyenler
    def flush(self, on_done=None):
        """Çevrimdışı kaydedilmiş taslakları yükler, silinemeyen eski kopyaları siler (eşitlemeden sonra)."""
        if not self.enabled:
            return
        from .compose import ComposeWindow
        open_ids = {w.draft_id for w in self.app.winfo_children()
                    if isinstance(w, ComposeWindow) and w.draft_id is not None}
        rows = [r["id"] for r in self.app.db.local_drafts() if r["id"] not in open_ids]
        pending = self.app.db.meta_value(PENDING_KEY)
        if not rows and not pending:
            return
        backend, db = self.app.backend, self.app.db

        def job():
            done_n = 0
            try:
                items = json.loads(db.meta_value(PENDING_KEY) or "[]")
            except ValueError:
                items = []
            left = []
            with backend.folder_lock("DRAFTS"):
                for uid in items:
                    try:
                        backend.delete_permanent([("DRAFTS", uid)])
                    except Exception as e:  # noqa: BLE001
                        if "not found" in str(e).lower() or "bulunamad" in str(e).lower():
                            continue
                        left.append(uid)
                db.set_meta_value(PENDING_KEY, json.dumps(left))
                for mid in rows:
                    raw = db.get_raw(mid)
                    if not raw:
                        continue
                    new = backend.save_draft(raw)
                    if new is not None:
                        db.set_uid(mid, "DRAFTS", new)
                    else:                         # IMAP (UIDPLUS yok): sunucu kopyası eşitlemeyle gelecek
                        db.delete_messages([mid])
                    done_n += 1
            return done_n

        def done(n):
            if n:
                self.app.refresh_folders()
                if self.app.current_folder == "DRAFTS":
                    self.app.load_messages()
            if on_done:
                on_done(n)
        self._run(job, done)
