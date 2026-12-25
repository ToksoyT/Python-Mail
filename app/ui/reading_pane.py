"""Okuma bölmesi: başlıklar, uyarı bantları, ek kartları ve ileti gövdesi."""
from __future__ import annotations

import os
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from ..attachments_save import is_blocked, mark_from_internet
from ..database import text_is_broken
from ..mail_service import extract_attachments
from ..temp_files import write_temp
from ..utils import (display_name, email_of, format_date_long, html_to_text, human_size, is_internal,
                     safe_filename, safe_html_document)
from .theme import F, P, chip_colors, Avatar, Banner, IconButton, hline, icon
from .widgets import ScrolledText


class ReadingPane(tk.Frame):
    def __init__(self, master, app, show_actions=True):
        super().__init__(master, bg=P.surface)
        self.app = app
        self.row = None
        self.msg_id = None
        self.attachments: list[dict] = []

        self.banners = tk.Frame(self, bg=P.surface)
        self.banners.pack(fill="x")

        self.header = tk.Frame(self, bg=P.surface)
        self.header.pack(fill="x", padx=24, pady=(14, 0))
        if show_actions:
            bar = tk.Frame(self.header, bg=P.surface)
            bar.pack(fill="x")
            more = tk.Menu(self, tearoff=False)
            self.html_var = tk.BooleanVar(value=getattr(app.cfg.ui, "html_view", True))
            more.add_checkbutton(label="Biçimli (HTML) görünüm", variable=self.html_var,
                                 command=self._toggle_html_view)
            more.add_command(label="Tarayıcıda aç", command=self.open_html)
            more.add_command(label="Bu göndericiden gelen iletileri bul", command=lambda: app.find_from_sender())
            more.add_separator()
            more.add_command(label=".eml olarak kaydet...", command=lambda: app.export_eml())
            self.more_menu = more
            IconButton(bar, icon_name="more", menu=more, tooltip="Diğer eylemler", padx=8).pack(side="right")
            IconButton(bar, "İlet", "forward", lambda: app.forward(self.msg_id)).pack(side="right")
            IconButton(bar, "Tümünü Yanıtla", "reply_all", lambda: app.reply(self.msg_id, True)).pack(side="right")
            IconButton(bar, "Yanıtla", "reply", lambda: app.reply(self.msg_id)).pack(side="right")

        top = tk.Frame(self.header, bg=P.surface)
        top.pack(fill="x", pady=(6, 0))
        self.lbl_subject = tk.Label(top, bg=P.surface, fg=P.text, font=(F.semibold, 16), anchor="w",
                                    justify="left", wraplength=600)
        self.lbl_subject.pack(side="left", fill="x", expand=True)
        self.chip = tk.Label(top, font=(F.semibold, 8), padx=8, pady=2)
        # renkli kategoriler (tıklayınca kategori menüsü)
        self.cat_frame = tk.Frame(self.header, bg=P.surface)
        self._cat_after = top

        sender = tk.Frame(self.header, bg=P.surface)
        sender.pack(fill="x", pady=(14, 8))
        self.avatar = Avatar(sender, size=44, bg=P.surface)
        self.avatar.pack(side="left", anchor="n", padx=(0, 12))
        info = tk.Frame(sender, bg=P.surface)
        info.pack(side="left", fill="x", expand=True)
        line1 = tk.Frame(info, bg=P.surface)
        line1.pack(fill="x")
        self.lbl_name = tk.Label(line1, bg=P.surface, fg=P.text, font=(F.semibold, 11))
        self.lbl_name.pack(side="left")
        self.lbl_addr = tk.Label(line1, bg=P.surface, fg=P.muted, font=(F.ui, 9))
        self.lbl_addr.pack(side="left", padx=(6, 0))
        self.lbl_date = tk.Label(line1, bg=P.surface, fg=P.muted, font=(F.ui, 9))
        self.lbl_date.pack(side="right")
        self.lbl_to = tk.Label(info, bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w", justify="left",
                               wraplength=600)
        self.lbl_to.pack(fill="x", pady=(2, 0))
        self.lbl_cc = tk.Label(info, bg=P.surface, fg=P.muted, font=(F.ui, 9), anchor="w", justify="left",
                               wraplength=600)
        # kişi kartı: gönderen adına / simgesine tıklayınca; alıcı satırına tıklayınca kişi seçimi
        for w in (self.avatar, self.lbl_name, self.lbl_addr):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda e: self._sender_card())
        self.lbl_name.bind("<Enter>", lambda e: self.lbl_name.configure(fg=P.brand_text,
                                                                         font=(F.semibold, 11, "underline")))
        self.lbl_name.bind("<Leave>", lambda e: self.lbl_name.configure(fg=P.text, font=(F.semibold, 11)))
        for w, key in ((self.lbl_to, "to_addrs"), (self.lbl_cc, "cc_addrs")):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", lambda e, k=key: self._recipient_menu(e, k))

        self.att_frame = tk.Frame(self.header, bg=P.surface)
        # konuşma şeridi: aynı konudaki iletiler alt alta, tıklanınca gövde değişir
        self.thread_frame = tk.Frame(self.header, bg=P.surface)
        self._thread_key = None
        self._thread_all = False

        self.sep = hline(self, pady=(6, 0), padx=24)
        self.body = ScrolledText(self)
        self.body.text.configure(state="disabled", background=P.surface, font=(F.ui, 10), padx=24, pady=16,
                                 spacing1=1, spacing3=1, selectbackground=P.select)
        self.body.pack(fill="both", expand=True)
        self._body_widget = self.body   # şu an gösterilen gövde: düz metin ya da HTML
        # Biçimli (HTML) gövde: e-postalar beyaz zemin varsayar, temadan bağımsız beyaz "kâğıt" üzerinde
        self.html_box = tk.Frame(self, bg="#FFFFFF")
        # uzak resim bandı: gizlilik için resimler varsayılan olarak indirilmez; tek tıkla gösterilir
        self.remote_bar = tk.Frame(self.html_box, bg=P.info_bg)
        self.remote_note = tk.Label(self.remote_bar, bg=P.info_bg, fg=P.text, font=(F.ui, 9), anchor="w", padx=24,
                                    pady=4)
        self.remote_note.pack(side="left")
        self.remote_trust = tk.Label(self.remote_bar, text="Bu gönderenden her zaman göster", bg=P.info_bg,
                                     fg=P.brand_text, cursor="hand2", font=(F.ui, 9, "underline"))
        self.remote_trust.pack(side="right", padx=(6, 18))
        self.remote_show = tk.Label(self.remote_bar, text="Resimleri göster", bg=P.info_bg, fg=P.brand_text,
                                    cursor="hand2", font=(F.semibold, 9, "underline"))
        self.remote_show.pack(side="right", padx=6)
        self.remote_show.bind("<Button-1>", lambda e: self.show_remote_images())
        self.remote_trust.bind("<Button-1>", lambda e: self.trust_sender_images())
        self._remote_loading = None
        self._remote_ok: dict = {}      # bu oturumda uzak resimlerine izin verilen iletiler (sıralı, sınırlı)
        from .htmlview import HtmlView
        self.html = HtmlView(self.html_box, mail=True, on_link=self._open_link, on_hover=self._hover_link,
                             padx=24, pady=16)
        hsb = ttk.Scrollbar(self.html_box, orient="vertical", command=self.html.yview)
        self.html.configure(yscrollcommand=hsb.set)
        hsb.pack(side="right", fill="y")
        self.html.pack(side="left", fill="both", expand=True)
        self.viewer = None              # ek önizleyici (ilk kullanımda oluşturulur)

        self.placeholder = tk.Frame(self, bg=P.surface)
        tk.Label(self.placeholder, text=icon("read"), bg=P.surface, fg=P.border_strong,
                 font=(F.icon or F.ui, 48)).pack(pady=(140, 10))
        self.ph_label = tk.Label(self.placeholder, bg=P.surface, fg=P.muted, font=(F.ui, 12))
        self.ph_label.pack()
        tk.Label(self.placeholder, text="Hiçbir şey seçilmedi", bg=P.surface, fg=P.subtle, font=(F.ui, 9)).pack()
        self.bind("<Configure>", self._on_resize)
        self.clear()

    def _sender_card(self):
        if self.row is None:
            return
        from .contact_card import ContactCard
        addr = email_of(self.row["sender"])
        ContactCard.show(self.app, display_name(self.row["sender"]) or addr, addr, self.lbl_name)

    def _recipient_menu(self, event, key):
        if self.row is None or not self.row[key]:
            return
        from .contact_card import ContactCard
        from ..utils import parse_recipients
        people = parse_recipients(self.row[key])
        if len(people) == 1:
            name, addr = people[0]
            ContactCard.show(self.app, name or addr, addr, event.widget)
            return
        m = tk.Menu(self, tearoff=False)
        for name, addr in people[:30]:
            m.add_command(label=f"{name}  <{addr}>" if name else addr,
                          command=lambda n=name, a=addr, w=event.widget: ContactCard.show(self.app, n or a, a, w))
        m.tk_popup(event.x_root, event.y_root)

    def _on_resize(self, event):
        w = max(200, event.width - 140)
        self.lbl_subject.configure(wraplength=w)
        self.lbl_to.configure(wraplength=w)
        self.lbl_cc.configure(wraplength=w)

    # ------------------------------------------------------------------
    def clear(self, text="Okumak için bir öğe seçin"):
        self.row = None
        self.msg_id = None
        self.ph_label.configure(text=text)
        self.placeholder.place(relx=0, rely=0, relwidth=1, relheight=1)
        self.placeholder.lift()

    def show(self, row):
        if self.viewer is not None and self.viewer.winfo_manager():
            self.viewer.att = None
            self.close_preview()
        self.row = row
        self.msg_id = row["id"]
        self.placeholder.place_forget()
        comp = self.app.cfg.company

        for w in self.banners.winfo_children():
            w.destroy()
        sender_addr = email_of(row["sender"])
        if getattr(self.app.cfg, "ui", None) is None or self.app.cfg.ui.security_warnings:
            try:
                from ..security import analyze
                for kind, text in analyze(row, self.app.cfg, self.app.db):
                    Banner(self.banners, text, kind).pack(fill="x")
            except Exception:  # noqa: BLE001  (uyarı hesabı okuma bölmesini asla bozmamalı)
                pass
        if row["folder"] == "OUTBOX":
            ob = self.app.db.outbox_get(row["id"])
            if ob is not None:
                from .features import human_time
                from datetime import datetime, timezone
                try:
                    when = datetime.strptime(ob["send_at"], "%Y-%m-%d %H:%M:%S").replace(
                        tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
                    when_s = human_time(when)
                except (ValueError, TypeError):
                    when_s = ob["send_at"]
                if ob["state"] == "failed":
                    Banner(self.banners, f"GÖNDERİLEMEDİ — {ob['error'] or 'bilinmeyen hata'}", "danger",
                           ("Yeniden dene", lambda m=row["id"]: self.app.retry_outgoing(m))).pack(fill="x")
                else:
                    Banner(self.banners, f"Bu ileti {when_s} gönderilecek.", "info",
                           ("Gönderimi iptal et ve düzenle", lambda m=row["id"]: self.app.cancel_outgoing(m))
                           ).pack(fill="x")
        if (comp.show_external_banner and row["folder"] not in ("SENT", "DRAFTS", "OUTBOX") and sender_addr
                and not is_internal(sender_addr, comp.internal_domains)):
            Banner(self.banners, "DIŞ GÖNDEREN — Bu ileti kuruluşunuzun dışından geldi. Bağlantılara tıklamadan "
                                 "veya ekleri açmadan önce gönderenin doğruluğundan emin olun.", "warning").pack(fill="x")
        if row["importance"] == "high":
            Banner(self.banners, "Bu ileti Yüksek önem derecesiyle gönderildi.", "danger").pack(fill="x")
        if row["classification"] in ("Gizli", "Çok Gizli"):
            Banner(self.banners, f"{row['classification']} — Bu iletinin içeriğini yetkisiz kişilerle "
                                 "paylaşmayın.", "lock").pack(fill="x")

        self._follow_banner = None
        self.update_follow_bar()
        self.lbl_subject.configure(text=row["subject"] or "(Konu yok)")
        self._show_categories(row)
        self._show_thread(row)
        cls = row["classification"]
        if cls:
            bg, fg = chip_colors(cls)
            self.chip.configure(text=cls, bg=bg, fg=fg)
            self.chip.pack(side="right", anchor="n", pady=(6, 0))
        else:
            self.chip.pack_forget()

        name = display_name(row["sender"]) or "?"
        self.avatar.set(name, sender_addr or name)
        self.lbl_name.configure(text=name)
        self.lbl_addr.configure(text=f"<{sender_addr}>" if sender_addr and sender_addr != name.lower() else "")
        self.lbl_date.configure(text=format_date_long(row["date"]))
        self.lbl_to.configure(text=f"Kime: {row['to_addrs']}" if row["to_addrs"] else "")
        cc = row["cc_addrs"]
        bcc = row["bcc_addrs"] if row["folder"] in ("SENT", "DRAFTS") else ""
        parts = ([f"Bilgi: {cc}"] if cc else []) + ([f"Gizli: {bcc}"] if bcc else [])
        if parts:
            self.lbl_cc.configure(text="    ".join(parts))
            self.lbl_cc.pack(fill="x")
        else:
            self.lbl_cc.pack_forget()

        self._show_attachments(row)
        body = row["body_text"]
        html = row["body_html"] or ""
        if html and getattr(self.app.cfg.ui, "html_view", True) and len(html) <= self.MAX_HTML_CHARS:
            self._set_html(row["id"], html)
            return
        if html and (not body or text_is_broken(body)):
            body = ""                   # düz metin sürümü bozuk (HTML etiketi / CSS içeriyor): HTML'den üret
        if not body and len(html) > 150_000:
            # Çok büyük HTML: metne dönüştürmeyi arka planda yap, arayüz donmasın
            self.body.set_readonly_text("İleti yükleniyor...")
            mid = row["id"]
            self.app.run_bg(lambda: html_to_text(html), lambda t: self._set_body(mid, t),
                            executor=self.app.local_executor)
            return
        self._set_body(row["id"], body or html_to_text(html))

    MAX_BODY_CHARS = 300_000
    MAX_HTML_CHARS = 700_000
    THREAD_VISIBLE = 6

    # ------------------------------------------------------------------ kategoriler
    def _show_categories(self, row):
        for w in self.cat_frame.winfo_children():
            w.destroy()
        from ..database import split_categories
        cats = split_categories(row["categories"] if "categories" in row.keys() else "")
        store = getattr(self.app, "categories", None)
        if not cats or store is None:
            self.cat_frame.pack_forget()
            return
        for name in cats[:12]:
            bg, fg = store.chip(name)
            lbl = tk.Label(self.cat_frame, text=name, bg=bg, fg=fg, font=(F.semibold, 8), padx=8, pady=2,
                           cursor="hand2")
            lbl.pack(side="left", padx=(0, 6))
            lbl.bind("<Button-1>", lambda e: self._category_menu(e))
        self.cat_frame.pack(fill="x", pady=(6, 0), after=self._cat_after)

    def _category_menu(self, event):
        if self.msg_id is None or not hasattr(self.app, "category_menu"):
            return
        m = self.app.category_menu(self, [self.msg_id])
        m.tk_popup(event.x_root, event.y_root)

    # ------------------------------------------------------------------ konuşma
    def _show_thread(self, row):
        """Konuşma görünümü açıkken aynı konudaki diğer iletiler (tüm klasörler) başlığın altında listelenir."""
        key = row["thread_key"] if "thread_key" in row.keys() else None
        ui = getattr(self.app.cfg, "ui", None)
        on = bool(key) and getattr(ui, "conversation_view", False) and hasattr(self.app, "show_thread_message")
        msgs = self.app.db.thread_messages(key) if on else []
        if key != self._thread_key:
            self._thread_all = False
        self._thread_key = key
        for w in self.thread_frame.winfo_children():
            w.destroy()
        if len(msgs) < 2:
            self.thread_frame.pack_forget()
            return
        head = tk.Frame(self.thread_frame, bg=P.surface)
        head.pack(fill="x", pady=(0, 2))
        tk.Label(head, text=f"{icon('chat') if F.icon else ''}  Bu konuşmada {len(msgs)} ileti", bg=P.surface,
                 fg=P.muted, font=(F.semibold, 9)).pack(side="left")
        shown = msgs if self._thread_all else msgs[-self.THREAD_VISIBLE:]
        if len(shown) < len(msgs):
            more = tk.Label(head, text=f"Önceki {len(msgs) - len(shown)} iletiyi göster", bg=P.surface,
                            fg=P.brand_text, cursor="hand2", font=(F.ui, 9))
            more.pack(side="right")
            more.bind("<Button-1>", lambda e: self._expand_thread())
        box = tk.Frame(self.thread_frame, bg=P.border)
        box.pack(fill="x")
        from ..utils import format_date_short
        for m in shown:
            cur = m["id"] == row["id"]
            bg = P.select if cur else P.surface
            line = tk.Frame(box, bg=bg, cursor="hand2")
            line.pack(fill="x", pady=(0, 1))
            dot = "●" if (not m["is_read"] and m["folder"] not in ("SENT", "DRAFTS")) else " "
            who = display_name(m["sender"]) if m["folder"] not in ("SENT", "DRAFTS") else \
                "Ben → " + (display_name(m["to_addrs"].split(",")[0]) if m["to_addrs"] else "")
            if m["folder"] == "DRAFTS":
                who = "[Taslak] " + who
            labels = [
                tk.Label(line, text=dot, bg=bg, fg=P.brand, font=(F.ui, 8), width=2),
                tk.Label(line, text=(who or "?")[:40], bg=bg, fg=P.text,
                         font=(F.semibold if cur else F.ui, 9), anchor="w", width=26),
                tk.Label(line, text=(m["preview"] or "")[:140], bg=bg, fg=P.muted, font=(F.ui, 9), anchor="w"),
            ]
            date = tk.Label(line, text=format_date_short(m["date"]), bg=bg, fg=P.muted, font=(F.ui, 8))
            date.pack(side="right", padx=8)
            labels[0].pack(side="left")
            labels[1].pack(side="left")
            labels[2].pack(side="left", fill="x", expand=True)
            if m["folder"] not in ("INBOX",) and not m["folder"].startswith("U:"):
                fl = tk.Label(line, text=self.app.folder_label(m["folder"]) if hasattr(self.app, "folder_label")
                              else m["folder"], bg=bg, fg=P.subtle, font=(F.ui, 8))
                fl.pack(side="right")
                labels.append(fl)
            for w in labels + [line, date]:
                w.bind("<Button-1>", lambda e, mid=m["id"]: self.app.show_thread_message(mid))
        self.thread_frame.pack(fill="x", pady=(4, 6), before=self.att_frame if self.att_frame.winfo_manager()
                               else None)

    def _expand_thread(self):
        self._thread_all = True
        if self.row is not None:
            self._show_thread(self.row)

    def _show_body_widget(self, w):
        if self._body_widget is not w:
            self._body_widget.pack_forget()
            self._body_widget = w
        if self.viewer is not None and self.viewer.winfo_manager():
            return                      # ek önizlemesi açıkken gövde gizli kalır
        if not w.winfo_manager():
            w.pack(fill="both", expand=True)

    def _set_html(self, mid, html, now=False):
        self._show_body_widget(self.html_box)
        if len(html) > 150_000 and not now:
            # büyük ileti: önce "yükleniyor" çizilsin, seçim anında tepki versin
            self.remote_bar.pack_forget()
            self.html.set_html('<p style="color:#8A8886">İleti yükleniyor…</p>')
            self.after(30, lambda: mid == self.msg_id and self._set_html(mid, html, now=True))
            return
        junk = self.row is not None and self.row["folder"] == "JUNK"
        self.html.load_remote = not junk and (mid in self._remote_ok or self._images_trusted())
        self.html.set_html(html)
        self._remote_loading = None
        n = self.html.remote_images
        if n:
            if self.html.load_remote:
                self._fetch_remote(mid)
            else:
                junk = self.row is not None and self.row["folder"] == "JUNK"
                self.remote_note.configure(
                    text=(f"Önemsiz e-postada {n} uzak resim güvenlik için engellendi." if junk else
                          f"Gizliliğiniz için {n} uzak resim indirilmedi."))
                for w in (self.remote_show, self.remote_trust):
                    if junk:
                        w.pack_forget()
                    elif not w.winfo_manager():
                        w.pack(side="right", padx=(6, 18) if w is self.remote_trust else 6)
                self.remote_bar.pack(side="top", fill="x", before=self.html)
        else:
            self.remote_bar.pack_forget()
        reqs = [{k: r[k] for k in ("n", "src", "w", "h")} for r in self.html.image_requests if not r.get("remote")]
        if not reqs:
            return
        max_w = max(320, (self.html.winfo_width() or 0) - 70)
        db = self.app.db
        from ..parsing import run_isolated
        from ..preview import render_inline_images

        def job():
            need_raw = any(r["src"].lower().startswith("cid:") for r in reqs)
            return run_isolated(render_inline_images, db.get_raw(mid) if need_raw else None, reqs, max_w)

        def done(images):
            if mid != self.msg_id:
                return
            for n_, png in sorted(images.items()):
                self.html.insert_image(n_, png)
        self.app.run_bg(job, done, lambda e: None, executor=self.app.local_executor)

    # ------------------------------------------------------------------ uzak resimler
    def _sender_key(self):
        addr = (email_of(self.row["sender"]) if self.row is not None else "") or ""
        return addr.lower()

    def _images_trusted(self) -> bool:
        if self.row is None or self.row["folder"] == "JUNK":
            return False
        addr = self._sender_key()
        trusted = {x.lower() for x in getattr(self.app.cfg.ui, "trusted_image_senders", []) or []}
        return bool(addr) and (addr in trusted or ("@" + addr.split("@")[-1]) in trusted)

    def trust_sender_images(self):
        addr = self._sender_key()
        if not addr:
            return
        ui = self.app.cfg.ui
        lst = list(getattr(ui, "trusted_image_senders", []) or [])
        if addr not in (x.lower() for x in lst):
            lst.append(addr)
            ui.trusted_image_senders = lst[-500:]
            try:
                self.app.cfg.save()
            except Exception:  # noqa: BLE001
                pass
        self.show_remote_images()

    def show_remote_images(self):
        """İleti uzak resim yerleriyle yeniden çizilir; resimler arka planda indirilir."""
        if self.row is None or self.msg_id is None or self.row["folder"] == "JUNK":
            return
        self._remote_ok[self.msg_id] = True
        while len(self._remote_ok) > 200:
            self._remote_ok.pop(next(iter(self._remote_ok)))
        y = self.html.yview()[0]
        self._set_html(self.msg_id, self.row["body_html"] or "", now=True)
        self.html.yview_moveto(y)

    def _fetch_remote(self, mid):
        """Uzak resimleri arka planda indirir (ağ), ayrı süreçte çözer ve yerlerine koyar."""
        reqs = [{k: r[k] for k in ("n", "src", "w", "h")} for r in self.html.remote_requests()]
        if not reqs or self._remote_loading == mid:
            return
        if not self.remote_bar.winfo_manager():
            self.remote_bar.pack(side="top", fill="x", before=self.html)
        self._remote_loading = mid
        self.remote_note.configure(text=f"{len(reqs)} resim indiriliyor…")
        self.remote_show.pack_forget()
        self.remote_trust.pack_forget()
        max_w = max(320, (self.html.winfo_width() or 0) - 70)
        self.app.db.log("REMOTE_IMAGES", f"{len(reqs)} resim — {self._sender_key()}")

        def job():
            from ..parsing import run_isolated
            from ..preview import fetch_remote_images, render_inline_images
            blobs = fetch_remote_images(reqs)
            if not blobs:
                return {}, 0
            return (run_isolated(render_inline_images, None, [r for r in reqs if r["n"] in blobs], max_w, blobs),
                    len(blobs))

        def done(res):
            images, got = res
            if mid != self.msg_id:
                return
            for n_, png in sorted(images.items()):
                self.html.insert_image(n_, png)
            if self.remote_bar.winfo_manager():
                if got >= len(reqs):            # izleme pikselleri indirilir ama çizilmez: başarı sayılır
                    self.remote_bar.pack_forget()
                else:
                    self.remote_note.configure(text=f"{got} / {len(reqs)} resim gösterildi "
                                                    "(diğerlerine ulaşılamadı).")

        def failed(e):
            if mid == self.msg_id:
                self.remote_note.configure(text=f"Resimler indirilemedi: {e}")
                self._remote_loading = None
        self.app.run_bg(job, done, failed, executor=self.app.dir_executor)

    def update_follow_bar(self):
        """Takip şeridi: bayraklı iletide son tarih / hatırlatıcı; gönderilmiş iletide 'yanıt bekleniyor'."""
        old = getattr(self, "_follow_banner", None)
        if old is not None and old.winfo_exists():
            old.destroy()
        self._follow_banner = None
        row = getattr(self, "row", None)
        if row is None:
            return
        app, mid = self.app, row["id"]
        meta = app.db.get_meta([mid])
        banner = None
        if meta and meta[0]["is_flagged"]:
            info = app.follow_info(mid) if hasattr(app, "follow_info") else ""
            banner = Banner(self.banners, "Takip için bayraklandı" + (f"  —  {info}" if info else ""), "follow",
                            ("Tamamlandı", lambda: app.complete_flag([mid])))
        elif row["folder"] == "SENT" and row["message_id"]:
            aw = app.db._one("SELECT id, due_at, state FROM awaiting WHERE message_id=? AND state<>'done' "
                             "ORDER BY id DESC LIMIT 1", (row["message_id"],))
            if aw:
                from .features import human_time
                from .main_features import _db_to_local
                if aw["state"] == "replied":
                    text, act = "Bu iletiye yanıt geldi.", None
                else:
                    due = _db_to_local(aw["due_at"])
                    text = "Yanıt bekleniyor" + (f"  —  gelmezse {human_time(due)} hatırlatılacak" if due else "")
                    act = ("Takibi bırak", lambda a=aw["id"]: (app.db.set_awaiting(a, state="done"),
                                                                self.update_follow_bar()))
                banner = Banner(self.banners, text, "await", act)
        if banner is not None:
            banner.pack(fill="x")
            self._follow_banner = banner

    def _open_link(self, url):
        low = url.lower()
        if low.startswith("mailto:"):
            from urllib.parse import unquote
            addr = unquote(url[7:].split("?", 1)[0])
            self.app.new_mail(to=addr)
        elif low.startswith(("http://", "https://")):
            self.app.db.log("LINK_OPEN", url[:300])
            webbrowser.open(url)

    def _hover_link(self, url):
        try:
            self.app.set_status(url or "")
        except Exception:  # noqa: BLE001
            pass

    def _toggle_html_view(self):
        self.app.cfg.ui.html_view = bool(self.html_var.get())
        try:
            self.app.cfg.save()
        except OSError:
            pass
        if self.row is not None:
            row, self.msg_id = self.row, None
            self.show(row)

    def _set_body(self, mid, body):
        if mid != self.msg_id:
            return
        self._show_body_widget(self.body)
        body = (body or "").strip()
        if len(body) > self.MAX_BODY_CHARS:
            body = body[:self.MAX_BODY_CHARS] + "\n\n[… İleti çok uzun; devamı için '.eml olarak kaydet' kullanın …]"
        self.body.set_readonly_text(body or "(İleti gövdesi boş)")

    def _show_attachments(self, row):
        for w in self.att_frame.winfo_children():
            w.destroy()
        self.attachments = []
        if not row["has_attachments"]:
            self.att_frame.pack_forget()
            return
        if "raw" in row.keys():
            self._render_attachments(row["id"], extract_attachments(row["raw"]))
            return
        # Ekleri arka planda çöz (büyük eklerde ayrıştırma saniyeler sürebilir)
        self.att_frame.pack(fill="x", pady=(0, 10))
        tk.Label(self.att_frame, text="Ekler yükleniyor...", bg=P.surface, fg=P.muted, font=(F.ui, 9)).pack(
            side="left")
        mid, db = row["id"], self.app.db
        from ..parsing import extract_attachments_isolated
        self.app.run_bg(lambda: extract_attachments_isolated(db.get_raw(mid)),
                        lambda atts: self._render_attachments(mid, atts), executor=self.app.local_executor)

    def _render_attachments(self, mid, attachments):
        if mid != self.msg_id:
            return
        for w in self.att_frame.winfo_children():
            w.destroy()
        self.attachments = attachments
        if not self.attachments:
            self.att_frame.pack_forget()
            return
        self.att_frame.pack(fill="x", pady=(0, 10))
        for att in self.attachments:
            self._att_card(att).pack(side="left", padx=(0, 8))
        if len(self.attachments) > 1:
            IconButton(self.att_frame, f"Tümünü kaydet ({len(self.attachments)})", "download",
                       self.save_all).pack(side="left")

    def _att_card(self, att):
        card = tk.Frame(self.att_frame, bg=P.surface, highlightthickness=1, highlightbackground=P.border,
                        cursor="hand2")
        blocked = self._is_blocked(att["filename"])
        tk.Label(card, text=icon("warning" if blocked else "page"), bg=P.surface,
                 fg=P.danger if blocked else P.brand, font=(F.icon or F.ui, 16)).pack(side="left", padx=(10, 8),
                                                                                     pady=8)
        txt = tk.Frame(card, bg=P.surface)
        txt.pack(side="left", padx=(0, 12))
        name = att["filename"] if len(att["filename"]) <= 34 else att["filename"][:31] + "…"
        tk.Label(txt, text=name, bg=P.surface, fg=P.text, font=(F.ui, 9)).pack(anchor="w")
        tk.Label(txt, text=human_size(att["size"]) + ("  •  Engellendi" if blocked else ""), bg=P.surface,
                 fg=P.danger if blocked else P.muted, font=(F.ui, 8)).pack(anchor="w")
        from ..preview import kind_of
        can_preview = not blocked and kind_of(att) is not None
        menu = tk.Menu(card, tearoff=False)
        if can_preview:
            menu.add_command(label="Önizle", command=lambda: self.preview_attachment(att))
        menu.add_command(label="Aç", command=lambda: self.open_attachment(att))
        menu.add_command(label="Farklı kaydet...", command=lambda: self.save_attachment(att))
        if len(self.attachments) > 1:
            menu.add_command(label=f"Tüm ekleri kaydet ({len(self.attachments)})...", command=self.save_all)

        def popup(e):
            menu.tk_popup(e.x_root, e.y_root)

        def click(e):
            if can_preview:
                self.preview_attachment(att)
            else:
                popup(e)

        def enter(_):
            for w in [card, txt] + list(card.winfo_children()) + list(txt.winfo_children()):
                w.configure(bg=P.hover)

        def leave(_):
            for w in [card, txt] + list(card.winfo_children()) + list(txt.winfo_children()):
                w.configure(bg=P.surface)
        for w in [card, txt] + list(card.winfo_children()) + list(txt.winfo_children()):
            w.bind("<Button-1>", click)
            w.bind("<Button-3>", popup)
            w.bind("<Double-Button-1>", lambda e: self.open_attachment(att))
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
        return card

    # ------------------------------------------------------------------
    def _is_blocked(self, filename: str) -> bool:
        return is_blocked(filename, self.app.cfg.company.blocked_extensions)

    def preview_attachment(self, att):
        """Eki indirmeden okuma bölmesinde gösterir (resim, PDF, metin)."""
        if self._is_blocked(att["filename"]):
            self.open_attachment(att)          # engel uyarısını gösterir
            return
        from .attachment_view import AttachmentViewer
        if self.viewer is None:
            self.viewer = AttachmentViewer(self)
        if not self.viewer.winfo_manager():
            self._body_widget.pack_forget()
            self.viewer.pack(fill="both", expand=True)
        self.viewer.open(att)

    def close_preview(self):
        if self.viewer is not None:
            self.viewer.pack_forget()
        if not self._body_widget.winfo_manager():
            self._body_widget.pack(fill="both", expand=True)

    def open_attachment(self, att):
        if self._is_blocked(att["filename"]):
            messagebox.showwarning("Engellenen ek",
                                   f"'{att['filename']}' şirket güvenlik politikası gereği açılamaz.\n"
                                   "Bu dosyaya ihtiyacınız varsa BT biriminize başvurun.", parent=self)
            self.app.db.log("ATTACHMENT_BLOCKED", att["filename"])
            return
        path = write_temp(att["filename"], att["data"])
        mark_from_internet(path)
        self.app.db.log("ATTACHMENT_OPEN", att["filename"])
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except AttributeError:
            webbrowser.open(path.as_uri())

    def save_attachment(self, att):
        if self._is_blocked(att["filename"]):
            self.open_attachment(att)          # engel uyarısını gösterir
            return
        path = filedialog.asksaveasfilename(parent=self, initialfile=safe_filename(att["filename"]), title="Eki Kaydet")
        if path:
            Path(path).write_bytes(att["data"])
            mark_from_internet(path)
            self.app.db.log("ATTACHMENT_SAVE", f"{att['filename']} -> {path}")
            self.app.set_status(f"Kaydedildi: {path}")

    def save_all(self):
        """Tüm ekler: klasör seçilir, yazma arka planda; engelli uzantılar kaydedilmez."""
        self.app.save_attachment_list(list(self.attachments))

    def open_html(self):
        if not self.row or not self.row["body_html"]:
            messagebox.showinfo("HTML görünümü", "Bu iletinin HTML sürümü yok.", parent=self)
            return
        path = write_temp(f"ileti_{self.row['id']}.html", safe_html_document(self.row["body_html"]).encode("utf-8"))
        webbrowser.open(path.as_uri())
