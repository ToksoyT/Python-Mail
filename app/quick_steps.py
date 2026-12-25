"""Hızlı Adımlar (Outlook 'Quick Steps'): tek tıkla birden çok ileti işlemi.

Bir adım: {"id", "name", "icon", "actions": [{"type", "arg"}]}. Ayarlarda (ui.quick_steps) saklanır;
None = hazır adımlar. Arayüzden bağımsızdır: doğrulama, sıralama ve açıklama metinleri burada.
Taşıma / silme her zaman en son uygulanır (önce okundu, bayrak, kategori, yanıt penceresi vb.).
"""
from __future__ import annotations

import copy
import uuid

# tür -> (etiket, argüman türü: None | "folder" | "category" | "address", simge)
ACTIONS: dict[str, tuple[str, str | None, str]] = {
    "read": ("Okundu olarak işaretle", None, "read"),
    "unread": ("Okunmadı olarak işaretle", None, "mail"),
    "flag": ("Bayrak ekle", None, "flag"),
    "unflag": ("Bayrağı kaldır (tamamlandı)", None, "check"),
    "pin": ("Sabitle", None, "pin"),
    "category": ("Kategori ekle", "category", "tag"),
    "reply": ("Yanıtla", None, "reply"),
    "reply_all": ("Tümünü yanıtla", None, "reply_all"),
    "forward": ("İlet", "address", "forward"),
    "new_mail": ("Yeni ileti oluştur", "address", "add"),
    "move": ("Klasöre taşı", "folder", "move"),
    "delete": ("Sil", None, "delete"),
}
TERMINAL = {"move", "delete"}                 # iletiyi listeden kaldıranlar: en sona, en fazla bir tane
COMPOSE = {"reply", "reply_all", "forward", "new_mail"}
NO_SELECTION = {"new_mail"}                   # seçim gerektirmeyenler
OPTIONAL_ARG = set()                          # argümanı boş bırakılabilenler (şu an yok: ilk kullanımda sorulur)

ICONS = ["archive", "forward", "people", "check", "reply", "reply_all", "flag", "tag", "move", "delete", "mail",
         "read", "pin", "add", "send", "folder", "star", "junk", "clock"]

MAX_SHORTCUT = 9                              # Ctrl+Shift+1 … 9


def defaults() -> list[dict]:
    return [
        {"id": "qs-archive", "name": "Okundu + Arşivle", "icon": "archive",
         "actions": [{"type": "read", "arg": ""}, {"type": "move", "arg": "ARCHIVE"}]},
        {"id": "qs-manager", "name": "Yöneticiye ilet", "icon": "forward",
         "actions": [{"type": "forward", "arg": ""}]},
        {"id": "qs-team", "name": "Ekip e-postası", "icon": "people",
         "actions": [{"type": "new_mail", "arg": ""}]},
        {"id": "qs-done", "name": "Tamamlandı", "icon": "check",
         "actions": [{"type": "read", "arg": ""}, {"type": "unflag", "arg": ""}]},
        {"id": "qs-reply-delete", "name": "Yanıtla ve sil", "icon": "reply",
         "actions": [{"type": "reply", "arg": ""}, {"type": "delete", "arg": ""}]},
    ]


def new_step(name: str = "Yeni hızlı adım") -> dict:
    return {"id": "qs-" + uuid.uuid4().hex[:8], "name": name, "icon": "star",
            "actions": [{"type": "read", "arg": ""}]}


def normalize(steps) -> list[dict]:
    """Ayar dosyasından gelen veriyi güvenli biçime getirir (bozuk kayıtlar atlanır)."""
    if steps is None:
        return defaults()
    out, seen = [], set()
    for s in steps if isinstance(steps, list) else []:
        if not isinstance(s, dict):
            continue
        acts = [{"type": a.get("type"), "arg": str(a.get("arg") or "")}
                for a in s.get("actions") or [] if isinstance(a, dict) and a.get("type") in ACTIONS]
        name = str(s.get("name") or "").strip()
        if not name or not acts:
            continue
        sid = str(s.get("id") or "") or "qs-" + uuid.uuid4().hex[:8]
        if sid in seen:
            sid = "qs-" + uuid.uuid4().hex[:8]
        seen.add(sid)
        out.append({"id": sid, "name": name[:40], "icon": s.get("icon") if s.get("icon") in ICONS else "star",
                    "actions": acts})
    return out


def validate(step: dict) -> str | None:
    """Kaydetmeden önce: hata metni ya da None."""
    if not (step.get("name") or "").strip():
        return "Hızlı adıma bir ad verin."
    acts = step.get("actions") or []
    if not acts:
        return "En az bir eylem ekleyin."
    if sum(a["type"] in TERMINAL for a in acts) > 1:
        return "Bir hızlı adımda en fazla bir taşıma ya da silme eylemi olabilir."
    if sum(a["type"] in COMPOSE for a in acts) > 1:
        return "Bir hızlı adımda en fazla bir yanıtla / ilet / yeni ileti eylemi olabilir."
    return None


def missing_args(step: dict) -> list[dict]:
    """İlk kullanımda sorulması gereken (argümanı boş) eylemler."""
    return [a for a in step["actions"] if ACTIONS[a["type"]][1] and not a.get("arg")
            and a["type"] not in OPTIONAL_ARG]


def ordered(step: dict) -> list[dict]:
    """Uygulama sırası: işaretlemeler -> yazma penceresi -> taşıma / silme."""
    acts = step["actions"]
    return ([a for a in acts if a["type"] not in TERMINAL | COMPOSE] + [a for a in acts if a["type"] in COMPOSE]
            + [a for a in acts if a["type"] in TERMINAL])


def needs_selection(step: dict) -> bool:
    return any(a["type"] not in NO_SELECTION for a in step["actions"])


def describe(step: dict, folder_label=lambda k: k) -> str:
    """Araç ipucu: 'Okundu olarak işaretle → Arşiv klasörüne taşı'."""
    parts = []
    for a in ordered(step):
        label, kind, _ = ACTIONS[a["type"]]
        arg = a.get("arg") or ""
        if kind == "folder":
            parts.append(f"'{folder_label(arg)}' klasörüne taşı" if arg else "Klasöre taşı (sorulacak)")
        elif kind == "category":
            parts.append(f"'{arg}' kategorisi ekle" if arg else "Kategori ekle (sorulacak)")
        elif kind == "address":
            parts.append(f"{label}: {arg}" if arg else f"{label} (alıcı ilk kullanımda sorulur)")
        else:
            parts.append(label)
    return " → ".join(parts)


def clone(steps: list[dict]) -> list[dict]:
    return copy.deepcopy(steps)
