"""Çoklu hesap: gezinti bölmesinde hesap listesi, hesaplar arası geçiş, hesap ekleme / kaldırma ve etkin
olmayan hesapların arka planda denetlenmesi (okunmamış sayısı + yeni ileti bildirimi).

Tasarım:
- Her hesabın kendi önbellek veritabanı vardır (mail_<tür>_<adres>.db); geçişte arayüz o hesapla yeniden kurulur
  (tema değişiminde kullanılan yol), böylece tüm özellikler hesaba özel veriyle çalışır.
- Etkin olmayan hesaplar tek bir arka plan iş parçacığında, yalnızca Gelen Kutusu'nun en yeni iletileri
  yoklanarak denetlenir (sync_recent): ağ ve disk yükü küçüktür, arayüz hiç beklemez.
- Parolası kaydedilmemiş hesaplar, bu çalıştırmada parolası girildiyse denetlenir; aksi hâlde yalnızca
  önbellekteki okunmamış sayısı gösterilir.
"""
from __future__ import annotations

import copy
import logging
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from tkinter import messagebox

from ..config import ACCOUNT_TYPES, account_key, account_label, account_login, db_file_for, load_password
from ..utils import display_name, email_of
from .theme import F, P, Avatar, Tooltip, icon

log = logging.getLogger(__name__)

OTHER_CHECK_FIRST_MS = 12_000       # açılıştan sonra ilk denetim (etkin hesabın eşitlemesine yol verilir)
OTHER_CHECK_MIN_MINUTES = 3
OTHER_RECENT = 25                   # her denetimde bakılan en yeni ileti sayısı


class AccountsMixin:
    # ================================================================ kurulum
    def _init_accounts(self, session_passwords: dict | None):
        self.next_account = None                    # ana döngüye istek: ("switch"|"add"|"remove", anahtar)
        self.session_passwords = session_passwords if session_passwords is not None else {}
        self.acct_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="accounts")
        self._acct_dbs: dict = {}                   # anahtar -> Database (yalnızca acct_executor içinde)
        self._acct_backends: dict = {}
        self._acct_unread: dict = {}                # anahtar -> okunmamış (Gelen Kutusu)
        self._acct_state: dict = {}                 # anahtar -> "ok" | "auth" | "offline" | "nopw"
        self._acct_rows: dict = {}
        self._acct_job = None
        self._acct_initialized: set = set()         # ilk denetimi yapılmış hesaplar (ilk indirmede bildirim yok)

    @property
    def active_key(self) -> str:
        return account_key(self.cfg.account) if self.cfg.account.email else ""

    def _other_accounts(self):
        return [] if self.demo else [a for a in self.cfg.all_accounts() if account_key(a) != self.active_key]

    # ================================================================ gezinti bölmesi
    def _build_account_switcher(self, nav):
        box = tk.Frame(nav, bg=P.nav)
        box.pack(fill="x", padx=8, pady=(12, 6))
        self._acct_box = box
        self._render_account_rows()

    def _render_account_rows(self):
        box = self._acct_box
        for w in box.winfo_children():
            w.destroy()
        self._acct_rows = {}
        accounts = [] if self.demo else self.cfg.all_accounts()
        if len(accounts) > 1:
            head = tk.Frame(box, bg=P.nav)
            head.pack(fill="x", padx=10, pady=(0, 4))
            tk.Label(head, text="HESAPLAR", bg=P.nav, fg=P.muted, font=(F.semibold, 8)).pack(side="left")
            add = tk.Label(head, text=icon("add"), bg=P.nav, fg=P.muted, cursor="hand2",
                           font=(F.icon, 10) if F.icon else (F.ui, 10))
            add.pack(side="right")
            add.bind("<Button-1>", lambda e: self.add_account())
            Tooltip(add, "Hesap ekle")
        if not accounts:                                    # demo
            row = tk.Frame(box, bg=P.nav)
            row.pack(fill="x", padx=10)
            tk.Label(row, text="Demo hesap", bg=P.nav, fg=P.text, font=(F.semibold, 10), anchor="w").pack(fill="x")
            tk.Label(row, text="Çevrimdışı demo", bg=P.nav, fg=P.muted, font=(F.ui, 8), anchor="w").pack(fill="x")
            return
        for a in accounts:
            self._account_row(box, a, compact=len(accounts) > 1)
        if len(accounts) == 1:
            link = tk.Label(box, text="+  Hesap ekle", bg=P.nav, fg=P.brand_text, cursor="hand2",
                            font=(F.ui, 9), anchor="w")
            link.pack(fill="x", padx=12, pady=(4, 0))
            link.bind("<Button-1>", lambda e: self.add_account())
            Tooltip(link, "Başka bir e-posta hesabı ekleyin (ör. Gmail, ikinci şirket adresi)")

    def _account_row(self, box, a, compact):
        key = account_key(a)
        active = key == self.active_key
        bg = P.select if (active and compact) else P.nav
        row = tk.Frame(box, bg=bg, cursor="hand2" if not active else "")
        row.pack(fill="x", pady=1)
        bar = tk.Frame(row, bg=P.brand if (active and compact) else bg, width=3)
        bar.pack(side="left", fill="y")
        name = account_label(a)
        av = Avatar(row, size=26, text=name, key=a.email, bg=bg)
        av.pack(side="left", padx=(7, 8), pady=5)
        badge = tk.Label(row, text="", bg=bg, fg=P.brand, font=(F.semibold, 9))
        badge.pack(side="right", padx=(4, 10))
        texts = tk.Frame(row, bg=bg)
        texts.pack(side="left", fill="x", expand=True, pady=4)
        l1 = tk.Label(texts, text=a.email, bg=bg, fg=P.text, anchor="w",
                      font=(F.semibold if active else F.ui, 9 if compact else 10))
        l1.pack(fill="x")
        sub = ACCOUNT_TYPES.get(a.account_type, "")
        l2 = tk.Label(texts, text=sub, bg=bg, fg=P.muted, font=(F.ui, 8), anchor="w")
        l2.pack(fill="x")
        widgets = (row, bar, av, badge, texts, l1, l2)
        self._acct_rows[key] = {"badge": badge, "sub": l2, "type": sub, "widgets": widgets, "bg": bg}
        for w in widgets:
            w.bind("<Button-3>", lambda e, k=key: self._account_context(e, k))
            if not active:
                w.bind("<Button-1>", lambda e, k=key: self.switch_account(k))
                w.bind("<Enter>", lambda e, k=key: self._hover_account(k, True))
                w.bind("<Leave>", lambda e, k=key: self._hover_account(k, False))
        Tooltip(l1, f"{name}\n{a.email}\n{sub}" + ("" if active else "\nGeçmek için tıklayın"))
        self._paint_account_badge(key)

    def _hover_account(self, key, on):
        r = self._acct_rows.get(key)
        if not r:
            return
        bg = P.nav_hover if on else r["bg"]
        for w in r["widgets"]:
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass

    def _paint_account_badge(self, key):
        r = self._acct_rows.get(key)
        if not r:
            return
        n = self._acct_unread.get(key, 0)
        r["badge"].configure(text=str(n) if n else "")
        state = self._acct_state.get(key)
        note = {"auth": "Oturum açılması gerekiyor", "nopw": "Parola kayıtlı değil — tıklayıp geçin",
                "offline": "Bağlanılamadı"}.get(state, "")
        r["sub"].configure(text=note or r["type"], fg=P.danger if state == "auth" else P.muted)

    def _set_active_unread(self, n: int):
        key = self.active_key
        if key and self._acct_unread.get(key) != n:
            self._acct_unread[key] = n
            self._paint_account_badge(key)

    # ================================================================ menüler
    def _account_context(self, event, key):
        a = self.cfg.find_account(key)
        if a is None:
            return
        m = tk.Menu(self, tearoff=False)
        if key != self.active_key:
            m.add_command(label="Bu hesaba geç", command=lambda: self.switch_account(key))
            m.add_command(label="Şimdi denetle", command=lambda: self._check_other_accounts(only=key))
            m.add_separator()
        m.add_command(label="Hesap ekle...", command=self.add_account)
        m.add_command(label="Hesabı kaldır...", command=lambda: self.remove_account(key))
        m.tk_popup(event.x_root, event.y_root)

    def _fill_accounts_menu(self, m: tk.Menu):
        """Başlıktaki profil menüsüne hesap listesi."""
        if self.demo:
            return
        accounts = self.cfg.all_accounts()
        for a in accounts:
            key = account_key(a)
            n = self._acct_unread.get(key, 0)
            label = a.email + (f"   ({n})" if n else "")
            if key == self.active_key:
                m.add_command(label="✓  " + label, state="disabled")
            else:
                m.add_command(label="     " + label, command=lambda k=key: self.switch_account(k))
        m.add_command(label="+  Hesap ekle...", command=self.add_account)
        if accounts:
            m.add_command(label="Bu hesabı kaldır...", command=lambda: self.remove_account(self.active_key))
        m.add_separator()

    def _account_palette_items(self):
        out = [("add", "Hesap ekle...", "Hesap", self.add_account)]
        for a in self._other_accounts():
            out.append(("mail", f"Hesaba geç: {a.email}", "Hesap", lambda k=account_key(a): self.switch_account(k)))
        return out

    # ================================================================ geçiş / ekleme / kaldırma
    def _leave_for(self, action):
        if self.demo and action[0] != "add":
            return
        if self.demo:                   # demo: gerçek hesapla oturum aç
            self.relogin = True
            self.on_close()
            return
        self.next_account = action
        self.db.log("ACCOUNT_" + action[0].upper(), action[1] or "")
        self.on_close()

    def switch_account(self, key: str):
        if key and key != self.active_key and self.cfg.find_account(key) is not None:
            self.set_status("Hesap değiştiriliyor…")
            self.update_idletasks()
            self._leave_for(("switch", key))

    def add_account(self):
        """Mevcut hesap açık kalır; yeni hesap ana pencerenin üstünde modal pencerede eklenir."""
        if self.demo:
            self._leave_for(("add", None))
            return
        dlg = getattr(self, "_add_dialog", None)
        if dlg is not None:
            try:
                if dlg.winfo_exists():
                    dlg.lift()
                    dlg.focus_force()
                    return
            except tk.TclError:
                pass
        from .login import AddAccountDialog
        self._add_dialog = AddAccountDialog(self, self.cfg, self._account_added)

    def _account_added(self, a, password):
        """Modal pencerede doğrulanan hesap listeye eklenir; etkin hesap değişmez."""
        self._add_dialog = None
        if getattr(self, "_closing", False):
            return
        key = account_key(a)
        self.cfg.other_accounts.append(a)
        self.cfg.save()
        if password:
            self.session_passwords[key] = password
        self.db.log("ACCOUNT_ADD", a.email)
        self._render_account_rows()
        self.set_status(f"{a.email} eklendi")
        go = lambda: (self.deiconify(), self.switch_account(key))  # noqa: E731
        self.toasts.show("Hesap eklendi", f"{a.email}\nGelen iletiler arka planda denetlenecek.",
                         icon_name="mail", on_click=go, actions=[("Hesaba geç", go)])
        self._check_other_accounts(only=key)          # ilk indirme (bildirim yok) + okunmamış sayısı
        if self._acct_job is None:
            minutes = max(OTHER_CHECK_MIN_MINUTES, int(self.cfg.company.auto_sync_minutes or 0) or 5)
            self._acct_job = self.after(minutes * 60_000, self._account_tick)

    def remove_account(self, key: str):
        a = self.cfg.find_account(key)
        if a is None:
            return
        last = len(self.cfg.all_accounts()) <= 1
        text = (f"{a.email} bu uygulamadan kaldırılacak.\n\nBu bilgisayardaki kayıtlı parolası ve indirilmiş "
                "iletilerin yerel önbelleği silinir. Sunucudaki iletileriniz etkilenmez.")
        if last:
            text += "\n\nBu son hesap olduğu için giriş ekranına dönülecek."
        if not messagebox.askyesno("Hesabı kaldır", text, icon="warning", parent=self):
            return
        self._leave_for(("remove", key))

    # ================================================================ arka plan denetimi
    def _start_account_checks(self):
        if self._other_accounts():
            self._load_cached_counts()
            self._acct_job = self.after(OTHER_CHECK_FIRST_MS, self._account_tick)

    def _account_tick(self):
        self._acct_job = None
        if getattr(self, "_closing", False):
            return
        self._check_other_accounts()
        minutes = max(OTHER_CHECK_MIN_MINUTES, int(self.cfg.company.auto_sync_minutes or 0) or 5)
        self._acct_job = self.after(minutes * 60_000, self._account_tick)

    def _password_for(self, a):
        if a.account_type == "m365":
            return None
        key = account_key(a)
        if key in self.session_passwords:
            return self.session_passwords[key]
        return load_password(account_login(a)) if a.remember_password else None

    def _acct_db(self, a):
        """acct_executor iş parçacığında çağrılır."""
        from ..database import Database
        key = account_key(a)
        db = self._acct_dbs.get(key)
        if db is None:
            db = self._acct_dbs[key] = Database(db_file_for(a))
        return db

    @staticmethod
    def _inbox_unread(db) -> int:
        from ..utils import utc_now_str
        r = db._one("SELECT COUNT(*) FROM messages WHERE folder='INBOX' AND is_read=0 "
                    "AND (snooze_until IS NULL OR snooze_until <= ?)", (utc_now_str(),))
        return int(r[0]) if r else 0

    def _load_cached_counts(self):
        """Yalnızca yerel önbellekten okunmamış sayıları (ağ yok, çok hızlı)."""
        accounts = [copy.copy(a) for a in self._other_accounts()]

        def job():
            out = {}
            for a in accounts:
                if db_file_for(a).exists():
                    try:
                        out[account_key(a)] = self._inbox_unread(self._acct_db(a))
                    except Exception:  # noqa: BLE001
                        log.exception("Önbellek sayısı okunamadı: %s", a.email)
            return out

        def done(counts):
            for k, n in counts.items():
                self._acct_unread[k] = n
                self._paint_account_badge(k)
        self.run_bg(job, done, lambda e: None, executor=self.acct_executor)

    def _check_other_accounts(self, only: str | None = None):
        """Etkin olmayan hesapların Gelen Kutusu'nu sunucudan yoklar (tek arka plan iş parçacığı)."""
        if getattr(self, "_closing", False):
            return
        accounts = [copy.copy(a) for a in self._other_accounts() if only is None or account_key(a) == only]
        if not accounts:
            return
        online = not self.demo
        creds = {account_key(a): self._password_for(a) for a in accounts}
        base_cfg = self.cfg

        def job():
            from ..backend_base import AuthError, create_backend
            from ..rules import apply_rules
            results = {}
            for a in accounts:
                if getattr(self, "_closing", False):
                    break
                key = account_key(a)
                new_ids: list = []
                state = "ok"
                try:
                    db = self._acct_db(a)
                    pw = creds.get(key)
                    if a.account_type != "m365" and not pw:
                        state = "nopw"
                    elif online:
                        backend = self._acct_backends.get(key)
                        if backend is None:
                            view = copy.copy(base_cfg)
                            view.account = a
                            backend = self._acct_backends[key] = create_backend(view, db, lambda p=pw: p)
                        first = key not in self._acct_initialized

                        def on_new(local, ids, initial, _first=first):
                            if local == "INBOX" and not initial and not _first:
                                new_ids.extend(ids)
                        backend.on_new = on_new
                        backend.sync_recent("INBOX", OTHER_RECENT)
                        self._acct_initialized.add(key)
                        if new_ids:
                            try:
                                apply_rules(db, backend, new_ids, "INBOX")
                            except Exception:  # noqa: BLE001
                                log.exception("Kurallar uygulanamadı (%s)", a.email)
                    rows = []
                    if new_ids:
                        rows = [r for r in (db.get_message_view(i) for i in new_ids)
                                if r and r["folder"] == "INBOX" and not r["is_read"]]
                        rows = [{"sender": r["sender"], "subject": r["subject"], "preview": r["preview"],
                                 "date": r["date"]} for r in rows]
                    results[key] = (self._inbox_unread(db), rows, state)
                except AuthError:
                    results[key] = (self._acct_unread.get(key, 0), [], "auth")
                except Exception as e:  # noqa: BLE001
                    log.warning("Hesap denetimi (%s): %s", a.email, e)
                    results[key] = (self._acct_unread.get(key, 0), [], "offline")
            return results

        self.run_bg(job, self._accounts_checked, lambda e: log.warning("Hesap denetimi: %s", e),
                    executor=self.acct_executor)

    def _accounts_checked(self, results: dict):
        if getattr(self, "_closing", False):
            return
        for key, (unread, rows, state) in results.items():
            self._acct_unread[key] = unread
            self._acct_state[key] = state
            self._paint_account_badge(key)
            if rows and self.cfg.ui.notify_other_accounts:
                a = self.cfg.find_account(key)
                rows.sort(key=lambda r: r["date"] or "", reverse=True)
                self.alert_new_mail(rows, on_click=lambda k=key: self.switch_account(k),
                                    account=a.email if a else "")
            if rows and self.cfg.ui.desktop_notifications:
                self._toast_other_account(key, rows)

    def _toast_other_account(self, key, rows):
        a = self.cfg.find_account(key)
        if a is None:
            return
        rows.sort(key=lambda r: r["date"] or "", reverse=True)
        go = lambda: (self.deiconify(), self.switch_account(key))  # noqa: E731
        for r in rows[:2]:
            who = display_name(r["sender"]) or email_of(r["sender"]) or "(bilinmeyen)"
            text = f"{a.email}\n{r['subject'] or '(Konu yok)'}"
            self.toasts.show(who, text, avatar=(who, email_of(r["sender"])), on_click=go,
                             actions=[("Hesaba geç", go)])
        if len(rows) > 2:
            self.toasts.show(f"{a.email}: {len(rows) - 2} yeni ileti daha", "Görmek için bu hesaba geçin.",
                             icon_name="mail", on_click=go)

    def _shutdown_accounts(self):
        if self._acct_job:
            try:
                self.after_cancel(self._acct_job)
            except tk.TclError:
                pass
        for b in self._acct_backends.values():
            b.cancelled = True
            b.on_new = None
        dbs = list(self._acct_dbs.values())

        def close_all():
            for d in dbs:
                try:
                    d.close()
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.acct_executor.submit(close_all)
        except RuntimeError:
            pass
        self.acct_executor.shutdown(wait=False)
