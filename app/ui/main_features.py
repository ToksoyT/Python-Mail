"""Ana pencerenin gelişmiş özellikleri (MainWindow'a karışım sınıfı olarak eklenir):

bildirimler, komut paleti, sabitleme / erteleme, odaklanmış gelen kutusu, kurallar, otomatik yanıtlar,
geri alınabilir ve zamanlanmış gönderim (Giden Kutusu), tema geçişi.
"""
from __future__ import annotations

import json
import time
import logging
import tkinter as tk
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from tkinter import messagebox

from ..config import APP_NAME
from ..mail_service import extract_attachments, parse_message
from ..rules import apply_rules
from ..utils import display_name, email_of, is_internal
from .features import (DateTimeDialog, OofDialog, RuleEditor, RulesDialog, ShortcutsDialog, TemplatesDialog,
                       human_time, to_db_utc)
from .palette import CommandPalette, fuzzy
from .theme import P, Banner
from .notify import CenterMailAlert, flash_taskbar, play_sound
from .toast import ToastManager
from .send_bar import SendBarStack

log = logging.getLogger(__name__)

TICK_MS = 5_000                 # erteleme / giden kutusu denetimi
DB_FMT = "%Y-%m-%d %H:%M:%S"


def _db_to_local(s: str) -> datetime | None:
    try:
        return datetime.strptime(s, DB_FMT).replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
    except (TypeError, ValueError):
        return None


class FeaturesMixin:
    # ================================================================ ekleri toplu kaydetme
    def _ask_attachment_folder(self, title="Eklerin kaydedileceği klasör"):
        from pathlib import Path
        from tkinter import filedialog
        start = getattr(self, "_last_att_dir", None) or str(Path.home() / "Downloads")
        folder = filedialog.askdirectory(parent=self, title=title, initialdir=start, mustexist=False)
        if folder:
            self._last_att_dir = folder
        return folder or None

    def _attachments_saved(self, folder, saved: int, skipped: list, msgs: int = 0):
        import os
        if skipped:
            self.db.log("ATTACHMENT_BLOCKED", ", ".join(skipped[:10]))
        self.db.log("ATTACHMENT_SAVE_ALL", f"{saved} ek -> {folder}")
        where = f" ({msgs} iletiden)" if msgs > 1 else ""
        self.set_status(f"{saved} ek kaydedildi{where}: {folder}")
        text = folder
        if skipped:
            text += (f"\nGüvenlik politikası gereği {len(skipped)} ek kaydedilmedi: " + ", ".join(skipped[:3])
                     + ("…" if len(skipped) > 3 else ""))
        open_folder = lambda: os.startfile(folder)  # noqa: E731
        if saved or skipped:
            self.toasts.show(f"{saved} ek kaydedildi{where}" if saved else "Ek kaydedilmedi", text,
                             icon_name="download", on_click=open_folder if saved else None,
                             actions=[("Klasörü aç", open_folder)] if saved else None)
        else:
            messagebox.showinfo("Ekleri kaydet", "Seçili iletilerde kaydedilecek ek yok.", parent=self)

    def save_attachment_list(self, atts: list[dict]):
        """Okuma bölmesindeki iletinin tüm ekleri (zaten çözülmüş)."""
        if not atts:
            return
        folder = self._ask_attachment_folder()
        if not folder:
            return
        from ..attachments_save import save_attachments
        blocked = list(self.cfg.company.blocked_extensions)
        self.run_bg(lambda: save_attachments(atts, folder, blocked),
                    lambda r: self._attachments_saved(folder, len(r[0]), r[1]),
                    lambda e: messagebox.showerror("Ekleri kaydet", f"Ekler kaydedilemedi:\n{e}", parent=self),
                    executor=self.local_executor)

    def save_selected_attachments(self):
        """Seçili iletilerin (konuşmalar dahil) tüm ekleri tek klasöre; ayrıştırma ayrı süreçte."""
        ids = self.action_ids()
        if not ids:
            return
        has = {r[0] for r in self.db._all(f"SELECT id FROM messages WHERE has_attachments=1 AND id IN "
                                          f"({self.db._in(ids)})", list(ids))}
        with_att = [i for i in ids if i in has]
        if not with_att:
            messagebox.showinfo("Ekleri kaydet", "Seçili iletilerde ek yok.", parent=self)
            return
        folder = self._ask_attachment_folder()
        if not folder:
            return
        from ..attachments_save import save_message_attachments
        from ..parsing import extract_attachments_isolated
        blocked = list(self.cfg.company.blocked_extensions)
        db = self.db
        self.set_status(f"{len(with_att)} iletinin ekleri kaydediliyor…")
        self.run_bg(lambda: save_message_attachments(db, with_att, folder, blocked, extract_attachments_isolated),
                    lambda r: self._attachments_saved(folder, r[0], r[1], r[2]),
                    lambda e: messagebox.showerror("Ekleri kaydet", f"Ekler kaydedilemedi:\n{e}", parent=self),
                    executor=self.local_executor)

    # ================================================================ kurulum
    def _init_features(self):
        self.toasts = ToastManager(self)
        self.send_bars = SendBarStack(self)
        self._oof = None
        self._oof_banner = None
        self._tick_job = None
        self._outbox_busy: set[int] = set()
        self._undo_toasts: dict[int, object] = {}
        if self.backend is not None:
            self.backend.on_new = self._on_new_mail          # sync iş parçacığında çağrılır
        # uygulama gönderim sırasında kapandıysa: yarıda kalanları "başarısız" yap (çift gönderimi önler)
        try:
            for r in self.db._all("SELECT msg_id FROM outbox WHERE state='sending'"):
                self.db.outbox_set_state(r["msg_id"], "failed",
                                         "Uygulama gönderim sırasında kapandı; ileti gitmiş olabilir. "
                                         "Gönderilmiş Öğeler'i kontrol edip gerekirse yeniden deneyin.")
        except Exception:  # noqa: BLE001
            log.exception("Giden kutusu durumu")
        self.bind("<Control-k>", lambda e: (self.open_palette(), "break")[1])
        self.bind("<Control-K>", lambda e: (self.open_palette(), "break")[1])
        self.bind("<F1>", lambda e: self.show_shortcuts())
        self.bind("<Control-p>", lambda e: (self.toggle_pin(), "break")[1])
        self.bind("<Control-h>", lambda e: (self.snooze_selected(), "break")[1])
        self.after(2000, self._tick)
        self.after(3000, self.repair_previews)
        if not self.demo:
            self.after(4000, self.check_oof)
            self.after(9000, self.sync_pending_rules)

    # ================================================================ önizleme onarımı
    def _palette_categorize(self):
        m = self.category_menu(self)
        x = self.msg_list.winfo_rootx() + 60
        y = self.msg_list.winfo_rooty() + 40
        m.tk_popup(x, y)

    def repair_previews(self):
        """Önizleme algoritması değiştiyse kayıtlı önizleme satırlarını arka planda (ayrı süreçte) yeniden üretir."""
        from ..database import PREVIEW_VERSION
        from ..parsing import make_previews, run_isolated
        db = self.db
        if db.meta_value("preview_version") == PREVIEW_VERSION:
            return

        def job():
            last, changed = 0, 0
            while not getattr(self, "_closing", False):
                rows = db.preview_sources(last)
                if not rows:
                    break
                last = rows[-1][0]
                new = run_isolated(make_previews, [(r[1], r[2]) for r in rows])
                if getattr(self, "_closing", False):      # pencere bu arada kapandı (veritabanı kapalı)
                    return -1
                pairs = [(p, r[0]) for p, r in zip(new, rows) if p is not None and p != r[3]]
                db.update_previews(pairs)
                changed += len(pairs)
            else:
                return -1
            db.set_meta_value("preview_version", PREVIEW_VERSION)
            return changed

        def done(n):
            if n and n > 0 and self.winfo_exists():
                self.load_messages()
        self.run_bg(job, done, lambda e: None, executor=self.local_executor)

    # ================================================================ tema
    def toggle_theme(self):
        self.cfg.ui.theme = "light" if self.cfg.ui.theme == "dark" else "dark"
        self.cfg.save()
        self.reload_ui()

    def reload_ui(self):
        """Arayüzü yeni tema / görünüm ayarlarıyla yeniden kurar (oturum kapatılmaz)."""
        self.reload = True
        self.on_close()

    # ================================================================ bildirimler
    def _on_new_mail(self, local, ids, initial):
        """Eşitleme iş parçacığında: önce kurallar, sonra arayüze bildirim."""
        summary = None
        if local == "INBOX" and not initial:
            try:
                summary = apply_rules(self.db, self.backend, ids, "INBOX")
            except Exception:  # noqa: BLE001
                log.exception("Kurallar uygulanamadı")
        self.run_on_ui(self._after_new_mail, local, ids, initial, summary)

    def _after_new_mail(self, local, ids, initial, summary):
        if ids:
            self.resolve_awaiting_bg()      # gelen iletiler beklenen bir yanıt mı?
            self.wake_att_index()           # yeni eklerin içeriği aranabilir olsun
        if summary and summary.get("moved"):
            self.refresh_folders()
            if self.current_folder in ("INBOX", *summary["moved"].keys()):
                self.load_messages()
        if initial or local != "INBOX":
            return
        rows = [r for r in (self.db.get_message_view(i) for i in ids)
                if r and r["folder"] == "INBOX" and not r["is_read"]]
        if not rows:
            return
        rows.sort(key=lambda r: r["date"] or "", reverse=True)
        r0 = rows[0]
        self.alert_new_mail(rows, on_click=lambda mid=r0["id"]: self._reveal("INBOX", mid))
        if not self.cfg.ui.desktop_notifications:
            return
        for r in rows[:3]:
            self._toast_message(r)
        if len(rows) > 3:
            self.toasts.show(f"{len(rows) - 3} yeni ileti daha", "Gelen Kutusu'nda okunmamış iletileriniz var.",
                             icon_name="mail", on_click=lambda: self._reveal("INBOX"))

    def alert_new_mail(self, rows, on_click=None, account: str = ""):
        """Yeni posta uyarıları (ayarlara göre): ses, ekran ortasında yanıp sönen simge, görev çubuğu."""
        u = self.cfg.ui
        if not rows:
            return
        if u.notify_sound:
            play_sound(u.notify_sound_name, u.notify_sound_file)
        if u.notify_taskbar and self.focus_displayof() is None:
            flash_taskbar(self)
        if u.notify_center:
            r = rows[0]
            who = display_name(r["sender"]) or email_of(r["sender"]) or "(bilinmeyen)"
            a = getattr(self, "_center_alert", None)
            if a is None or not a.winfo_exists():
                a = self._center_alert = CenterMailAlert(self, u.notify_center_seconds)
            a.on_click = (lambda: (self.deiconify(), self.lift(), on_click and on_click()))
            a.show(len(rows), who, r["subject"] or "", account)

    def _toast_message(self, r):
        mid = r["id"]
        who = display_name(r["sender"]) or email_of(r["sender"]) or "(bilinmeyen)"
        text = (r["subject"] or "(Konu yok)") + ("\n" + r["preview"][:110] if r["preview"] else "")
        accent = P.danger if r["importance"] == "high" else None
        self.toasts.show(who, text, avatar=(who, email_of(r["sender"])), accent=accent,
                         on_click=lambda: self._reveal("INBOX", mid),
                         actions=[("Okundu işaretle", lambda: self._set_read_ids([mid], True)),
                                  ("Bayrak", lambda: self._flag_ids([mid], True)),
                                  ("Sil", lambda: self._delete_ids([mid]))])

    def _reveal(self, folder, mid=None):
        try:
            self.deiconify()
            self.lift()
            self.focus_force()
        except tk.TclError:
            pass
        if self.search.get():
            self.search.set("")
        if self.current_folder != folder:
            self.select_folder(folder)
        if mid is not None:
            self.msg_list.select_ids([mid])

    # ---- kimliğe göre işlemler (bildirim düğmeleri, hızlı eylemler)
    def _set_read_ids(self, ids, value):
        rows = self.db.get_meta(ids)
        if not rows:
            return
        self.db.set_read(ids, value)
        for i in ids:
            self.msg_list.update_row(i, unread=not value)
        self.refresh_folders()
        items = self._server_items(rows)
        if items and self.backend:
            self._remote(self.backend.set_flag, items, "\\Seen", value)

    def _flag_ids(self, ids, value):
        rows = self.db.get_meta(ids)
        if not rows:
            return
        self.db.set_flagged(ids, value)
        if not value:                       # bayrak kalkınca son tarih / hatırlatıcı da kalkar
            self.db.clear_followup(ids)
            self._follow_map = self.db.followup_map()
        for i in ids:
            self.msg_list.update_row(i, flagged=value, **({} if value else {"due": "", "overdue": False}))
        if getattr(self.reading, "msg_id", None) in ids and hasattr(self.reading, "update_follow_bar"):
            self.reading.update_follow_bar()
        self.refresh_folders()
        items = self._server_items(rows)
        if items and self.backend:
            self._remote(self.backend.set_flag, items, "\\Flagged", value)

    def _delete_ids(self, ids):
        if ids and all(i in self.msg_list.rows for i in ids):
            self.msg_list.select_ids(ids, notify=False)
            self.delete_selected()
            return
        rows = [r for r in self.db.get_meta(ids) if r["folder"] != "TRASH"]
        if not rows:
            return
        remote = [r for r in rows if r["uid"] is not None]
        if remote:
            if not self.online:
                return
            self.db.delete_messages([r["id"] for r in remote])
            self.run_bg(lambda: self.backend.move(self._server_items(remote), "TRASH"),
                        lambda _: self.sync_folder_bg("TRASH"))
        local = [r["id"] for r in rows if r["uid"] is None]
        if local:
            self.db.move_local(local, "TRASH")
        self.refresh_folders()
        self.load_messages()

    def _quick_action(self, action, mid):
        row = self.msg_list.rows.get(mid)
        if row is None:
            return
        if action == "read":
            self._set_read_ids([mid], bool(row.get("unread")))
        elif action == "flag":
            self._flag_ids([mid], not row.get("flagged"))
        elif action == "pin":
            self._pin_ids([mid], not row.get("pinned"))
        elif action == "delete":
            self._delete_ids([mid])

    # ================================================================ sabitleme / erteleme
    def _pin_ids(self, ids, value):
        self.db.set_pinned(ids, value)
        self.load_messages()
        self.set_status("İleti sabitlendi — listenin en üstünde kalır." if value else "Sabitleme kaldırıldı.")

    def toggle_pin(self):
        ids = self.selected_ids()
        if ids:
            pinned = all(self.msg_list.rows.get(i, {}).get("pinned") for i in ids)
            self._pin_ids(ids, not pinned)

    def snooze_selected(self):
        ids = self.selected_ids()
        if not ids:
            return
        if self.current_folder == "SNOOZED":
            self.unsnooze(ids)
            return
        dlg = DateTimeDialog(self, "Ertele", "snooze",
                             "İleti seçtiğiniz zamana kadar listeden kalkar ve 'Ertelenenler' klasöründe bekler. "
                             "Zamanı gelince okunmamış olarak geri döner ve size bildirilir.")
        if not dlg.result:
            return
        idx = self.msg_list.first_selected_index()
        self.db.set_snooze(ids, to_db_utc(dlg.result))
        self.db.log("SNOOZE", f"{len(ids)} ileti -> {dlg.result:%d.%m.%Y %H:%M}")
        self.reading.clear()
        self.load_messages(keep_selection=False, select_index=idx)
        self.refresh_folders()
        self.toasts.show("İleti ertelendi", f"{len(ids)} ileti {human_time(dlg.result)} geri dönecek.",
                         icon_name="clock", timeout=4000,
                         actions=[("Geri al", lambda: self.unsnooze(ids))])

    def unsnooze(self, ids):
        self.db.set_snooze(ids, None)
        self.refresh_folders()
        self.load_messages()
        self.set_status("Erteleme kaldırıldı.")

    def _check_snoozes(self):
        due = self.db.due_snoozes()
        if not due:
            return
        ids = [r["id"] for r in due]
        self.db.set_snooze(ids, None)
        self._set_read_ids(ids, False)
        self.refresh_folders()
        if self.current_folder in {r["folder"] for r in due} | {"SNOOZED", "UNREAD"}:
            self.load_messages()
        for r in due[:3]:
            who = display_name(r["sender"]) or email_of(r["sender"])
            mid, folder = r["id"], r["folder"]
            self.toasts.show("Ertelenen ileti geri döndü", f"{who}\n{r['subject'] or '(Konu yok)'}",
                             icon_name="clock", on_click=lambda m=mid, f=folder: self._reveal(f, m))

    # ================================================================ kurallar
    def open_rules(self):
        RulesDialog(self)

    def create_rule_from_selected(self):
        row = self._target_row()
        if not row:
            return
        addr = email_of(row["sender"])
        RuleEditor(self, {"name": f"{display_name(row['sender']) or addr} iletileri", "field": "from_addr",
                          "value": row["sender"] if "<" in (row["sender"] or "") else addr, "action": "move", "enabled": 1, "stop": 1})

    def run_rules_now(self):
        ids = [r["id"] for r in self.db.list_messages("INBOX", limit=5000)]
        if not ids:
            return
        backend = self.backend if self.online else None
        if self.backend is not None and backend is None and not self.ensure_password():
            return
        backend = self.backend if self.online else None
        self.set_status("Kurallar Gelen Kutusu'na uygulanıyor...")

        def done(summary):
            moved = sum(summary["moved"].values())
            self.refresh_folders()
            self.load_messages()
            self.set_status("Kural eşleşmesi yok." if not summary["applied"] else
                            f"{summary['applied']} kural eylemi uygulandı" + (f", {moved} ileti taşındı." if moved
                                                                              else "."))
            self.toasts.show("Kurallar uygulandı", self.status_var.get(), icon_name="rules", timeout=4000)
        self.run_bg(lambda: apply_rules(self.db, backend, ids, "INBOX", include_server=True), done,
                    lambda e: messagebox.showerror("Kurallar", str(e), parent=self),
                    executor=self.sync_executor)

    # ---- sunucu kuralları (Exchange / Microsoft 365)
    @property
    def server_rules_ok(self) -> bool:
        return bool(not self.demo and self.backend is not None and self.backend.supports_server_rules)

    def _confirm_rule_blob(self) -> bool:
        return messagebox.askyesno(
            "Sunucu kuralı",
            "Posta kutunuzda Outlook'un kural kaydı bulunuyor. Kuralı sunucuya yazmak için bu kaydın "
            "sıfırlanması gerekiyor.\n\n"
            "• Outlook'taki sunucu kuralları korunur.\n"
            "• Ancak Outlook'ta 'yalnızca bu bilgisayarda' çalışan (istemci tarafı) kurallarınız varsa "
            "bunlar silinir.\n\n"
            "Devam edilsin mi? (Hayır derseniz kural yalnızca bu uygulamada çalışır.)",
            icon="warning", parent=self)

    def push_rule(self, rule_id, on_done=None, force=False):
        """Kuralı sunucuya yazar (oluştur / güncelle). Başarısız olursa kural yerelde çalışmaya devam eder."""
        from ..backend_base import RuleBlobExists
        if not self.server_rules_ok or not self.ensure_password():
            return

        def task():
            r = self.db.get_rule(rule_id)
            if r is None:
                return None
            r = dict(r)
            r["server_id"] = self.backend.save_server_rule(r, force=force)
            self.db.save_rule(r)
            return r

        def done(r):
            if r is not None:
                self.db.log("RULE_SERVER", f"{r['name']} sunucuya kaydedildi")
                self.set_status(f"'{r['name']}' kuralı Exchange sunucusuna kaydedildi — artık uygulama kapalıyken "
                                "de çalışır.")
            if on_done:
                on_done()

        def error(e):
            if isinstance(e, RuleBlobExists) and not force:
                if self._confirm_rule_blob():
                    self.push_rule(rule_id, on_done, force=True)
                    return
                r = self.db.get_rule(rule_id)
                if r is not None:          # kullanıcı istemedi: kural yerel kalır
                    r = dict(r)
                    r.update(server=0, server_id=None)
                    self.db.save_rule(r)
            else:
                messagebox.showerror("Sunucu kuralı", f"Kural sunucuya kaydedilemedi:\n{e}\n\nKural şimdilik bu "
                                                      "uygulama açıkken çalışacak; bir sonraki açılışta yeniden "
                                                      "denenecek.", parent=self)
            if on_done:
                on_done()
        self.run_bg(task, done, error)

    def remove_server_rule(self, server_id, on_done=None, force=False):
        from ..backend_base import RuleBlobExists
        if not server_id or not self.server_rules_ok or not self.ensure_password():
            return

        def error(e):
            if isinstance(e, RuleBlobExists) and not force and self._confirm_rule_blob():
                self.remove_server_rule(server_id, on_done, force=True)
                return
            messagebox.showerror("Sunucu kuralı", f"Kural sunucudan silinemedi:\n{e}\n\nOutlook'tan "
                                                  "(Kurallar ve Uyarılar) silebilirsiniz.", parent=self)
            if on_done:
                on_done()
        self.run_bg(lambda: self.backend.delete_server_rule(server_id, force=force),
                    lambda _: on_done and on_done(), error)

    def set_server_rule_enabled(self, server_id, enabled, on_done=None, force=False):
        """Outlook'ta oluşturulmuş (uygulamaya bağlı olmayan) sunucu kuralını açar / kapatır."""
        from ..backend_base import RuleBlobExists
        if not self.server_rules_ok or not self.ensure_password():
            return

        def done(_):
            self.db.log("RULE_SERVER", f"Sunucu kuralı {'etkinleştirildi' if enabled else 'devre dışı bırakıldı'}")
            self.set_status("Sunucu kuralı " + ("etkinleştirildi." if enabled else "devre dışı bırakıldı."))
            if on_done:
                on_done()

        def error(e):
            if isinstance(e, RuleBlobExists) and not force and self._confirm_rule_blob():
                self.set_server_rule_enabled(server_id, enabled, on_done, force=True)
                return
            if not isinstance(e, RuleBlobExists):
                messagebox.showerror("Sunucu kuralı", f"Kural güncellenemedi:\n{e}", parent=self)
            if on_done:
                on_done()
        self.run_bg(lambda: self.backend.set_server_rule_enabled(server_id, enabled, force=force), done, error)

    def sync_pending_rules(self):
        """Açılışta: sunucuya yazılamamış ('bekliyor') veya sunucudan silinmiş kuralları yeniden yazar.
        Kullanıcıya soru sorulmaz; Outlook kural kaydı engeli varsa kural yerel kalır."""
        if not self.server_rules_ok or not self.online:
            return
        if not any(r["server"] for r in self.db.list_rules()):
            return
        from ..backend_base import RuleBlobExists

        def task():
            on_server = {r["id"] for r in self.backend.list_server_rules()}
            pushed = 0
            for r in self.db.list_rules():
                r = dict(r)
                if not r["server"] or (r["server_id"] and r["server_id"] in on_server):
                    continue
                r["server_id"] = None        # sunucuda yok: yeniden oluştur (o zamana dek yerelde çalışır)
                try:
                    r["server_id"] = self.backend.save_server_rule(r)
                    pushed += 1
                except RuleBlobExists:
                    pass
                except Exception as e:  # noqa: BLE001
                    log.info("Kural sunucuya yazılamadı (%s): %s", r["name"], e)
                self.db.save_rule(r)
            return pushed

        self.run_bg(task, lambda n: n and log.info("%s kural sunucuya yazıldı", n),
                    lambda e: log.info("Sunucu kuralları denetlenemedi: %s", e), executor=self.dir_executor)

    # ================================================================ otomatik yanıtlar
    def open_oof(self):
        OofDialog(self)

    def check_oof(self):
        if self.demo or not self.backend or not self.backend.supports_oof or not self.online:
            return

        def done(d):
            self._oof = d
            self.set_oof_state(d.get("state", "off"), d.get("end"))
        self.run_bg(self.backend.get_oof, done, lambda e: log.info("OOF okunamadı: %s", e),
                    executor=self.dir_executor)

    def set_oof_state(self, state, end=None):
        if self._oof is not None:
            self._oof["state"] = state
        if self._oof_banner is not None:
            self._oof_banner.destroy()
            self._oof_banner = None
        if state == "off":
            return
        text = "OTOMATİK YANITLAR AÇIK — size yazanlara otomatik yanıt gönderiliyor"
        if state == "scheduled" and end is not None:
            try:
                text += f" ({end.astimezone().strftime('%d.%m.%Y %H:%M')} tarihine kadar)"
            except (AttributeError, ValueError):
                pass
        self._oof_banner = Banner(self.list_frame, text + ".", "info",
                                  ("Kapat", self.turn_off_oof))
        self._oof_banner.pack(fill="x", before=self.list_head)

    def turn_off_oof(self):
        if not self.backend or not self.ensure_password():
            return
        d = dict(self._oof or {})
        d.update(state="off", internal=d.get("internal") or "", external=d.get("external") or "")

        def done(_):
            self.db.log("OOF", "kapatıldı")
            self.set_oof_state("off")
            self.toasts.show("Otomatik yanıtlar kapatıldı", "", icon_name="plane", timeout=3000)
        self.run_bg(lambda: self.backend.set_oof(d), done,
                    lambda e: messagebox.showerror("Otomatik yanıtlar", str(e), parent=self))

    # ================================================================ giden kutusu
    def queue_outgoing(self, raw: bytes, recipients, send_at=None, delay=0, draft_id=None, draft_uid=None,
                       attachments=0):
        info = parse_message(raw)
        info.update(folder="OUTBOX", is_read=1)
        mid = self.db.insert_message(info)
        if not mid:
            messagebox.showerror(APP_NAME, "İleti Giden Kutusu'na eklenemedi.", parent=self)
            return
        when = send_at or (datetime.now() + timedelta(seconds=delay))
        self.db.outbox_add(mid, to_db_utc(when), list(recipients), draft_id, draft_uid, attachments)
        self.refresh_folders()
        if self.current_folder == "OUTBOX":
            self.load_messages()
        subject = info.get("subject") or "(Konu yok)"
        if send_at:
            self.db.log("SEND_SCHEDULED", f"{subject} -> {send_at:%d.%m.%Y %H:%M}")
            self.toasts.show("Gönderim zamanlandı", f"{subject}\n{human_time(send_at)} gönderilecek.",
                             icon_name="clock", timeout=6000,
                             actions=[("Giden Kutusu'nu aç", lambda: self._reveal("OUTBOX", mid)),
                                      ("İptal et ve düzenle", lambda: self.cancel_outgoing(mid))])
            self.set_status(f"Zamanlandı: {subject} — {human_time(send_at)}")
        else:
            self.send_bars.add(mid, subject, info.get("to_addrs") or list(recipients), delay)
            self.set_status(f"Gönderiliyor: {subject} — geri almak için {delay} sn")
            self._outbox_job = self.after(int(delay * 1000) + 50, self._tick_outbox)

    def _send_now(self, mid):
        self.db._exec("UPDATE outbox SET send_at=? WHERE msg_id=?", ("2000-01-01 00:00:00", mid))
        self._tick_outbox()

    def cancel_outgoing(self, mid):
        ob = self.db.outbox_get(mid)
        row = self.db.get_message(mid)
        if ob is None or row is None:
            self.set_status("İleti zaten gönderildi; geri alınamaz.")
            return
        if ob["state"] == "sending" or mid in self._outbox_busy:
            self.set_status("İleti şu anda gönderiliyor; geri alınamaz.")
            return
        self._close_undo_toast(mid)
        self.db.outbox_remove(mid)
        self.db.remove_awaiting_msgid(row["message_id"])     # gönderilmedi: yanıt beklemesi de iptal
        atts = [{"filename": a["filename"], "data": a["data"], "content_type": a["content_type"], "size": a["size"]}
                for a in extract_attachments(row["raw"])]
        self.db.delete_messages([mid])
        self.db.log("SEND_UNDONE", row["subject"] or "")
        self.refresh_folders()
        if self.current_folder == "OUTBOX":
            self.load_messages()
        from .compose import ComposeWindow
        draft_uid = ob["draft_uid"]
        if draft_uid is not None and str(draft_uid).isdigit():
            draft_uid = int(draft_uid)
        ComposeWindow(self, to=row["to_addrs"], cc=row["cc_addrs"], bcc=row["bcc_addrs"], subject=row["subject"],
                      body=row["body_text"], attachments=atts, in_reply_to=row["in_reply_to"],
                      references=row["references_hdr"], importance=row["importance"],
                      classification=row["classification"] or "Genel", draft_id=ob["draft_id"],
                      draft_uid=draft_uid, source_html=row["body_html"] or None, source_raw=row["raw"])
        self.set_status("Gönderim geri alındı — ileti düzenlemeye açıldı.")

    def _pending_sends_block_close(self) -> bool:
        """Çıkışta / hesap değişiminde geri alma süresi dolmamış ileti varsa sorar. True: kapanış ertelendi."""
        if getattr(self, "reload", False):        # arayüz yenileme: aynı veritabanı, yeni pencere gönderir
            return False
        if getattr(self, "_close_after_send", False):
            return True
        try:
            pending = self.send_bars.pending()
        except Exception:  # noqa: BLE001
            return False
        if not pending:
            return False
        from .send_bar import ask_pending_close
        choice = ask_pending_close(self, len(pending))
        if choice is None:
            self.relogin = False
            self.next_account = None
            return True
        if choice == "leave":
            return False
        self._close_after_send = True
        for mid in pending:
            bar = self.send_bars.get(mid)
            if bar is not None and bar.state == "pending":
                self.send_bars.send_now(mid)
        self.set_status("İletiler gönderiliyor; gönderim bitince devam edilecek…")
        deadline = time.monotonic() + 60

        def wait():
            if not self.winfo_exists():
                return
            if self.send_bars.pending() and time.monotonic() < deadline:
                self.after(250, wait)
                return
            self._close_after_send = False
            failed = [m for m in pending if (b := self.send_bars.get(m)) is not None and b.state == "failed"]
            if failed or self.send_bars.pending():
                self.set_status("İleti gönderilemedi; kapatma iptal edildi. Giden Kutusu'nu kontrol edin.")
                self.relogin = False
                self.next_account = None
                return
            self._close_confirmed = True
            self.on_close()
        self.after(250, wait)
        return True

    def retry_outgoing(self, mid):
        if self.db.outbox_get(mid) is None:
            return
        self.db._exec("UPDATE outbox SET state='pending', error='', send_at=? WHERE msg_id=?",
                      ("2000-01-01 00:00:00", mid))
        if self.reading.msg_id == mid:
            self.reading.msg_id = None
        bar = self.send_bars.get(mid)
        if bar is not None:
            bar.retry()
        self._tick_outbox()

    def _close_undo_toast(self, mid):
        self.send_bars.remove(mid)
        t = self._undo_toasts.pop(mid, None)
        if t is not None:
            try:
                if t.winfo_exists():
                    t.close()
            except tk.TclError:
                pass

    def _tick_outbox(self):
        for ob in self.db.outbox_due():
            mid = ob["msg_id"]
            if mid in self._outbox_busy:
                continue
            if not self.demo and not self.online:
                self.db.outbox_set_state(mid, "failed", "Çevrimdışı: sunucuya bağlanılamadı.")
                self._refresh_outbox_view(mid)
                bar = self.send_bars.get(mid)
                if bar is not None:
                    bar.failed("Çevrimdışı: sunucuya bağlanılamadı.", on_retry=lambda m=mid: self.retry_outgoing(m),
                               on_open=lambda m=mid: self._reveal("OUTBOX", m))
                continue
            self._dispatch(ob)

    def _dispatch(self, ob):
        mid = ob["msg_id"]
        raw = self.db.get_raw(mid)
        if raw is None:
            self.db.outbox_remove(mid)
            return
        self._outbox_busy.add(mid)
        bar = self.send_bars.get(mid)
        if bar is not None:
            bar.sending()
        t = self._undo_toasts.pop(mid, None)
        if t is not None and t.winfo_exists():
            t.close()
        self.db.outbox_set_state(mid, "sending")
        recipients = json.loads(ob["recipients"] or "[]")
        if self.demo:
            self.after(300, lambda: self._sent_ok(ob, raw, recipients, [], False))
            return
        backend = self.backend
        msg = message_from_bytes(raw, policy=policy.default)
        self.set_status("Giden Kutusu: ileti gönderiliyor...")
        self.run_bg(lambda: backend.send(msg, recipients),
                    lambda warnings: self._sent_ok(ob, raw, recipients, warnings, backend.saves_sent_copy),
                    lambda e: self._sent_fail(ob, e))

    def _sent_ok(self, ob, raw, recipients, warnings, server_copy):
        mid = ob["msg_id"]
        self._outbox_busy.discard(mid)
        self.db.outbox_remove(mid)
        if server_copy:
            self.db.delete_messages([mid])
            self.sync_folder_bg("SENT")
        else:
            self.db.move_local([mid], "SENT")
        if ob["draft_id"]:
            self.db.delete_messages([ob["draft_id"]])
            if ob["draft_uid"] is not None and self.backend:
                uid = ob["draft_uid"]
                self._remote(self.backend.delete_permanent, [("DRAFTS", int(uid) if str(uid).isdigit() else uid)])
        self.db.bump_usage(recipients)
        info = parse_message(raw) if raw else {}
        ext = [a for a in recipients if not is_internal(a, self.cfg.company.internal_domains)]
        self.db.log("SEND", f"Konu: {info.get('subject', '')} | Alıcı: {len(recipients)} (dış: {len(ext)}) | "
                            f"Ek: {ob['attachments']}" + (" | DEMO" if self.demo else "") + " | Giden Kutusu")
        self.refresh_folders()
        if self.current_folder in ("OUTBOX", "SENT", "DRAFTS"):
            self.load_messages()
        subject = info.get("subject") or "(Konu yok)"
        self.set_status(f"İleti gönderildi: {subject}")
        bar = self.send_bars.get(mid)
        if bar is not None:
            bar.sent(on_view=(lambda: self._reveal("SENT")) if server_copy else (lambda: self._reveal("SENT", mid)))
        else:
            self.toasts.show("İleti gönderildi", subject, icon_name="send", timeout=3500, accent=P.success)
        if warnings:
            messagebox.showwarning("Gönderildi (uyarılarla)", "\n".join(warnings), parent=self)

    def _sent_fail(self, ob, e):
        mid = ob["msg_id"]
        self._outbox_busy.discard(mid)
        self.db.outbox_set_state(mid, "failed", str(e)[:500])
        self.db.log("SEND_FAILED", f"Giden Kutusu #{mid}: {e}")
        self._refresh_outbox_view(mid)
        bar = self.send_bars.get(mid)
        if bar is not None:
            bar.failed(e, on_retry=lambda: self.retry_outgoing(mid), on_open=lambda: self._reveal("OUTBOX", mid))
            return
        self.toasts.show("İleti gönderilemedi", f"{e}\nİleti Giden Kutusu'nda bekliyor.", icon_name="warning",
                         accent=P.danger, timeout=0,
                         actions=[("Giden Kutusu'nu aç", lambda: self._reveal("OUTBOX", mid)),
                                  ("Yeniden dene", lambda: self.retry_outgoing(mid))])

    def _refresh_outbox_view(self, mid):
        self.refresh_folders()
        if self.current_folder == "OUTBOX":
            self.load_messages()
            if self.reading.msg_id == mid:
                row = self.db.get_message_view(mid)
                if row:
                    self.reading.show(row)

    # ================================================================ periyodik denetim
    def _tick(self):
        self._tick_job = None
        try:
            self._check_snoozes()
            self._tick_outbox()
            self._check_followups()
            self._att_tick()
        except Exception:  # noqa: BLE001
            log.exception("Periyodik denetim")
        self._tick_job = self.after(TICK_MS, self._tick)

    # ================================================================ komut paleti
    def open_palette(self):
        CommandPalette(self, self._palette_items)

    def _palette_items(self, q):
        cmds = [
            ("add", "Yeni e-posta", "Ctrl+N", self.new_mail),
            ("sync", "Gönder / Al", "F9", self.sync),
            ("reply", "Yanıtla", "Ctrl+R", lambda: self.reply()),
            ("reply_all", "Tümünü yanıtla", "Ctrl+Shift+R", lambda: self.reply(reply_all=True)),
            ("forward", "İlet", "Ctrl+F", lambda: self.forward()),
            ("pin", "Sabitle / sabitlemeyi kaldır", "Ctrl+P", self.toggle_pin),
            ("clock", "Ertele...", "Ctrl+H", self.snooze_selected),
            ("flag", "Bayrak ekle / kaldır", "Insert", self.toggle_flag),
            ("flag", "Takip: Yarın", "", lambda: self.flag_with("tomorrow")),
            ("flag", "Takip: Gelecek hafta", "", lambda: self.flag_with("next_week")),
            ("bell", "Hatırlatıcı ekle...", "", self.add_reminder),
            ("check", "Takibi tamamlandı olarak işaretle", "", self.complete_flag),
            ("stopwatch", "Yanıt beklenen iletiler", "", self.open_awaiting),
            ("read", "Okundu / okunmadı", "Ctrl+Q", self.toggle_read),
            ("archive", "Arşivle", "Backspace", lambda: self.move_selected("ARCHIVE")),
            ("delete", "Sil", "Del", self.delete_selected),
            ("rules", "Kurallar...", "Araçlar", self.open_rules),
            ("rules", "Göndericiden kural oluştur...", "", self.create_rule_from_selected),
            ("signature", "İmzalar...", "Araçlar", self.open_signatures),
            ("tag", "Kategorize et...", "İleti", self._palette_categorize),
            ("tag", "Yeni kategori...", "İleti", lambda: self.new_category(self.action_ids())),
            ("conversation", "Konuşma görünümünü aç / kapat", "Görünüm", lambda: self.toggle_conversation_view()),
            ("template", "Hızlı metinler...", "Araçlar", lambda: TemplatesDialog(self)),
            ("plane", "Otomatik yanıtlar (ofis dışında)...", "Araçlar", self.open_oof),
            ("people", "Adres defteri", "Ctrl+Shift+B", self.open_address_book),
            ("moon" if self.cfg.ui.theme == "light" else "sun",
             "Koyu temaya geç" if self.cfg.ui.theme == "light" else "Açık temaya geç", "Görünüm", self.toggle_theme),
            ("settings", "Ayarlar", "", self.open_settings),
            ("keyboard", "Klavye kısayolları", "F1", self.show_shortcuts),
            ("history", "Denetim kaydı", "", self._open_audit),
            *self._account_palette_items(),
        ]
        folders = [("folder", f"Klasöre git: {name}", "Klasör", lambda k=key: self.select_folder(k))
                   for key, name, _ in self._folder_tree()]
        folders += [("folder", f"Klasöre git: {self.folder_label(k)}", "Klasör", lambda k=k: self.select_folder(k))
                    for k in ("OUTBOX", "SNOOZED", "UNREAD", "FLAGGED")]
        if not q:
            return cmds[:9]
        out = [c for c in cmds + folders if fuzzy(q, c[1])]
        if len(q) >= 2:
            for d in self.db.list_directory(q, limit=4) if hasattr(self.db, "list_directory") else []:
                out.append(("contact", f"E-posta yaz: {d['name'] or d['email']}", d["email"],
                            lambda a=d["email"]: self.new_mail(to=a)))
            out.append(("search", f"Postada ara: {q}", "Enter", lambda: self._palette_search(q)))
        return out

    def _palette_search(self, q):
        self.search.set(q)
        self.search.entry.focus_set()

    def _open_audit(self):
        from .dialogs import AuditLogWindow
        AuditLogWindow(self)

    def show_shortcuts(self):
        ShortcutsDialog(self)
