# Kurumsal Posta

Outlook benzeri, Python + Tkinter ile yazılmış kurumsal e-posta istemcisi.
Exchange Server (EWS), Microsoft 365 (Graph) ve IMAP/SMTP hesaplarını destekler.

## Ekran görüntüleri

![Ana pencere: klasörler, ileti listesi ve okuma bölmesi](docs/images/ana-pencere.png)

| Koyu tema | Ek önizleme ve dış gönderen uyarısı |
|---|---|
| ![Koyu tema](docs/images/koyu-tema.png) | ![Ek önizleme](docs/images/ek-onizleme.png) |

![Yeni ileti penceresi](docs/images/yeni-ileti.png)

*Görüntüler demo modundan (`python main.py --demo`) alınmıştır; kişiler ve iletiler örnektir.*

## Kurulum ve çalıştırma

**Windows** (asıl hedef platform)

```
pip install -r requirements.txt
python main.py
```

**Ubuntu / Debian**

```bash
sudo apt install python3-venv python3-tk
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Sonraki açılışlarda `source .venv/bin/activate` ve `python main.py` yeterlidir.

- `externally-managed-environment` hatası: paketler sanal ortam dışında kurulmaya çalışılıyor; önce
  `source .venv/bin/activate` çalıştırın.
- `No module named 'tkinter'` hatası: `sudo apt install python3-tk` (pip ile kurulmaz).

> Linux'ta temel kullanım mümkündür ancak uygulama Windows için geliştirilmiştir: bazı simgeler eksik görünür;
> bildirim sesleri, dosya sürükle-bırak ve eklerin "internetten geldi" işareti çalışmaz. Microsoft 365 oturum
> bilgisi Linux'ta diske **şifrelenmeden** yazılır; bu nedenle M365 hesaplarının Linux'ta kullanılması önerilmez.

## İlk açılış: oturum açma

İlk açılışta (veya kayıtlı oturum yoksa) giriş ekranı gelir:

| Hesap türü | Ne gerekir? |
|---|---|
| **Exchange Server** (şirket içi) | E-posta + parola. Sunucu Autodiscover ile bulunur. Bulunamazsa *Gelişmiş* bölümünden EWS adresi (`mail.sirket.com` veya `https://mail.sirket.com/EWS/Exchange.asmx`), kullanıcı adı (`ALAN\kullanici`), kimlik doğrulama türü (NTLM/Basic) girilebilir. Kendinden imzalı sertifika için "SSL sertifikasını doğrulama" seçeneği vardır. |
| **Microsoft 365** | E-posta + BT'nin vereceği **Uygulama (istemci) kimliği** ve **Kiracı kimliği**. Giriş Microsoft'un kendi sayfasında (MFA dahil) yapılır, parola uygulamaya girilmez. |
| **IMAP / SMTP** | E-posta + parola + sunucu bilgileri. |

- "Beni hatırla" işaretliyse parola Windows Kimlik Bilgisi Yöneticisi'nde, Microsoft 365 belirteçleri DPAPI ile şifreli olarak saklanır; sonraki açılışlarda otomatik oturum açılır.
- Geliştirme için `python main.py --demo` sunucu olmadan örnek verilerle açar (son kullanıcıya görünmez;
  veriler ayrı `data_demo/` klasöründedir, gerçek ayar ve önbelleğe dokunulmaz).
- Oturumu kapatmak için sağ üstteki profil menüsü → *Oturumu kapat*.

### Microsoft 365 için BT ekibine not (Entra ID uygulama kaydı)

Exchange Online'da EWS kullanımdan kaldırıldığı için Microsoft 365 hesapları Microsoft Graph ile bağlanır.

1. Entra yönetim merkezi → *Uygulama kayıtları* → *Yeni kayıt* (tek kiracı).
2. *Kimlik doğrulama* → *Platform ekle* → **Mobil ve masaüstü uygulamaları**, yönlendirme URI: `http://localhost`.
   *Genel istemci akışlarına izin ver* = Evet.
3. *API izinleri* (Microsoft Graph, temsilci): `Mail.ReadWrite`, `Mail.Send`, `User.Read`, `User.ReadBasic.All`
   (adres defterindeki şirket dizini için), `MailboxSettings.ReadWrite` (otomatik yanıtlar için). Gerekirse yönetici onayı verin.
4. Uygulama (istemci) kimliği ve Dizin (kiracı) kimliğini kullanıcılara iletin.

## Özellikler

**Birden fazla hesap**
- Şirket (Exchange / Microsoft 365) ve kişisel (Gmail, Yandex, Yahoo, iCloud, Outlook.com, diğer IMAP) hesaplar
  tek uygulamada: *Dosya → Hesap ekle*, gezinti bölmesindeki **+ Hesap ekle** ya da profil menüsü. Ekleme
  penceresi mevcut hesabın üstünde açılır; çalıştığınız hesap kapanmaz, yeni hesap listeye eklenir ve
  arka planda denetlenmeye başlar
- Gmail vb. adres yazıldığında IMAP/SMTP sunucuları ve klasör eşlemesi otomatik dolar (Gmail için uygulama şifresi
  gerekir; ekranda yönlendirme gösterilir). Genel alan adları "şirket içi" sayılmaz
- Gezinti bölmesinde hesap listesi ve her hesabın okunmamış sayısı; tıklayınca o hesaba geçilir (komut paletinde
  *Hesaba geç: …*). Her hesabın ayrı önbelleği vardır; geçişte arayüz o hesabın verisiyle yeniden kurulur
- Etkin olmayan hesaplar arka planda (tek iş parçacığı, yalnızca Gelen Kutusu'nun en yeni iletileri) denetlenir:
  yeni iletide masaüstü bildirimi (*Hesaba geç*), yerel kurallar uygulanır. Parolası kayıtlı olmayan hesap, bu
  oturumda parolası girildiyse denetlenir; geçişte parola bir kez sorulur
- Sağ tık → *Hesabı kaldır*: kayıtlı parola / M365 belirteci ve yerel önbellek silinir, sunucuya dokunulmaz.
  Birden fazla Microsoft 365 hesabının belirteçleri birbirinden ayrı tutulur

**Posta**
- Gelen Kutusu, Gönderilmiş Öğeler, Taslaklar, Arşiv, Önemsiz E-posta, Silinmiş Öğeler; Okunmamış / Bayraklı arama klasörleri
- Arka planda eşitleme (yeni, silinen, okundu/bayrak değişiklikleri); iletiler indirildikçe listeye düşer
- Canlı yoklama: Gelen Kutusu ve açık klasör 30 saniyede bir kontrol edilir, yeni iletiler anında görünür
- Gelen Kutusu alt klasörleri (sunucudaki klasör ağacı): aç/kapa, sağ tık ile yeni / yeniden adlandır / sil,
  iletileri sürükle-bırak veya *Taşı* menüsüyle klasöre taşıma (Exchange ve Microsoft 365)
- Yanıtla / Tümünü Yanıtla / İlet, taslaklar, ekler, önem derecesi, okundu bilgisi, .eml dışa aktarma
- Tarih gruplu ileti listesi (Bugün, Dün, Bu hafta…), Tümü/Okunmamış filtresi, sıralama, çoklu seçim, klavye kısayolları
- HTML iletiler güvenli görünümde (betik ve uzak içerik engelli)

**Adres defteri**
- Kişiler, favoriler, dağıtım grupları, CSV içe/dışa aktarma
- Son Yazışılanlar: iletilerinizdeki kişilerden otomatik liste
- Yazarken otomatik tamamlama: kişiler + son yazışılanlar + şirket dizini (GAL)
- **Şirket Dizini (GAL)**: Exchange/Microsoft 365'te kurum içi kişileri arama ve kişilerime ekleme

**Kurumsal politikalar**
- Şirket içi alan adları; dış alıcı onayı ve dış gönderici uyarı bandı
- Sınıflandırma (Genel / Şirket İçi / Gizli / Çok Gizli); gizli iletilerin dışarı gönderiminin engellenmesi
- Yasal uyarı metni
- Ek boyut sınırı, tehlikeli uzantı engeli, unutulan ek uyarısı
- Açılan / kaydedilen ekler Windows'ta "internetten geldi" işareti taşır (Office Korumalı Görünüm, SmartScreen);
  açılan eklerin geçici kopyaları uygulama kapanınca silinir (değiştirilmiş ya da açık olanlar 3 gün sonra)
- IMAP parolası yalnızca şifreli bağlantıdan (SSL / STARTTLS) gönderilir; şifresiz SMTP seçilirse uyarılır
- Denetim kaydı (CSV'ye aktarılabilir)

**Verimlilik**
- **Sabitleme** (Ctrl+P): ileti listenin en üstünde "Sabitlenmiş" grubunda kalır
- **Erteleme** (Ctrl+H): ileti seçilen zamana kadar listeden kalkar, *Ertelenenler* klasöründe bekler,
  zamanı gelince okunmamış olarak geri döner ve bildirim gösterilir
- **Gönderimi geri al**: gönderilen ileti ayarlanan süre (varsayılan 10 sn) *Giden Kutusu*'nda bekler; bildirimdeki
  *Geri al* ile düzenlemeye geri açılır
- **Zamanlanmış gönderim**: Gönder ▾ → *Gönderimi zamanla* (uygulamanın o sırada açık olması gerekir)
- **Hızlı metinler**: sık kullanılan yanıtları tek tıkla ekleme (yazma penceresi ve Araçlar menüsü)
- **Kurallar**: gönderen / konu / alıcı / metne göre klasöre taşı, okundu işaretle, bayrak ekle, sabitle, önemsiz, sil;
  yeni gelen iletilere otomatik uygulanır, *Gelen Kutusu'na şimdi uygula* ile mevcut iletilere de uygulanabilir
- **Sunucu kuralları** (Exchange / Microsoft 365): taşıma, okundu, önemsiz ve silme kuralları sunucuya kaydedilir;
  uygulama kapalıyken, Outlook'ta ve telefonda da çalışır. Bayrak ve sabitleme yalnızca yereldir. Kurallar
  penceresi Outlook'ta oluşturulmuş sunucu kurallarını da listeler (salt okunur). Exchange'de Outlook'un kural
  kaydı varsa üzerine yazmadan önce onay istenir (Outlook'taki yalnızca istemci tarafı kurallar silinebilir)
- **Kişi kartı**: okuma bölmesinde gönderen adına / simgesine (alıcılar için Kime satırına) tıklayınca şirket
  dizininden unvan, departman, şirket, telefonlar; kişiyle son yazışmalar ve gelen/giden sayıları; e-posta yaz,
  kişilere ekle, tüm iletileri bul, kural oluştur
- **Biçimli (HTML) okuma**: iletiler Outlook'taki gibi biçimli gösterilir — yazı tipi/renk, başlıklar, listeler,
  alıntılar, **veri tabloları ızgara olarak** (sağ tık: tabloyu Excel'e kopyala), gömülü (cid) resimler.
  Gizlilik için uzak resimler varsayılan olarak indirilmez; üstteki bantta **Resimleri göster** (bu ileti, oturum
  boyunca) veya **Bu gönderenden her zaman göster** (Ayarlar'da `trusted_image_senders`). Resimler arka planda,
  çerezsiz, boyut/süre sınırlı indirilir; 1×1 izleme pikselleri çizilmez; *Önemsiz E-posta*'da hep engellidir.
  Madde işaretli satırlar asılı girintili, düzen tablosu sütunları dar ekranda alt alta akar, yardım masası
  sistemlerinin (nl2br) oluşturduğu dev boşluklar ve art arda boş satırlar (en fazla 2) toplanır. Betik çalışmaz.
  ⋯ menüsünden düz metin görünümüne geçilebilir, *Tarayıcıda aç* ile birebir görünüm
- **Temiz liste önizlemesi**: önizleme satırından "tarayıcıda görüntüle", abonelik/yasal kalıplar, URL'ler, resim
  alt metinleri ve Jira/servis masası işaretleri ayıklanır; mevcut önizlemeler ilk açılışta arka planda bir kez yenilenir
- **Ek önizleme**: resim, PDF ve metin ekleri indirmeden okuma bölmesinde açılır (ek kartına tıklayın);
  yakınlaştırma / sığdırma, PDF'te sayfa gezinme, ekler arasında geçiş (← →). Dosyalar ayrı süreçte çözülür;
  engelli uzantılar önizlenmez. PDF önizleme için `pypdfium2` gerekir (yoksa "Uygulamada aç" önerilir)
- **İmzalar** (Araçlar → İmzalar, yazma penceresinde *İmza ▾*): birden çok imza; her birinin **düz metin** ve
  **HTML** sürümü, canlı önizleme, hazır kurumsal şablonlar, gömülü logo (cid), `{name} {title} {phone}…` alanları,
  `[[Tel: {phone}]]` koşullu bölümler; yeni iletiler ve yanıtlar için ayrı varsayılan imza. Gönderimde HTML sürümü
  ileti gövdesine yerleştirilir, düz metin sürümü metin alternatifinde kalır
- **Zengin metin editörü**: kalın / italik / altı ve üstü çizili, yazı boyutu, yazı ve vurgu rengi, madde ve numaralı
  liste, hizalama, bağlantı (Ctrl+K), resim ekleme ve **panodan resim yapıştırma** (büyük resimler otomatik
  küçültülür). İleti HTML + düz metin olarak gönderilir; imza biçimli eklenir
- **HTML alıntı**: yanıt / iletmede özgün ileti biçimiyle (tablo, renk, gömülü resim) korunur; yazma penceresinde
  açılır-kapanır önizleme, *Alıntıyı kaldır* seçeneği. Taslak yeniden açıldığında metin, biçim, imza ve alıntı geri gelir
- **Taslakların sunucuya eşitlenmesi** (Exchange / Microsoft 365 / IMAP): kaydedilen taslak sunucudaki Taslaklar
  klasörüne yazılır, Outlook'ta ve telefonda da görünür; yeni kayıt eskisinin yerini alır. İki dakikada bir otomatik
  kayıt. Çevrimdışı kaydedilen taslaklar bir sonraki eşitlemede yüklenir
- **Renkli kategoriler**: Outlook'un ana kategori listesi ve renkleri sunucudan alınır (6 saatte bir yenilenir);
  iletilerdeki kategoriler eşitlenir, listede ve okuma bölmesinde renkli etiket olarak görünür. Sağ tık →
  *Kategorize et* ile ekle / kaldır (sunucuya yazılır), *Yeni kategori...*, arama: `kategori:Satış`
- **Konuşma görünümü** (Görünüm → *Konuşmaya göre göster*): aynı konudaki iletiler listede tek satır (ileti sayısıyla);
  okuma bölmesinde konuşmanın tüm iletileri — gönderdiğiniz yanıtlar dahil — alt alta listelenir, tıklayınca
  gövde değişir. Silme / taşıma / okundu işaretleme konuşmanın tamamına uygulanır
- **Otomatik yanıtlar (ofis dışında)**: sunucuda tutulur (Exchange / Microsoft 365); açıkken listede uyarı bandı
- **Masaüstü bildirimleri**: yeni iletide gönderen, konu ve önizleme; *Okundu*, *Bayrak*, *Sil* düğmeleri
- **Komut paleti** (Ctrl+K): tüm komutlar, klasörler, kişiler ve arama tek kutuda
- **Gelişmiş arama**: `kimden:ali  kime:ayse  konu:"yıllık plan"  kategori:Satış  ek:var  okunmamış  bayraklı  sonra:01.11.2026  önce:30.11.2026`
- **Sunucuda arama**: yerel sonuçlar anında gelir; yazmayı bıraktıktan kısa süre sonra aynı ölçütle sunucuda da
  aranır (Exchange: AQS, eski sunucularda kısıtlamalı arama; Microsoft 365: `$search`; IMAP: `SEARCH`). Önbellekte
  olmayan eski iletiler arka planda indirilip listeye eklenir; arama bandında durum görünür (*Sunucudan 12 ileti
  daha bulundu*). Aynı sorgu sunucuya bir kez gider; çevrimdışıyken parola sorulmaz
- **@bahsetme**: yazarken `@` ve adın ilk harfleri -> kişi önerisi (↑ ↓ Enter / Tab, Esc). Seçilen kişi iletide
  bağlantı (mailto) olur ve Kime / Bilgi / Gizli alanlarında yoksa Kime'ye eklenir
- **Sürükle-bırak**: Gezgin'den dosyaları yazma penceresine bırakınca ek olur; ana pencereye bırakılan dosyalar yeni
  iletiye eklenir, `.eml` içe alınır, `.pst` veri dosyası olarak açılır (ek paket gerekmez)
- **Ekleri toplu kaydet**: okuma bölmesinde *Tümünü kaydet*, ileti listesinde sağ tık → *Ekleri kaydet...* (birden
  çok ileti / konuşma). Kayıt arka planda; aynı adlı dosyalar numaralanır, şirket politikasınca engelli uzantılar
  kaydedilmez; bildirimdeki *Klasörü aç* ile hedefe gidilir
- **Outlook veri dosyaları (.pst)**: gezinti bölmesinde *Veri dosyaları* — Belgeler\Outlook Dosyaları, Masaüstü,
  İndirilenler vb. konumlardaki .pst dosyaları otomatik listelenir (+ ile başka dosya, *Dosya → Outlook veri dosyası
  aç*). Ayrı pencerede klasör ağacı, ileti listesi, okuma bölmesi (biçimli gövde, ekler, gömülü iletiler), arama,
  Yanıtla / İlet (etkin hesapla), .eml kaydet. PST dosyasına hiç yazılmaz; saf Python okuyucu ([MS-PST], ANSI ve
  Unicode, sıkıştırılmış RTF / HTML) ayrı süreçte `data/pst/` altına önbellekler: liste anında görünür, gövdeler
  arka planda hazırlanır, açılan ileti beklemeden hazırlanır. Sağ tık: dosya konumu, önbelleği yeniden oluştur,
  listeden kaldır. `.ost` (çevrimdışı önbellek) ve 4K sayfalı biçim desteklenmez
- İleti satırında fareyle üzerine gelince hızlı eylemler: sil, okundu, bayrak, sabitle

**Güvenlik**
- Kimlik avı uyarıları: şirket alan adını taklit eden alan adları (ör. `kurumsa1.com`), şirket çalışanının adını kullanan
  dış gönderenler, görünen metni ile hedefi farklı bağlantılar, ilk kez yazan gönderenler

**Görünüm**: Kurumsal Fluent tasarım, **açık / koyu tema** (başlıktaki ay/güneş simgesi), önizlemeli veya sıkışık
liste, ayarlanabilir marka rengi, BT destek iletişim bilgisi. Görünüm seçenekleri *Ayarlar → Görünüm*'de.

## Yapı

```
main.py                     Başlatıcı (giriş -> ana pencere döngüsü)
app/config.py               Ayarlar, parola (keyring) ve DPAPI yardımcıları
app/backend_base.py         Ortak arka uç arayüzü ve eşitleme mantığı
app/exchange_backend.py     Exchange Server (EWS, exchangelib)
app/graph_backend.py        Microsoft 365 (Graph + MSAL)
app/mail_service.py         IMAP/SMTP ve MIME işlemleri
app/database.py             SQLite önbellek (hesap başına), kişiler, denetim kaydı
app/ui/theme.py             Renkler, yazı tipleri, simgeler, ortak bileşenler
app/ui/login.py             Giriş ekranı
app/ui/main_window.py       Ana pencere
app/ui/message_list.py      İleti listesi
app/ui/reading_pane.py      Okuma bölmesi
app/ui/compose.py           İleti yazma ve gönderim politikaları
app/ui/rich_editor.py       Zengin metin editörü (biçim, liste, bağlantı, resim; HTML'e / HTML'den çeviri)
app/compose_html.py         Alıntı ve taslak HTML'i (bölüm işaretleri, satır içi resimler)
app/ui/draft_sync.py        Taslakların sunucuya sırayla yüklenmesi, çevrimdışı kuyruk
app/categories.py           Outlook kategori renkleri ve ana liste önbelleği
app/ui/main_organize.py     Kategorize etme ve konuşma görünümü
app/ui/address_book.py      Adres defteri ve şirket dizini
app/ui/settings_dialog.py   Ayarlar
app/ui/dialogs.py           Parola istemi, denetim kaydı
app/ui/main_features.py     Bildirimler, sabitleme/erteleme, giden kutusu, kurallar, otomatik yanıt, komut paleti
app/ui/features.py          Kurallar, hızlı metinler, otomatik yanıt, tarih seçimi, kısayollar pencereleri
app/ui/toast.py             Masaüstü bildirim kartları
app/ui/palette.py           Komut paleti (Ctrl+K)
app/ui/contact_card.py      Kişi kartı
app/ui/attachment_view.py   Ek önizleyici (resim / PDF / metin)
app/ui/signature_editor.py  İmza düzenleyici
app/ui/htmlview.py          Hafif HTML görüntüleyici (imza önizlemesi)
app/signatures.py           İmza şablonları, HTML gövde ve satır içi resimler
app/preview.py              Ek önizleme işleyicileri (ayrı süreçte)
app/rules.py                Kural motoru
app/pst.py                  Outlook .pst okuyucu (NDB / LTP / ileti katmanı, LZFu RTF, HTML çıkarma)
app/pst_index.py            PST bulma, listesi ve ayrı süreçte önbelleğe indeksleme
app/ui/pst_view.py          PST görüntüleyici penceresi
app/ui/pst_nav.py           Gezinti bölmesinde veri dosyaları, pencereye bırakılan dosyalar
app/ui/server_search.py     Sunucuda arama (arama bandı durumu)
app/ui/dnd.py               Gezgin'den sürükle-bırak (WM_DROPFILES)
app/attachments_save.py     Ekleri toplu kaydetme
app/security.py             Kimlik avı sezgileri
app/parsing.py              MIME ayrıştırma süreç havuzu
data/                       config.json, *.db, app.log (çalışınca oluşur)
```

## Notlar

- Microsoft 365 üzerinden gönderimde ileti boyutu yaklaşık 4 MB ile sınırlıdır.
- Gerçek sunucuyla ilk kullanımda Gizli (Bcc) alıcıların doğru iletildiğini bir test iletisiyle doğrulayın.
- Hata ayrıntıları `data/app.log` dosyasına yazılır.

## Exe olarak derleme (Windows)

Proje klasöründeki **build.bat** dosyasına çift tıklayın. Betik PyInstaller'ı ve bağımlılıkları kurar, simgeyi üretir ve derler.

| Komut | Çıktı | Not |
|---|---|---|
| `build.bat` | `dist\KurumsalPosta\KurumsalPosta.exe` | Klasör sürümü, en hızlı açılış. Klasörü bütün olarak taşıyın. |
| `build.bat tek` | `dist\KurumsalPosta.exe` | Tek dosya. Taşıması kolay, açılışı birkaç saniye yavaş. |
| `build.bat setup` | `dist\KurumsalPosta_Kurulum_<sürüm>.exe` | Kurulum sihirbazı. Inno Setup 6 gerekir (`winget install JRSoftware.InnoSetup`). |

Otomatik derlemede `NOPAUSE=1` ortam değişkeni betiğin sonda beklemesini kapatır.

**Veri klasörü:** exe'nin yanında `data` klasörü varsa orası kullanılır (taşınabilir kullanım). Yoksa veriler `%LOCALAPPDATA%\Kurumsal Posta` altına yazılır. Kaynak koddan çalışırken proje içindeki `data/` kullanılır. `KURUMSAL_POSTA_DATA` ortam değişkeni hepsini geçersiz kılar.

## Geliştirici ekibi için notlar

**Sürüm çıkarma**
1. `app/__init__.py` içindeki `__version__` ve `build/version_info.txt` (filevers, prodvers, FileVersion,
   ProductVersion) aynı sürüme getirilir.
2. `build.bat setup` (kurulum) ve gerekirse `build.bat tek` (tek dosya) çalıştırılır.
3. Kurulum aynı `AppId` ile eski sürümün üzerine kurulur; kullanıcı verisi ve ayarları korunur.
   `build/KurumsalPosta.iss` içindeki `AppId` **değiştirilmemelidir**.

**Kuruma özel varsayılanlar** (`app/config.py` → `CompanySettings`)
- `company_name`, `it_support`, `internal_domains`, `brand_color`, yasal uyarı metni ve gönderim politikaları.
- `feedback_email`: *Yardım → Geri bildirim gönder* alıcısı. **Şu an boş**; ekip/kurum adresi yazılmalıdır
  (kişisel adres yazmayın). Kullanıcı arayüzünden değiştirilemez, her açılışta koddaki değer geçerlidir.
- Microsoft 365 için uygulama (istemci) kimliği ve kiracı kimliği kodda değil, kullanıcının giriş ekranında
  (*Gelişmiş*) girilir.

**Güvenlik kuralları (bilerek konmuş kısıtlar)**
- Kişi, grup ve şirket dizini salt okunurdur: `backend_base.guard_directory_write` dizine yazan her
  isteği engeller. Adres defteri sunucuda değişiklik yapmaz.
- Sunucu / bağlantı ayarları Ayarlar penceresinde gösterilmez (yalnızca giriş ekranının *Gelişmiş* bölümünde).
- Parolalar Windows Kimlik Bilgisi Yöneticisi'nde, Microsoft 365 belirteçleri DPAPI ile şifreli saklanır;
  depoya veya günlüğe yazılmaz.

**Geliştirme ve test**
- Sunucuya bağlanmadan denemek için `python main.py --demo`. Test betikleri gerçek sunucuda değişiklik
  yapmamalı; `KURUMSAL_POSTA_DATA` ile geçici bir veri klasörü kullanın.
- Uzun işler (eşitleme, sunucu yazmaları, ek ayrıştırma) arka plan iş parçacıklarında / ayrı süreçte yapılır;
  arayüz iş parçacığında ağ çağrısı yapmayın.
- `data/`, `data_demo/`, `dist/`, `build/work/` ve günlükler `.gitignore` ile depo dışındadır.

## Lisans

Bu proje [MIT Lisansı](LICENSE) ile sunulan açık kaynak bir yazılımdır.
