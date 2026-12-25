"""Takip bayrakları (Bugün / Yarın / Bu hafta…), hatırlatıcılar ve 'yanıt bekleniyor' uyarıları.

MainWindow'a karışım (mixin) olarak eklenir. Bayrağın kendisi sunucuyla eşitlenir (messages.is_flagged);
son tarih ve hatırlatıcı yerel olarak 'followups' tablosunda tutulur. Denetim periyodik _tick içinde yapılır;
sorgular küçük ve indeksli tablolardadır, yanıt araması arka planda çalışır.
"""
from __future__ import annotations

import ctypes
import logging
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import ttk

from .. import followup
from ..utils import display_name, email_of
from .features import DateTimeDialog, human_time, to_db_utc
from .theme import F, P, IconButton, icon

log = logging.getLogger(__name__)
FOLLOW_CHECK_MS = 30_000           # yanıt bekleyenlerin denetim aralığı


def _local(s):
    from .main_features import _db_to_local
    return _db_to_local(s) if s else None


def flash_taskbar(win):
    """Pencere odakta değilse görev çubuğu düğmesini yanıp söndürür (Windows)."""
    try:
        if win.focus_displayof() is not None:
            return

        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint),
                        ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)   # ALL | TIMERNOFG
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
    except Exception:  # noqa: BLE001
        pass


class FollowupMixin:
    _follow_map: dict = {}
    _await_job = None
    _await_busy = False
    _await_last = -1e9

    # ================================================================ bayrak menüsü
    def fill_flag_menu(self, m: tk.Menu):
        """Bayrak düğmesi / sağ tık 'Takip' menüsü — tarihler her açılışta yeniden hesaplanır."""
        m.delete(0, "end")
        for key, label, due, _remind in followup.flag_options():
            extra = f"   —  {due:%d.%m %H:%M}" if due else ""
            m.add_command(label=label + extra, command=lambda k=key: self.flag_with(k))
        m.add_command(label="Özel tarih...", command=self.flag_custom)
        m.add_separator()
        m.add_command(label="Hatırlatıcı ekle...", command=self.add_reminder)
        m.add_command(label="Tamamlandı olarak işaretle", command=self.complete_flag)
        m.add_command(label="Bayrağı kaldır", command=lambda: self.clear_flag())

    def fill_await_menu(self, m: tk.Menu):
        m.delete(0, "end")
        for label, delta in followup.AWAIT_OPTIONS:
            m.add_command(label=f"{label} içinde yanıt gelmezse hatırlat",
                          command=lambda d=delta: self.await_selected(d))
        m.add_command(label="Özel tarih...", command=lambda: self.await_selected(None))
        m.add_separator()
        m.add_command(label="Yanıt beklenen iletiler...", command=self.open_awaiting)

    def _flag_targets(self):
        ids = self.selected_ids()
        if not ids:
            self.set_status("Önce bir ileti seçin.")
        return ids

    def flag_with(self, key, ids=None):
        ids = ids or self._flag_targets()
        if not ids:
            return
        label, due, remind = followup.option(key)
        self._apply_flag(ids, due, remind)
        when = f" — hatırlatma {human_time(remind)}" if remind else ""
        self.set_status(f"Takip: {label.split(' (')[0]}{when}")

    def flag_custom(self):
        ids = self._flag_targets()
        if not ids:
            return
        dlg = DateTimeDialog(self, "Takip tarihi", "snooze",
                             "İleti bayraklanır; seçtiğiniz zamanda size hatırlatılır (uygulama açıkken).")
        if dlg.result:
            self._apply_flag(ids, dlg.result, dlg.result)
            self.set_status(f"Takip: {human_time(dlg.result)} hatırlatılacak.")

    def add_reminder(self):
        ids = self._flag_targets()
        if not ids:
            return
        dlg = DateTimeDialog(self, "Hatırlatıcı ekle", "snooze",
                             "Seçtiğiniz zamanda bu ileti için bildirim alırsınız. İleti bayraklanır.")
        if not dlg.result:
            return
        self._flag_ids(ids, True)
        self.db.set_followup(ids, None, to_db_utc(dlg.result), keep_due=True)
        self._refresh_follow(ids)
        self.set_status(f"Hatırlatıcı: {human_time(dlg.result)}")

    def _apply_flag(self, ids, due, remind):
        self._flag_ids(ids, True)
        self.db.set_followup(ids, to_db_utc(due) if due else None, to_db_utc(remind) if remind else None)
        self._refresh_follow(ids)

    def complete_flag(self, ids=None):
        ids = ids or self._flag_targets()
        if not ids:
            return
        self.clear_flag(ids)
        self.db.log("FLAG_DONE", f"{len(ids)} ileti")
        self.set_status("Takip tamamlandı." if len(ids) == 1 else f"{len(ids)} iletinin takibi tamamlandı.")

    def clear_flag(self, ids=None):
        ids = ids or self._flag_targets()
        if not ids:
            return
        self._flag_ids(ids, False)
        self.db.clear_followup(ids)
        self._refresh_follow(ids)

    def _refresh_follow(self, ids=()):
        """Liste satırlarındaki son tarih etiketlerini günceller (tüm listeyi yeniden yüklemeden)."""
        self._follow_map = self.db.followup_map()
        for i in ids:
            if i in self.msg_list.rows:
                self.msg_list.update_row(i, **self.follow_fields(i))
        if getattr(self.reading, "msg_id", None) in ids:
            self.reading.update_follow_bar()

    def follow_fields(self, mid) -> dict:
        due_s = (self._follow_map.get(mid) or (None, None))[0]
        label, overdue = followup.due_label(_local(due_s))
        return {"due": label, "overdue": overdue}

    def follow_info(self, mid) -> str:
        """Okuma bölmesindeki takip şeridi metni ('' = takip yok)."""
        f = self.db.get_followup(mid)
        if not f:
            return ""
        parts = []
        due, rem = _local(f["due_at"]), _local(f["remind_at"])
        if due:
            label, overdue = followup.due_label(due)
            parts.append(("Son tarih geçti: " if overdue and due.date() < datetime.now().date() else "Son tarih: ")
                         + human_time(due))
        if rem and not f["notified"]:
            parts.append("Hatırlatma: " + human_time(rem))
        return "  •  ".join(parts)

    # ================================================================ periyodik denetim
    def _check_followups(self):
        due = self.db.due_reminders()
        if due:
            self.db.mark_reminded([r["mid"] for r in due])
            for r in due[:4]:
                self._toast_reminder(r)
            if len(due) > 4:
                self.toasts.show(f"{len(due) - 4} takip hatırlatıcısı daha", "Bayraklı klasörüne bakın.",
                                 icon_name="flag", on_click=lambda: self._reveal("FLAGGED"))
            flash_taskbar(self)
            self._refresh_follow([r["mid"] for r in due])
        import time
        now = time.monotonic()
        if self._await_job is None and not self._await_busy and now - self._await_last >= FOLLOW_CHECK_MS / 1000:
            self._await_last = now
            self._await_job = self.after(1500, self._check_awaiting)

    def _toast_reminder(self, r):
        mid, folder = r["mid"], r["folder"]
        who = display_name(r["sender"]) or email_of(r["sender"]) or ""
        due = _local(r["due_at"])
        text = f"{who}\n{r['subject'] or '(Konu yok)'}"
        overdue = bool(due and due < datetime.now())
        if due:
            text += f"\n{'Son tarih geçti' if overdue else 'Son tarih'}: {human_time(due)}"
        self.toasts.show("Takip hatırlatıcısı", text, icon_name="flag", timeout=0,
                         accent=P.danger if overdue else None,
                         on_click=lambda: self._reveal(folder, mid),
                         actions=[("Aç", lambda: self._reveal(folder, mid)),
                                  ("1 saat ertele", lambda: self._remind_later(mid, timedelta(hours=1))),
                                  ("Yarın", lambda: self._remind_later(mid, None)),
                                  ("Tamamlandı", lambda: self.complete_flag([mid]))])

    def _remind_later(self, mid, delta):
        when = datetime.now() + delta if delta else followup.option("tomorrow")[2]
        self.db.set_followup([mid], None, to_db_utc(when), keep_due=True)
        self._refresh_follow([mid])
        self.set_status(f"Hatırlatma ertelendi: {human_time(when)}")

    # ---- yanıt bekleniyor
    def _my_addrs(self) -> set[str]:
        out = {(self.cfg.my_address or "").lower()}
        try:
            out |= {(a.email or "").lower() for a in self.cfg.all_accounts()}
        except Exception:  # noqa: BLE001
            pass
        out.discard("")
        return out

    def _check_awaiting(self):
        """Süresi dolan 'yanıt bekleniyor' kayıtları: arka planda yanıt aranır, yoksa uyarı gösterilir."""
        self._await_job = None
        if self._await_busy:
            return
        rows = self.db.awaiting_due()
        if not rows:
            return
        self._await_busy = True
        mine = self._my_addrs()

        def job():
            return [(r, self.db.find_reply(r, mine)) for r in rows]

        def done(res):
            self._await_busy = False
            for r, reply_mid in res:
                if reply_mid:
                    self.db.set_awaiting(r["id"], state="replied", replied_mid=reply_mid)
                else:
                    self.db.set_awaiting(r["id"], notified=1)
                    self._toast_no_reply(r)
            if any(not m for _r, m in res):
                flash_taskbar(self)

        def fail(e):
            self._await_busy = False
            log.warning("Yanıt bekleyen denetimi: %s", e)
        self.run_bg(job, done, fail, executor=self.local_executor)

    def resolve_awaiting_bg(self):
        """Yeni posta geldiğinde açık beklemeleri sessizce 'yanıtlandı' yapar (uyarı zamanı gelmeden)."""
        rows = self.db.awaiting_open()
        if not rows or self._await_busy:
            return
        mine = self._my_addrs()
        self._await_busy = True

        def job():
            return [(r["id"], self.db.find_reply(r, mine)) for r in rows]

        def done(res):
            self._await_busy = False
            n = 0
            for aid, reply_mid in res:
                if reply_mid:
                    self.db.set_awaiting(aid, state="replied", replied_mid=reply_mid)
                    n += 1
            if n:
                self.set_status(f"Yanıt beklenen {n} iletiye yanıt geldi.")

        def fail(_e):
            self._await_busy = False
        self.run_bg(job, done, fail, executor=self.local_executor)

    def _toast_no_reply(self, r):
        aid = r["id"]
        sent = _local(r["sent_at"])
        who = ", ".join(display_name(x) or email_of(x) for x in (r["recipients"] or "").split(";") if x.strip())
        text = f"{r['subject'] or '(Konu yok)'}\nAlıcı: {who[:80]}" + (f"\nGönderim: {human_time(sent)}" if sent else "")
        self.toasts.show("Yanıt gelmedi", text, icon_name="stopwatch", timeout=0,
                         actions=[("Hatırlatma yaz", lambda: self.write_nudge(aid)),
                                  ("1 gün ertele", lambda: self._await_later(aid, timedelta(days=1))),
                                  ("Takibi bırak", lambda: self.db.set_awaiting(aid, state="done"))])

    def _await_later(self, aid, delta):
        when = followup.await_due(datetime.now(), delta)
        self.db.set_awaiting(aid, due_at=to_db_utc(when), notified=0)
        self.set_status(f"Yanıt beklemesi ertelendi: {human_time(when)}")

    def write_nudge(self, aid):
        """Yanıt gelmeyen ileti için hatırlatma: gönderilmiş iletiye 'tümünü yanıtla' (alıntılı) açılır."""
        r = self.db._one("SELECT * FROM awaiting WHERE id=?", (aid,))
        if not r:
            return
        sent = self.db._one("SELECT id FROM messages WHERE message_id=? AND folder='SENT' LIMIT 1",
                            (r["message_id"],)) if r["message_id"] else None
        if sent:
            row = self.db.get_message(sent[0])
            self.reply(row=row, reply_all=True)
        else:                                   # gönderilmiş kopya yerelde yok: yeni ileti
            from ..utils import REPLY_PREFIXES, prefixed_subject
            from .compose import ComposeWindow
            ComposeWindow(self, to=r["recipients"], subject=prefixed_subject(r["subject"], "YNT:", REPLY_PREFIXES),
                          in_reply_to=r["message_id"], references=r["message_id"],
                          signature=self._default_sig("reply"))
        self.db.set_awaiting(aid, state="done")

    def await_selected(self, delta):
        """Seçili (gönderilmiş) ileti için yanıt beklemeye başla."""
        ids = self._flag_targets()
        if not ids:
            return
        if delta is None:
            dlg = DateTimeDialog(self, "Yanıt bekle", "schedule",
                                 "Bu zamana kadar yanıt gelmezse size hatırlatılır.")
            if not dlg.result:
                return
            due = dlg.result
        else:
            due = None
        n = 0
        for mid in ids:
            row = self.db.get_message(mid)
            if not row or not row["message_id"]:
                continue
            sent = _local(row["date"]) or datetime.now()
            when = due or followup.await_due(max(sent, datetime.now() - timedelta(days=60)), delta)
            if when <= datetime.now() and due is None:
                when = followup.await_due(datetime.now(), delta)
            rcpt = [x for x in (row["to_addrs"] or "").split(",") if x.strip()]
            self.db.add_awaiting(row["message_id"], row["subject"], rcpt, row["date"], to_db_utc(when))
            n += 1
        if n:
            self.set_status(f"Yanıt bekleniyor: {n} ileti — yanıt gelmezse {human_time(when)} hatırlatılacak.")
        else:
            self.set_status("Bu ileti için yanıt takibi başlatılamadı (Message-ID yok).")

    def register_awaiting(self, message_id, subject, recipients, sent_local: datetime, delta_or_due):
        """Yeni iletide 'Yanıt bekle' seçildiyse gönderimde çağrılır."""
        if not message_id or not delta_or_due:
            return
        due = (delta_or_due if isinstance(delta_or_due, datetime)
               else followup.await_due(sent_local, delta_or_due))
        self.db.add_awaiting(message_id, subject, list(recipients), to_db_utc(sent_local), to_db_utc(due))

    def open_awaiting(self):
        AwaitingDialog(self)


class AwaitingDialog(tk.Toplevel):
    """Yanıt beklenen iletiler: durum, uyarı zamanı; hatırlatma yaz / ertele / takibi bırak."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Yanıt beklenen iletiler")
        self.configure(bg=P.surface)
        self.geometry(f"860x460+{app.winfo_rootx() + 120}+{app.winfo_rooty() + 100}")
        self.minsize(560, 300)
        self.transient(app)
        head = tk.Frame(self, bg=P.surface)
        head.pack(fill="x", padx=18, pady=(14, 6))
        tk.Label(head, text=icon("stopwatch"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 16)).pack(side="left")
        tk.Label(head, text="Yanıt beklenen iletiler", bg=P.surface, fg=P.text, font=(F.semibold, 13)).pack(
            side="left", padx=8)
        tk.Label(self, text="Yanıt gelince kayıt otomatik olarak 'Yanıtlandı' olur. Süre dolduğunda size bildirim "
                            "gelir.", bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w").pack(fill="x", padx=18)
        foot = tk.Frame(self, bg=P.surface)        # alt çubuk önce: pencere küçülse de düğmeler görünür kalır
        foot.pack(side="bottom", fill="x", padx=18, pady=(0, 14))
        frame = tk.Frame(self, bg=P.surface)
        frame.pack(fill="both", expand=True, padx=18, pady=8)
        cols = ("subject", "to", "sent", "due", "state")
        self.tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
        for c, text, w in (("subject", "Konu", 230), ("to", "Alıcılar", 180), ("sent", "Gönderim", 110),
                           ("due", "Uyarı", 110), ("state", "Durum", 90)):
            self.tree.heading(c, text=text)
            self.tree.column(c, width=w, stretch=c in ("subject", "to"))
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda e: self.nudge())
        IconButton(foot, "Kapat", None, self.destroy, variant="primary").pack(side="right")
        self.b_nudge = IconButton(foot, "Hatırlatma yaz", "reply_all", self.nudge)
        self.b_nudge.pack(side="left")
        self.b_later = IconButton(foot, "1 gün ertele", "clock", self.later)
        self.b_later.pack(side="left")
        self.b_stop = IconButton(foot, "Takibi bırak", "close", self.stop)
        self.b_stop.pack(side="left")
        self.bind("<Escape>", lambda e: self.destroy())
        self.load()
        self.focus_set()

    def load(self):
        t = self.tree
        t.delete(*t.get_children())
        rows = self.app.db._all("SELECT * FROM awaiting WHERE state<>'done' ORDER BY state='replied', due_at "
                                "LIMIT 500")
        now = datetime.now()
        for r in rows:
            due, sent = _local(r["due_at"]), _local(r["sent_at"])
            if r["state"] == "replied":
                state = "Yanıtlandı"
            elif due and due <= now:
                state = "Yanıt gelmedi"
            else:
                state = "Bekleniyor"
            who = ", ".join(display_name(x) or email_of(x) for x in (r["recipients"] or "").split(";") if x.strip())
            t.insert("", "end", iid=str(r["id"]), values=(r["subject"] or "(Konu yok)", who,
                                                          human_time(sent) if sent else "",
                                                          human_time(due) if due else "", state))
        kids = t.get_children()
        if kids:
            t.selection_set(kids[0])
            t.focus(kids[0])

    def _sel(self):
        s = self.tree.selection()
        return int(s[0]) if s else None

    def nudge(self):
        aid = self._sel()
        if aid is not None:
            self.app.write_nudge(aid)
            self.load()

    def later(self):
        aid = self._sel()
        if aid is not None:
            self.app._await_later(aid, timedelta(days=1))
            self.load()

    def stop(self):
        aid = self._sel()
        if aid is not None:
            self.app.db.set_awaiting(aid, state="done")
            self.load()
