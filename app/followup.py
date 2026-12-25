"""Takip bayrakları ve 'yanıt bekleniyor' için saf zaman hesapları (arayüzden bağımsız, test edilebilir).

Tüm zamanlar yerel saatte (tz'siz datetime) hesaplanır; veritabanına UTC olarak yazılır.
"""
from __future__ import annotations

from datetime import datetime, timedelta

TR_DAYS = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
WORK_START = 9         # hatırlatıcı saati
WORK_END = 17          # son tarih saati


def _at(d: datetime, hour: int) -> datetime:
    return d.replace(hour=hour, minute=0, second=0, microsecond=0)


def flag_options(now: datetime | None = None) -> list[tuple[str, str, datetime | None, datetime | None]]:
    """[(anahtar, etiket, son_tarih, hatırlatma)] — Outlook'taki hızlı takip seçenekleri."""
    now = (now or datetime.now()).replace(second=0, microsecond=0)
    out = []
    remind_today = max(_at(now, 16), now + timedelta(hours=1))
    out.append(("today", "Bugün", _at(now, WORK_END) if now.hour < WORK_END else remind_today, remind_today))
    tomorrow = now + timedelta(days=1)
    out.append(("tomorrow", f"Yarın ({TR_DAYS[tomorrow.weekday()]})", _at(tomorrow, WORK_END),
                _at(tomorrow, WORK_START)))
    if now.weekday() < 3:                               # Pzt–Çar: iki gün sonra (en geç Cuma)
        day = now + timedelta(days=2)
        out.append(("week", f"Bu hafta ({TR_DAYS[day.weekday()]})", _at(day, WORK_END), _at(day, WORK_START)))
    monday = now + timedelta(days=(7 - now.weekday()) % 7 or 7)
    friday = monday + timedelta(days=4)
    out.append(("next_week", f"Gelecek hafta ({monday:%d.%m} Pazartesi)", _at(friday, WORK_END),
                _at(monday, WORK_START)))
    out.append(("none", "Tarih yok", None, None))
    return out


def option(key: str, now: datetime | None = None):
    for k, label, due, remind in flag_options(now):
        if k == key:
            return label, due, remind
    raise KeyError(key)


def due_label(due: datetime | None, now: datetime | None = None) -> tuple[str, bool]:
    """Liste için kısa son tarih etiketi ve gecikmiş mi: ('Yarın', False), ('Gecikti', True)…"""
    if due is None:
        return "", False
    now = now or datetime.now()
    if due < now:
        return ("Gecikti" if due.date() < now.date() else "Bugün"), True
    days = (due.date() - now.date()).days
    if days == 0:
        return "Bugün", False
    if days == 1:
        return "Yarın", False
    if days < 7:
        return TR_DAYS[due.weekday()], False
    return f"{due:%d.%m}", False


AWAIT_OPTIONS = [("1 gün", timedelta(days=1)), ("2 gün", timedelta(days=2)), ("3 gün", timedelta(days=3)),
                 ("1 hafta", timedelta(days=7))]


def await_due(sent: datetime, delta: timedelta) -> datetime:
    """Yanıt bekleme süresi dolduğunda uyarı zamanı. Hafta sonuna denk gelirse Pazartesi sabaha kayar."""
    due = sent + delta
    if due.weekday() >= 5:
        due = _at(due + timedelta(days=7 - due.weekday()), WORK_START)
    return due
