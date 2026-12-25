"""Yardımcı pencereler: parola istemi, denetim kaydı."""
from __future__ import annotations

import csv
import tkinter as tk
from tkinter import filedialog, ttk

from .theme import F, P, IconButton, SearchBox, hline, icon
from .widgets import center_window

ACTION_LABELS = {
    "SEND": "Gönderildi", "SEND_FAILED": "Gönderim hatası", "MOVE": "Taşındı", "DELETE_PERMANENT": "Kalıcı silindi",
    "EMPTY_TRASH": "Çöp boşaltıldı", "EXTERNAL_CONFIRMED": "Dış alıcı onayı", "POLICY_BLOCK": "Politika engeli",
    "ATTACHMENT_OPEN": "Ek açıldı", "ATTACHMENT_SAVE": "Ek kaydedildi", "ATTACHMENT_SAVE_ALL": "Ekler kaydedildi",
    "ATTACHMENT_BLOCKED": "Ek engellendi", "EXPORT_EML": ".eml dışa aktarıldı", "CONTACT_SAVE": "Kişi kaydedildi",
    "CONTACT_DELETE": "Kişi silindi", "CONTACT_IMPORT": "Kişi içe aktarımı", "CONTACT_EXPORT": "Kişi dışa aktarımı",
    "GROUP_CREATE": "Grup oluşturuldu", "SETTINGS_CHANGED": "Ayarlar değişti", "SYNC_RESET": "Önbellek sıfırlandı",
    "APP_START": "Uygulama açıldı", "SIGN_OUT": "Oturum kapatıldı", "DEMO_SEED": "Demo verisi",
    "FOLDER_CREATE": "Klasör oluşturuldu", "FOLDER_RENAME": "Klasör yeniden adlandırıldı", "FOLDER_DELETE": "Klasör silindi",
}


def ask_password(parent, email: str, message: str = "") -> str | None:
    """Kurumsal görünümlü parola istemi. İptal edilirse None."""
    win = tk.Toplevel(parent)
    win.configure(bg=P.surface)
    win.title("Oturum açın")
    win.transient(parent)
    win.resizable(False, False)
    center_window(win, parent, 420, 250)
    result = {"pw": None}
    body = tk.Frame(win, bg=P.surface)
    body.pack(fill="both", expand=True, padx=26, pady=22)
    row = tk.Frame(body, bg=P.surface)
    row.pack(fill="x")
    tk.Label(row, text=icon("lock"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 18)).pack(side="left", padx=(0, 12))
    tk.Label(row, text="Parolanızı girin", bg=P.surface, fg=P.text, font=(F.semibold, 14)).pack(side="left")
    tk.Label(body, text=message or email, bg=P.surface, fg=P.muted, font=(F.ui, 9), wraplength=360,
             justify="left").pack(anchor="w", pady=(8, 10))
    var = tk.StringVar()
    entry = ttk.Entry(body, textvariable=var, show="•", font=(F.ui, 11))
    entry.pack(fill="x")
    btns = tk.Frame(body, bg=P.surface)
    btns.pack(fill="x", pady=(18, 0))

    def ok():
        if var.get():
            result["pw"] = var.get()
            win.destroy()
    IconButton(btns, "Oturum aç", None, ok, variant="primary").pack(side="right")
    IconButton(btns, "İptal", None, win.destroy).pack(side="right", padx=8)
    win.bind("<Return>", lambda e: ok())
    win.bind("<Escape>", lambda e: win.destroy())
    entry.focus_set()
    win.grab_set()
    parent.wait_window(win)
    return result["pw"]


def ask_text(parent, title: str, label: str, initial: str = "") -> str | None:
    """Tek satırlık metin istemi (klasör adı vb.). İptal edilirse None."""
    win = tk.Toplevel(parent)
    win.configure(bg=P.surface)
    win.title(title)
    win.transient(parent)
    win.resizable(False, False)
    center_window(win, parent, 420, 200)
    result = {"v": None}
    body = tk.Frame(win, bg=P.surface)
    body.pack(fill="both", expand=True, padx=26, pady=20)
    row = tk.Frame(body, bg=P.surface)
    row.pack(fill="x")
    tk.Label(row, text=icon("folder"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 16)).pack(side="left", padx=(0, 10))
    tk.Label(row, text=title, bg=P.surface, fg=P.text, font=(F.semibold, 13)).pack(side="left")
    tk.Label(body, text=label, bg=P.surface, fg=P.muted, font=(F.ui, 9), wraplength=360,
             justify="left").pack(anchor="w", pady=(8, 6))
    var = tk.StringVar(value=initial)
    entry = ttk.Entry(body, textvariable=var, font=(F.ui, 11))
    entry.pack(fill="x")
    entry.select_range(0, "end")
    btns = tk.Frame(body, bg=P.surface)
    btns.pack(fill="x", pady=(16, 0))

    def ok():
        v = var.get().strip()
        if v and not any(ch in v for ch in '\\/'):
            result["v"] = v
            win.destroy()
    IconButton(btns, "Tamam", None, ok, variant="primary").pack(side="right")
    IconButton(btns, "İptal", None, win.destroy).pack(side="right", padx=8)
    win.bind("<Return>", lambda e: ok())
    win.bind("<Escape>", lambda e: win.destroy())
    entry.focus_set()
    win.grab_set()
    parent.wait_window(win)
    return result["v"]


class AuditLogWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.configure(bg=P.surface)
        self.db = app.db
        self.title("Denetim Kaydı")
        center_window(self, app, 1080, 620)
        head = tk.Frame(self, bg=P.surface)
        head.pack(fill="x", padx=20, pady=(16, 4))
        tk.Label(head, text=icon("history"), bg=P.surface, fg=P.brand, font=(F.icon or F.ui, 18)).pack(side="left")
        tk.Label(head, text="Denetim Kaydı", bg=P.surface, fg=P.text, font=(F.semibold, 16)).pack(side="left", padx=10)
        IconButton(head, "CSV'ye aktar", "export", self.export).pack(side="right")
        self.search = SearchBox(head, "Kayıtlarda ara", width=26, on_change=lambda _: self.reload())
        self.search.pack(side="right", padx=10)
        tk.Label(self, text="Bu bilgisayarda gerçekleştirilen e-posta işlemlerinin kaydı (iç denetim / KVKK).",
                 bg=P.surface, fg=P.muted, font=(F.ui, 9)).pack(anchor="w", padx=20, pady=(0, 8))
        hline(self)
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True)
        cols = [("ts", "Zaman", 160), ("user", "Kullanıcı", 120), ("action", "İşlem", 170), ("detail", "Ayrıntı", 600)]
        self.tree = ttk.Treeview(frame, columns=[c for c, _, _ in cols], show="headings")
        for key, text, width in cols:
            self.tree.heading(key, text=text, anchor="w")
            self.tree.column(key, width=width, stretch=key == "detail")
        sb = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True, padx=(12, 0))
        sb.pack(side="right", fill="y")
        self.tree.tag_configure("warn", foreground=P.danger)
        self.tree.tag_configure("odd", background=P.zebra)
        self.reload()

    def reload(self):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.db.list_audit(search=self.search.get())):
            tags = ["odd"] if i % 2 else []
            if r["action"] in ("POLICY_BLOCK", "SEND_FAILED", "ATTACHMENT_BLOCKED"):
                tags.append("warn")
            self.tree.insert("", "end", tags=tags, values=(r["ts"], r["user"],
                                                           ACTION_LABELS.get(r["action"], r["action"]), r["detail"]))

    def export(self):
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="denetim_kaydi.csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(["Zaman", "Kullanıcı", "İşlem", "Ayrıntı"])
            for r in self.db.list_audit(limit=100000):
                w.writerow([r["ts"], r["user"], r["action"], r["detail"]])
