; Kurumsal Posta - kurulum sihirbazı (Inno Setup 6).
; Doğrudan derlemeyin; proje kökünde "build.bat setup" kullanın (önce uygulamayı derler, sürümü aktarır).
; Çıktı: dist\KurumsalPosta_Kurulum_<sürüm>.exe

#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif
; Yerel veri kökü: yalnızca testlerde /DDataRoot=... ile değiştirilir
#ifndef DataRoot
  #define DataRoot "{localappdata}"
#endif
#define AppName "Kurumsal Posta"
#define AppExe "KurumsalPosta.exe"
#define Publisher "Kurumsal Posta"

[Setup]
; AppId sabittir: yeni sürümler aynı kimlikle eskisinin üzerine kurulur. DEĞİŞTİRMEYİN.
AppId={{A2FF55F7-FE4B-48D4-9CEA-0EB0B4F6043D}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#Publisher}
AppCopyright=© 2026 {#Publisher}. Tüm hakları saklıdır.
AppComments=Kurumsal e-posta istemcisi
VersionInfoVersion={#AppVersion}
VersionInfoCompany={#Publisher}
VersionInfoDescription={#AppName} Kurulum Sihirbazı
VersionInfoProductName={#AppName}
VersionInfoProductVersion={#AppVersion}
VersionInfoCopyright=© 2026 {#Publisher}

DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
; Güncellemede klasör sayfası atlanır (önceki kurulum yeri kullanılır)
DisableDirPage=auto
LicenseFile=installer\lisans.txt
InfoBeforeFile=installer\bilgi.txt

; Yönetici yetkisi varsa tüm kullanıcılar için Program Files'a; yoksa kullanıcı "yalnızca benim için" seçebilir
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog commandline
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; Uygulama açıksa sihirbaz kapatılmasını ister (main.py bu adla mutex oluşturur)
AppMutex=KurumsalPostaAppMutex
SetupMutex=KurumsalPostaSetupMutex
CloseApplications=yes
RestartApplications=no

WizardStyle=modern
WizardImageFile=installer\wizard_100.bmp,installer\wizard_150.bmp,installer\wizard_200.bmp
WizardSmallImageFile=installer\wizard_small_100.bmp,installer\wizard_small_150.bmp,installer\wizard_small_200.bmp
SetupIconFile=..\assets\app.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
ShowLanguageDialog=no

OutputDir=..\dist
OutputBaseFilename=KurumsalPosta_Kurulum_{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes

[Languages]
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"

[Messages]
SetupWindowTitle={#AppName} {#AppVersion} Kurulumu
BeveledLabel={#Publisher}  •  {#AppName} {#AppVersion}
WelcomeLabel1={#AppName} Kurulum Sihirbazına Hoş Geldiniz
WelcomeLabel2=Bu sihirbaz, {#Publisher} kurumsal e-posta istemcisi [name/ver] uygulamasını bilgisayarınıza kuracaktır.%n%nKurulum yalnızca birkaç dakika sürer. Devam etmeden önce açık olan diğer uygulamaları kapatmanız önerilir.
; Dil dosyasındaki "Sonraki / Önceki / Bitti" yerine kurumsal kurulumlarda alışılmış "İleri / Geri / Son"
ButtonNext=&İleri >
ButtonBack=< &Geri
ButtonFinish=&Son
ClickNext=Devam etmek için İleri, çıkmak için İptal düğmesine tıklayınız.
ClickFinish=Kurulum sihirbazından çıkmak için Son düğmesine tıklayınız.
InfoBeforeClickLabel=Kuruluma devam etmeye hazır olduğunuzda İleri düğmesine tıklayınız.
SelectDirBrowseLabel=Devam etmek için İleri düğmesine tıklayınız. Farklı bir klasör seçmek için Göz at düğmesine tıklayınız.
SelectTasksLabel2=[name] kurulumu sırasında yapılmasını istediğiniz ek işlemleri seçip İleri düğmesine tıklayınız.
ReadyLabel2a=Kuruluma başlamak için Kur düğmesine, ayarları gözden geçirmek veya değiştirmek için Geri düğmesine tıklayınız.
ReadyLabel2b=Kuruluma başlamak için Kur düğmesine tıklayınız.
WizardLicense=Kullanım Koşulları
LicenseLabel=Devam etmeden önce lütfen aşağıdaki bilgileri okuyunuz.
LicenseLabel3=Lütfen aşağıdaki kullanım koşullarını okuyunuz. Kuruluma devam edebilmek için koşulları kabul etmeniz gerekmektedir.
LicenseAccepted=Kullanım koşullarını okudum ve kabul &ediyorum.
LicenseNotAccepted=Kabul et&miyorum.
FinishedHeadingLabel=Kurulum Başarıyla Tamamlandı
FinishedLabelNoIcons=[name] bilgisayarınıza başarıyla kuruldu.%n%nİlk açılışta kurumsal e-posta adresiniz ve parolanızla oturum açınız.
FinishedLabel=[name] bilgisayarınıza başarıyla kuruldu. Uygulamayı Başlat menüsünden veya masaüstündeki kısayoldan açabilirsiniz.%n%nİlk açılışta kurumsal e-posta adresiniz ve parolanızla oturum açınız. Bir sorunla karşılaşırsanız uygulamadaki Yardım > Geri bildirim gönder menüsünü kullanabilirsiniz.%n%n{#AppName}'yı tercih ettiğiniz için teşekkür ederiz.
ConfirmUninstall=%1 ve tüm bileşenleri bilgisayarınızdan kaldırılacak. Devam etmek istiyor musunuz?

[Tasks]
Name: "desktopicon"; Description: "Masaüstüne kısayol oluştur"; GroupDescription: "Kısayollar:"
Name: "startup"; Description: "Windows oturumu açıldığında {#AppName}'yı otomatik başlat"; GroupDescription: "Başlangıç:"; Flags: unchecked

[InstallDelete]
; Güncellemede eski sürümün kitaplık dosyaları kalmasın (kullanıcı verileri burada değildir)
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\KurumsalPosta\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; AppUserModelID, uygulamanın kendi kimliğiyle aynıdır: görev çubuğu gruplaması ve bildirimler doğru çalışır
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "{#Publisher} kurumsal e-posta istemcisi"; AppUserModelID: "Kurumsal.Posta"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Comment: "{#Publisher} kurumsal e-posta istemcisi"; AppUserModelID: "Kurumsal.Posta"; Tasks: desktopicon
Name: "{autostartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: startup

[Run]
Filename: "{app}\{#AppExe}"; Description: "{#AppName}'yı şimdi başlat"; Flags: nowait postinstall skipifsilent runasoriginaluser

[Code]
// Kaldırırken kullanıcıya yerel verilerini (ayarlar, hesaplar, ileti önbelleği) silmek isteyip istemediği sorulur.
// Varsayılan "Hayır": yeniden kurulumda hesaplar ve ayarlar korunur. Sessiz kaldırmada veriye dokunulmaz.
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{#DataRoot}\{#AppName}');
    if DirExists(DataDir) and not UninstallSilent then
      if MsgBox('Bu bilgisayardaki {#AppName} verileriniz (ayarlar, hesaplar ve ileti önbelleği) de silinsin mi?' + #13#10#13#10 +
                'İletilerinizin asıl kopyası posta sunucusunda olduğundan silinmez. ' +
                'Uygulamayı yeniden kuracaksanız "Hayır" seçeneğini kullanınız.',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(DataDir, True, True, True);
  end;
end;
