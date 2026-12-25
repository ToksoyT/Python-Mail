"""Gelen kutusu kuralları: yeni gelen iletilere koşula göre eylem uygular (Outlook 'Kurallar' benzeri).

Kurallar yerel veritabanında tutulur ve istemci açıkken, eşitleme sırasında yeni iletilere uygulanır.
Eylemler sunucuya da yansıtılır (taşıma, okundu, bayrak); sabitleme yalnızca yereldir.
"""
from __future__ import annotations

import logging
from collections import defaultdict

from .database import fold_text
from .utils import email_of, parse_recipients

log = logging.getLogger(__name__)

FIELDS = {"from_addr": "Gönderen şu kişiyse", "to_addr": "Şu kişiye gönderilmişse",
          "from": "Gönderen (ad veya adres) şunu içeriyorsa", "subject": "Konu şunu içeriyorsa",
          "to": "Alıcılar (Kime / Bilgi) şunu içeriyorsa", "body": "İleti metni şunu içeriyorsa",
          "any": "Konu veya metin şunu içeriyorsa"}
ADDRESS_FIELDS = ("from_addr", "to_addr")       # tam adres eşleşmesi (Outlook: 'şu kişiden' / 'şu kişiye')
ACTIONS = {"move": "Klasöre taşı", "read": "Okundu olarak işaretle", "flag": "Bayrak ekle",
           "pin": "Sabitle", "junk": "Önemsiz E-posta'ya taşı", "delete": "Sil (Silinmiş Öğeler)"}


def _values(rule) -> list[str]:
    # "fatura; invoice" -> herhangi biri eşleşirse
    return [fold_text(v.strip()) for v in (rule["value"] or "").replace(",", ";").split(";") if v.strip()]


def address_entries(value: str) -> list[tuple[str, str]]:
    """'Ayşe Yılmaz <ayse@x.com>; ali@x.com' -> [(ad, adres)]. Exchange iç adresleri (X500, '/o=...') korunur."""
    out = []
    for part in (value or "").split(";"):
        part = part.strip()
        if not part:
            continue
        if part.endswith(">") and "<" in part:
            name, _, addr = part[:-1].rpartition("<")
            out.append((name.strip().strip('"'), addr.strip()))
        else:
            out.append(("", part))
    return out


def matches(rule, row) -> bool:
    field = rule["field"]
    if field in ADDRESS_FIELDS:
        wanted = {a.lower() for _, a in address_entries(rule["value"]) if "@" in a}
        if field == "from_addr":
            got = {email_of(row["sender"]).lower()}
        else:
            got = {a.lower() for _, a in parse_recipients(f"{row['to_addrs']}, {row['cc_addrs'] or ''}")}
        return bool(wanted & got)
    texts = {
        "from": row["sender"], "subject": row["subject"],
        "to": f"{row['to_addrs']} {row['cc_addrs']}", "body": row["body_text"] or row["preview"],
    }
    hay = " ".join(texts.values()) if field == "any" else texts.get(field, "")
    hay = fold_text(hay or "")
    return any(v in hay for v in _values(rule))


def describe(rule, folder_label=lambda k: k) -> str:
    act = ACTIONS.get(rule["action"], rule["action"])
    if rule["action"] == "move":
        act = f"'{folder_label(rule['target'])}' klasörüne taşı"
    if rule["field"] in ADDRESS_FIELDS:
        who = ", ".join(n or a for n, a in address_entries(rule["value"]))
        return f"{FIELDS[rule['field']]}: {who} → {act}"
    label = FIELDS.get(rule["field"], rule["field"]).replace(" şunu içeriyorsa", "")
    return f"{label} '{rule['value']}' içeriyorsa → {act}"


def describe_lines(rule, folder_label=lambda k: k) -> tuple[list[str], list[str]]:
    """Ayrıntı paneli için (koşul satırları, eylem satırları) — sunucu kurallarıyla aynı biçimde."""
    field = rule["field"]
    if field in ADDRESS_FIELDS:
        who = ", ".join(f"{n} <{a}>" if n and "@" in a else (n or a) for n, a in address_entries(rule["value"]))
        conds = [f"{FIELDS[field]}: {who}"]
    else:
        vals = ", ".join(f"'{v.strip()}'" for v in (rule["value"] or "").replace(",", ";").split(";") if v.strip())
        conds = [f"{FIELDS.get(field, field)}: {vals}"]
    action = rule["action"]
    if action == "move":
        acts = [f"Klasöre taşı: {folder_label(rule['target'])}"]
    elif action == "junk":
        acts = [f"Klasöre taşı: {folder_label('JUNK')}"]
    else:
        acts = [ACTIONS.get(action, action)]
    if rule["stop"]:
        acts.append("Diğer kuralları işleme")
    return conds, acts


def apply_rules(db, backend, ids, folder: str = "INBOX", include_server: bool = False) -> dict:
    """Verilen iletilere etkin kuralları uygular. {'applied': n, 'moved': {hedef: n}} döndürür.
    Arka plan iş parçacığında çağrılır (sunucu işlemleri burada yapılır).
    Sunucuya kaydedilmiş kurallar yeni iletilere sunucuda zaten uygulanır; include_server=True yalnızca
    'şimdi uygula' (mevcut iletiler) içindir."""
    rules = [r for r in db.list_rules(enabled_only=True)
             if include_server or not (r["server"] and r["server_id"])]
    summary = {"applied": 0, "moved": defaultdict(int)}
    if not rules or not ids:
        return summary
    moves: dict[str, list] = defaultdict(list)
    reads, flags, pins = [], [], []
    for mid in ids:
        row = db.get_message_view(mid)
        if not row or row["folder"] != folder:
            continue
        for rule in rules:
            if not matches(rule, row):
                continue
            summary["applied"] += 1
            act = rule["action"]
            if act == "read":
                reads.append(row)
            elif act == "flag":
                flags.append(row)
            elif act == "pin":
                pins.append(row["id"])
            elif act in ("move", "junk", "delete"):
                target = {"junk": "JUNK", "delete": "TRASH"}.get(act, rule["target"])
                if target and target != folder:
                    moves[target].append(row)
                    break                       # taşınan iletiye başka kural uygulanmaz
            if rule["stop"]:
                break
    if reads:
        db.set_read([r["id"] for r in reads], True)
    if flags:
        db.set_flagged([r["id"] for r in flags], True)
    if pins:
        db.set_pinned(pins, True)
    try:
        if backend is not None:
            if reads:
                backend.set_flag([(r["folder"], r["uid"]) for r in reads if r["uid"] is not None], "\\Seen", True)
            if flags:
                backend.set_flag([(r["folder"], r["uid"]) for r in flags if r["uid"] is not None],
                                 "\\Flagged", True)
    except Exception as e:  # noqa: BLE001
        log.warning("Kural işareti sunucuya yansıtılamadı: %s", e)
    for target, rows in moves.items():
        remote = [r for r in rows if r["uid"] is not None]
        local = [r["id"] for r in rows if r["uid"] is None]
        try:
            if remote and backend is not None:
                backend.move([(r["folder"], r["uid"]) for r in remote], target)
                db.delete_messages([r["id"] for r in remote])
            elif remote:
                local += [r["id"] for r in remote]
            if local:
                db.move_local(local, target)
            summary["moved"][target] += len(rows)
        except Exception as e:  # noqa: BLE001
            log.warning("Kural taşıması başarısız (%s): %s", target, e)
    if summary["applied"]:
        db.log("RULES", f"{summary['applied']} kural eylemi uygulandı"
                        + (f"; taşınan: {dict(summary['moved'])}" if summary["moved"] else ""))
    return summary
