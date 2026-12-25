"""Yardım > Geri bildirim gönder: öneri / hata / soru formu.

İleti kullanıcının kendi hesabından, normal Giden Kutusu yoluyla gönderilir (geri alma süresi ve çevrimdışı
yeniden deneme aynen geçerli). İsteğe bağlı olarak ana pencerenin ekran görüntüsü ve tanılama bilgisi eklenir.
"""
from __future__ import annotations

import codecs
import io
import logging
import platform
import tkinter as tk
from datetime import datetime
from email import policy
from tkinter import messagebox, ttk

from .. import __version__
from ..config import ACCOUNT_TYPES, APP_NAME, LOG_FILE, clean_display_name
from ..mail_service import build_message
from ..utils import is_valid_email
from .features import _Dialog
from .theme import F, P, icon

log = logging.getLogger(__name__)

KINDS = [("idea", "Öneri", "flash"), ("bug", "Hata bildirimi", "warning"),
         ("question", "Soru", "help"), ("other", "Diğer", "chat")]
KIND_LABEL = {k: label for k, label, _ in KINDS}
LOG_TAIL_LINES = 200


def capture_window(win: tk.Misc) -> bytes | None:
    """Pencerenin ekran görüntüsü (PNG). Pillow yoksa ya da pencere görünmüyorsa None."""
    try:
        from PIL import ImageGrab
        win.update_idletasks()
        x, y = win.winfo_rootx(), win.winfo_rooty()
        w, h = win.winfo_width(), win.winfo_height()
        if w < 50 or h < 50:
            return None
        img = ImageGrab.grab((x, y, x + w, y + h), all_screens=True)
        if img.width > 1600:                     # ek boyutunu makul tut
            img = img.resize((1600, int(img.height * 1600 / img.width)))
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        log.exception("Ekran görüntüsü alınamadı")
        return None


def log_tail(lines: int = LOG_TAIL_LINES) -> bytes:
    try:
        with open(LOG_FILE, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 256 * 1024))
            data = f.read().splitlines()[-lines:]
        return b"\r\n".join(data)
    except OSError:
        return b""


def diagnostics(app) -> str:
    a = app.cfg.account
    return "\n".join([
        f"Uygulama: {APP_NAME} {__version__}",
        f"Windows: {platform.platform()}",
        f"Hesap türü: {ACCOUNT_TYPES.get(a.account_type, a.account_type)}",
        f"Bağlantı: {'çevrimiçi' if getattr(app, 'online', False) else 'çevrimdışı'}",
        f"Tarih: {datetime.now():%d.%m.%Y %H:%M}",
    ])


class FeedbackDialog(_Dialog):
    def __init__(self, app, screenshot: bytes | None = None):
        super().__init__(app, "Geri bildirim gönder", "chat", 640, 720,
                         "Önerinizi, karşılaştığınız bir sorunu ya da sorunuzu yazın. "
                         "Her geri bildirim okunur ve sonraki sürümlerde değerlendirilir.")
        self.app = app
        self.to = (app.cfg.company.feedback_email or "").strip()
        self.screenshot = screenshot
        self.kind = tk.StringVar(value="idea")
        body = tk.Frame(self, bg=P.surface)
        body.pack(fill="both", expand=True, padx=22)

        # tür: segmentli seçim
        tk.Label(body, text="Geri bildirim türü", bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(anchor="w")
        seg = tk.Frame(body, bg=P.border, padx=1, pady=1)
        seg.pack(fill="x", pady=(4, 14))
        self.seg = {}
        for i, (key, label, ic) in enumerate(KINDS):
            b = tk.Label(seg, text=f"{icon(ic)}  {label}" if F.icon else label, font=(F.ui, 9), pady=7,
                         cursor="hand2")
            b.pack(side="left", fill="x", expand=True, padx=(0 if i == 0 else 1, 0))
            b.bind("<Button-1>", lambda e, k=key: self._set_kind(k))
            self.seg[key] = b

        tk.Label(body, text="Konu", bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(anchor="w")
        self.subject = tk.StringVar()
        self.subject_entry = ttk.Entry(body, textvariable=self.subject, font=(F.ui, 10))
        self.subject_entry.pack(fill="x", pady=(3, 12))

        tk.Label(body, text="Açıklama", bg=P.surface, fg=P.text, font=(F.semibold, 9)).pack(anchor="w")
        box = tk.Frame(body, bg=P.border, padx=1, pady=1)
        box.pack(fill="both", expand=True, pady=(3, 10))
        self.text = tk.Text(box, height=6, wrap="word", relief="flat", bd=0, font=(F.ui, 10), padx=10, pady=8,
                            bg="#FFFFFF", fg="#000000", insertbackground="#000000", undo=True)
        self.text.pack(fill="both", expand=True)
        self.hint = tk.Label(body, text="", bg=P.surface, fg=P.muted, font=(F.ui, 8), anchor="w", justify="left",
                             wraplength=580)
        self.hint.pack(fill="x")

        self.attach_shot = tk.BooleanVar(value=False)
        self.attach_diag = tk.BooleanVar(value=True)
        opts = tk.Frame(body, bg=P.surface)
        opts.pack(fill="x", pady=(8, 0))
        self.shot_cb = ttk.Checkbutton(opts, text="Ana pencerenin ekran görüntüsünü ekle", variable=self.attach_shot)
        self.shot_cb.pack(anchor="w")
        if screenshot is None:
            self.shot_cb.state(["disabled"])
        ttk.Checkbutton(opts, text="Tanılama bilgisi ekle (sürüm, Windows, hesap türü ve son günlük kayıtları)",
                        variable=self.attach_diag).pack(anchor="w", pady=(4, 0))

        self.footer([("Gönder", self.submit, "primary"), ("İptal", self.destroy, "ghost")])
        to = self.to or "tanımlanmamış"
        tk.Label(self, text=f"{icon('mail')}  Alıcı: {to}" if F.icon else f"Alıcı: {to}",
                 bg=P.surface, fg=P.muted, font=(F.ui, 8)).pack(side="bottom", anchor="w", padx=22, pady=(0, 6))
        self._set_kind("idea")
        self.bind("<Control-Return>", lambda e: (self.submit(), "break")[1])
        self.text.focus_set()

    def _set_kind(self, key: str):
        self.kind.set(key)
        for k, b in self.seg.items():
            on = k == key
            b.configure(bg=P.brand if on else P.surface, fg="white" if on else P.text)
        self.hint.configure(text={
            "bug": "Ne yaptığınızı, ne beklediğinizi ve ne olduğunu adım adım yazın. Ekran görüntüsü çok yardımcı olur.",
            "idea": "Hangi işi kolaylaştırmak istediğinizi ve nasıl çalışmasını beklediğinizi yazın.",
            "question": "Sorunuzu yazın; yanıt e-posta ile size dönecektir.",
        }.get(key, ""))
        if key == "bug" and self.screenshot is not None:
            self.attach_shot.set(True)

    def build(self):
        """(ileti, alıcılar) — gönderilmeden önce test edilebilsin diye ayrı."""
        cfg = self.app.cfg
        kind = KIND_LABEL[self.kind.get()]
        text = self.text.get("1.0", "end-1c").strip()
        subject = self.subject.get().strip() or (text.splitlines()[0][:60] if text else "")
        body = text
        attachments = []
        if self.attach_diag.get():
            body += "\n\n-- \nTanılama bilgisi\n" + diagnostics(self.app)
            tail = log_tail()
            if tail:
                # UTF-8 BOM: Not Defteri / Outlook önizlemesi Türkçe karakterleri doğru çözsün
                attachments.append({"data": codecs.BOM_UTF8 + tail, "filename": "app-log.txt",
                                    "content_type": "text/plain"})
        if self.attach_shot.get() and self.screenshot:
            attachments.append({"data": self.screenshot, "filename": "ekran-goruntusu.png",
                                "content_type": "image/png"})
        self.attachment_count = len(attachments)
        acc = cfg.account
        msg = build_message(from_name=clean_display_name(acc.display_name), from_email=cfg.my_address, to=[self.to], cc=[], bcc=[],
                            subject=f"[{APP_NAME} · {kind}] {subject}", body_text=body, attachments=attachments,
                            organization=cfg.company.company_name)
        return msg, [self.to]

    def submit(self):
        text = self.text.get("1.0", "end-1c").strip()
        if len(text) < 3:
            messagebox.showwarning("Geri bildirim", "Lütfen kısa bir açıklama yazın.", parent=self)
            self.text.focus_set()
            return
        if not is_valid_email(self.to):
            messagebox.showerror("Geri bildirim", "Geri bildirim adresi tanımlanmamış. Lütfen BT ekibine başvurun.", parent=self)
            return
        if getattr(self.app, "demo", False):
            messagebox.showinfo("Geri bildirim", "Demo modunda ileti gönderilemez.", parent=self)
            return
        if not self.app.ensure_password():
            return
        msg, recipients = self.build()
        raw = msg.as_bytes(policy=policy.SMTP)
        delay = int(getattr(self.app.cfg.ui, "undo_send_seconds", 0) or 0)
        self.app.queue_outgoing(raw, recipients, delay=delay, attachments=self.attachment_count)
        self.app.db.log("FEEDBACK", f"{KIND_LABEL[self.kind.get()]}: {msg['Subject']}")
        self.destroy()
        self.app.toasts.show("Teşekkürler", "Geri bildiriminiz gönderiliyor.", icon_name="check", timeout=4000)


def open_feedback(app):
    """Ekran görüntüsü, form açılmadan önce alınır (form görüntüye girmesin)."""
    shot = capture_window(app)
    return FeedbackDialog(app, screenshot=shot)
