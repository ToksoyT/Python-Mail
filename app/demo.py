"""Sunucu ayarlanmamışken arayüzün denenebilmesi için örnek veriler."""
from __future__ import annotations

from datetime import datetime, timedelta
from email import policy
from email.utils import format_datetime

from .mail_service import build_message, parse_message

CONTACTS = [
    {"name": "Ayşe Yılmaz", "email": "ayse.yilmaz@sirketim.com.tr", "company": "Şirketim A.Ş.",
     "department": "İnsan Kaynakları", "title": "İK Müdürü", "phone": "0212 555 10 01", "favorite": 1},
    {"name": "Mehmet Demir", "email": "mehmet.demir@sirketim.com.tr", "company": "Şirketim A.Ş.",
     "department": "Bilgi Teknolojileri", "title": "Sistem Yöneticisi", "phone": "0212 555 10 02"},
    {"name": "Zeynep Kaya", "email": "zeynep.kaya@sirketim.com.tr", "company": "Şirketim A.Ş.",
     "department": "Finans", "title": "Finans Uzmanı", "phone": "0212 555 10 03"},
    {"name": "Can Öztürk", "email": "can.ozturk@sirketim.com.tr", "company": "Şirketim A.Ş.",
     "department": "Satış", "title": "Satış Direktörü", "mobile": "0532 000 00 04"},
    {"name": "Elif Arslan", "email": "elif.arslan@tedarikci.com", "company": "Tedarikçi Ltd.",
     "department": "Müşteri İlişkileri", "title": "Hesap Yöneticisi"},
    {"name": "Burak Şahin", "email": "burak@musteri-firma.com", "company": "Müşteri Firma A.Ş.",
     "title": "Satın Alma Uzmanı"},
]

GROUPS = {"Yönetim Ekibi": ["ayse.yilmaz@sirketim.com.tr", "can.ozturk@sirketim.com.tr"],
          "BT Destek": ["mehmet.demir@sirketim.com.tr"]}

ME = ("Demo Kullanıcı", "demo@sirketim.com.tr")

MESSAGES = [
    # (klasör, kimden, kime, konu, gövde, saat_önce, okundu, bayrak, önem, sınıf, ek)
    ("INBOX", ("Ayşe Yılmaz", "ayse.yilmaz@sirketim.com.tr"), [ME], "Yıllık izin planlaması",
     "Merhaba,\n\n2027 yılı izin planlarınızı ay sonuna kadar İK portalına girmenizi rica ederim.\n\n"
     "Detaylar için: https://portal.sirketim.com.tr/ik\n\nSaygılarımla,\nAyşe Yılmaz", 1, False, True,
     "normal", "Şirket İçi", None),
    ("INBOX", ("Mehmet Demir", "mehmet.demir@sirketim.com.tr"), [ME], "Planlı bakım: Cumartesi 22:00",
     "Değerli çalışma arkadaşlarımız,\n\nCumartesi 22:00-02:00 arasında e-posta sunucularında planlı bakım "
     "yapılacaktır. Bu sürede e-posta gönderimi yapılamayacaktır.\n\nBT Destek", 3, False, False, "high", "", None),
    ("INBOX", ("Elif Arslan", "elif.arslan@tedarikci.com"), [ME], "Teklif - Ofis Malzemeleri",
     "Merhaba,\n\nTalep ettiğiniz ofis malzemeleri teklifimiz ektedir.\n\nİyi çalışmalar,\nElif Arslan\n"
     "Tedarikçi Ltd.", 26, True, False, "normal", "",
     ("teklif.csv", "Ürün;Adet;Birim Fiyat\nA4 Kağıt;100;120\nKalem;500;8\n".encode("utf-8-sig"), "text/csv")),
    ("INBOX", ("Zeynep Kaya", "zeynep.kaya@sirketim.com.tr"), [ME, ("Can Öztürk", "can.ozturk@sirketim.com.tr")],
     "Q4 bütçe gerçekleşmeleri", "Merhaba,\n\nQ4 bütçe gerçekleşme raporu hazırlandı. Perşembe günkü "
     "toplantıda değerlendirelim.\n\nZeynep", 50, True, True, "normal", "Gizli", None),
    ("INBOX", ("Burak Şahin", "burak@musteri-firma.com"), [ME], "Sipariş durumu hk.",
     "İyi günler,\n\n12345 numaralı siparişimizin teslim tarihi hakkında bilgi alabilir miyiz?\n\n"
     "Teşekkürler,\nBurak Şahin", 120, True, False, "normal", "", None),
    ("SENT", ME, [("Ayşe Yılmaz", "ayse.yilmaz@sirketim.com.tr")], "YNT: Eğitim kaydı",
     "Merhaba Ayşe Hanım,\n\nEğitime katılımımı onaylıyorum.\n\nSaygılarımla", 30, True, False, "normal", "", None),
    ("SENT", ME, [("Burak Şahin", "burak@musteri-firma.com")], "Ürün kataloğu",
     "Burak Bey merhaba,\n\nGüncel ürün kataloğumuz ile ilgili bilgileri paylaşıyorum.", 75, True, False,
     "normal", "", None),
]


def seed_demo(db) -> None:
    if db.message_count() > 0 or db.list_contacts():
        return
    for c in CONTACTS:
        db.save_contact(c)
    for name, members in GROUPS.items():
        gid = db.create_group(name)
        db.add_to_group(gid, [db.get_contact_by_email(e)["id"] for e in members])

    now = datetime.now().astimezone()
    for folder, frm, to, subject, body, hours, read, flag, imp, cls, att in MESSAGES:
        msg = build_message(from_name=frm[0], from_email=frm[1], to=[f"{n} <{e}>" for n, e in to], cc=[], bcc=[],
                            subject=subject, body_text=body,
                            attachments=[{"filename": att[0], "data": att[1], "content_type": att[2]}] if att else [],
                            importance=imp, classification=cls, organization="")
        del msg["Date"]
        msg["Date"] = format_datetime(now - timedelta(hours=hours))
        info = parse_message(msg.as_bytes(policy=policy.SMTP))
        info.update(folder=folder, is_read=int(read), is_flagged=int(flag))
        db.insert_message(info)
    db.log("DEMO_SEED", "Örnek veriler yüklendi")
