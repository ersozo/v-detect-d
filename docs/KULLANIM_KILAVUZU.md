# V-Detect Kullanım Kılavuzu

V-Detect, IP kameralardan gelen görüntüde yapay zekâ ile nesne tespiti yapar; tanımladığınız bölgelerde ve kurallara
göre alarm üretir ve sonucu Siemens S7 PLC'lere bit olarak gönderir. Bu kılavuz uygulamayı kuran ve kullanan
operatör / bakım personeli içindir.

## İçindekiler

1. [Kurulum ve ilk çalıştırma](#1-kurulum-ve-ilk-çalıştırma)
2. [Ana pencere](#2-ana-pencere)
3. [Kamera ekleme ve düzenleme](#3-kamera-ekleme-ve-düzenleme)
4. [Bölge çizimi](#4-bölge-çizimi)
5. [Alarm kuralları](#5-alarm-kuralları)
6. [PLC ayarları](#6-plc-ayarları)
7. [Kamera arızası](#7-kamera-arızası)
8. [Veri toplama (model eğitimi için)](#8-veri-toplama-model-eğitimi-için)
9. [Kayıtlar: olaylar, görseller ve Log](#9-kayıtlar-olaylar-görseller-ve-log)
10. [Bilgisayar açılınca otomatik başlatma](#10-bilgisayar-açılınca-otomatik-başlatma)
11. [Sorun giderme](#11-sorun-giderme)
12. [Veri klasörü ve yedekleme](#12-veri-klasörü-ve-yedekleme)

---

## 1. Kurulum ve ilk çalıştırma

**Windows:** `VDetect_Setup.exe` ile kurun ve masaüstü / başlat menüsü kısayolundan çalıştırın.
**Linux:** AppImage dosyasını çalıştırılabilir yapıp (`chmod +x`) çalıştırın.

İlk açılışta:

- Kurulum paketinde model yoksa `yolo26n` modeli internetten indirilir ve dönüştürülür. Bu birkaç dakika
  sürebilir; bu sırada kamera kartında geçici olarak **⚠ Arıza** görülebilir, dönüşüm bitince kendiliğinden kalkar.
- Kurumsal ağ indirmeyi engellerse `yolo26n.pt` dosyasını başka bir yerden indirip veri klasöründeki `models`
  klasörüne kopyalayın (bkz. [Bölüm 12](#12-veri-klasörü-ve-yedekleme)).

Ayarların, görsellerin ve kayıtların tutulduğu klasör: **Windows** `%APPDATA%\VDetect`,
**Linux** `~/.local/share/v-detect`.

---

## 2. Ana pencere

![Ana pencere](images/ana_pencere.png)

**Üst çubuk**

| Öğe            | İşlev                                                                                     |
| -------------- | ----------------------------------------------------------------------------------------- |
| PLC durumu     | `PLC: online` (en az bir PLC bağlı) / `PLC: offline` / PLC tanımlı değilse gri `PLC`       |
| PLC Ayarları   | PLC ekleme, düzenleme, silme ([Bölüm 6](#6-plc-ayarları))                                  |
| Kamera Ekle    | Yeni kamera ([Bölüm 3](#3-kamera-ekleme-ve-düzenleme))                                     |
| Rapor          | Sağdaki **Son Tespitler** panelini aç / kapat                                              |
| Log            | Uygulama kayıtları penceresi ([Bölüm 9](#9-kayıtlar-olaylar-görseller-ve-log))              |

**Kamera kartı**

| Buton           | İşlev                                                                                    |
| --------------- | ---------------------------------------------------------------------------------------- |
| Durdur / Başlat | Kamerayı durdurur veya başlatır (durdurulan kamera arıza sayılmaz)                         |
| ⚙               | Veri toplama ayarları ([Bölüm 8](#8-veri-toplama-model-eğitimi-için))                      |
| Kaydet / Durdur | Veri toplamayı başlatır / bitirir                                                          |
| Düzenle         | Kamera ayarları                                                                          |
| Sil             | Kamerayı siler (onay istenir)                                                            |

- **Alarm** olduğunda kartın arka planı kameraya seçilen alarm rengine döner.
- **⚠ Arıza** etiketi kamera arızasını gösterir; fareyle üzerine gelince nedeni görünür.
- Bir kameranın görüntüsüne **çift tıklayınca** sadece o kamera büyük gösterilir; tekrar çift tıklayınca ızgaraya dönülür.
- **F11** tam ekranı açar / kapatır. **Esc** tam ekrandan çıkar; tam ekranda değilken **uygulamayı kapatır**.

**Son Tespitler paneli**: alarm ve arızaların listesi. Bir alarm satırına **çift tıklayınca** o ana ait görsel açılır.
*Temizle* listeyi temizler (kayıtlar silinmez), *Klasör* görsel klasörünü açar.

---

## 3. Kamera ekleme ve düzenleme

![Kamera ayarları](images/kamera_ayarlari.png)

**Bağlantı Ayarları**

| Alan           | Açıklama                                                                                   |
| -------------- | ------------------------------------------------------------------------------------------ |
| Adı            | Benzersiz olmalı; görseller bu ada sahip klasöre kaydedilir. Ad değişirse klasör de taşınır. |
| IP Adresi      | Sadece IP veya host adı (port ve yol ayrı alanlara)                                         |
| Port           | RTSP portu (genellikle 554)                                                                |
| Kullanıcı Adı / Parola | Kamera giriş bilgileri (parola zorunlu)                                            |
| RTSP Yolu      | Kameranın akış yolu, ör. `/stream1` veya `/Streaming/Channels/101` (kamera belgesine bakın) |
| Kamera Aktif   | Kapalıysa kamera kaydedilir ama çalıştırılmaz                                              |

**Yapay Zeka Ayarları**

| Alan        | Açıklama                                                                                         |
| ----------- | ------------------------------------------------------------------------------------------------ |
| YOLO Model  | `n` en hızlı … `x` en hassas. Çok kamerada `n` veya `s` önerilir.                                  |
| Özel Model  | Kendi eğittiğiniz model: `models` klasöründeki dosya adı (`best.pt`, uzantısız `best` de olur) veya tam yol. Dosya yoksa kayıt sırasında uyarı verilir. Ayrıntı aşağıda. |
| Sınıf ID    | Tespit edilecek sınıflar, virgülle: ör. `0` veya `0,2,7`. Standart modelde: 0 insan, 1 bisiklet, 2 araba, 3 motosiklet, 5 otobüs, 7 kamyon. Özel modelde eğitimdeki sınıf sırası geçerlidir. |
| Kare Atla   | `0` her kare; `N` → her N+1 karede bir tespit (işlemci yükünü azaltır)                              |
| Güven       | 0,10–1,00. Düşük değer daha çok (ve daha çok hatalı) tespit, yüksek değer daha az tespit           |
| Bölge Seç / Düzenle | Bölge editörü ([Bölüm 4](#4-bölge-çizimi))                                               |
| Alarm Kuralı Ayarla | Kurallar ([Bölüm 5](#5-alarm-kuralları)); aktif kural sayısı butonda görünür               |

> Bölge ve alarm kuralı için kameranın önce kaydedilmiş olması gerekir.

**Özel model ve OpenVINO dönüşümü**

- `.pt` modeli verildiğinde kamera ilk açılışta modeli OpenVINO'ya dönüştürür ve yanına `best_openvino_model`
  klasörünü oluşturur (Linux paketinde `best.onnx`). Bu 1–2 dakika sürebilir; sonraki açılışlar hızlıdır.
- Dönüşüm başarısız olursa model PyTorch ile (daha yavaş) çalışır; Log penceresinde uyarı ve elle dönüşüm komutu görünür.
- Model hiç yüklenemezse kartta **⚠ Arıza** görünür; nedeni (ör. *Model dosyası bulunamadı*) ipucu ve olay listesinde yazar.
- Elle dönüşüm (Python + ultralytics kurulu bir bilgisayarda):
  `python scripts/prepare_models.py yol/best.pt` veya `yolo export model=best.pt format=openvino half=True`.
  Ardından `best.pt` ve `best_openvino_model` klasörünü birlikte `models` klasörüne kopyalayın.

**Görüntü Ayarları**

- **Alarm Flash Rengi**: alarmda kart arka plan rengi.
- **Yüzleri Bulanıklaştır**: tespit edilen kişilerin baş bölgesini görüntüde bulanıklaştırır.
- **Görüntü Kırpma (Gizlilik)**: ekranda ve kaydedilen görsellerde yalnızca seçilen alan görünür; tespit yine
  tüm görüntüde yapılır. *Görsel Olarak Seç* ile fareyle alan seçebilirsiniz.

**PLC Ayarları** (kameraya ait çıkışlar)

| Sütun                 | Açıklama                                                                          |
| --------------------- | --------------------------------------------------------------------------------- |
| PLC (onay kutusu)     | Bu kameranın alarmı / arızası işaretli PLC'ye gönderilir                           |
| DB                    | `PLC` = PLC ayarlarındaki DB; farklı bir DB numarası da girilebilir                |
| Alarm Byte / Bit      | Bu kameraya özel alarm biti (`Yok` = kullanılmaz)                                  |
| Arıza Byte / Bit      | Bu kameraya özel arıza biti (`Yok` = kullanılmaz)                                  |

Kameraya özel bit girilmese bile işaretli PLC'nin ortak *Tetik (Detection)* ve *Kamera Arızası* bitleri çalışır.

---

## 4. Bölge çizimi

![Bölge editörü](images/bolge_editoru.jpg)

1. Görüntü üzerinde köşe noktalarına sırayla **tıklayın** (en az 3 nokta).
2. Şekli kapatmak için **ilk noktaya yakın tıklayın** (sarı nokta) veya **çift tıklayın**.
3. Sağda bölgeye bir **ad** verin, gerekirse **Bölge Rengi** düğmesine tıklayıp renk seçin
   (alarm rengi seçimiyle aynı pencere) ve **Listeye Ekle**'ye basın.
   Renk yalnızca görseldir (editör, canlı görüntü, kayıtlı görüntüler); alarm mantığını etkilemez.
   Her yeni bölge için henüz kullanılmamış bir renk otomatik önerilir.
   Mevcut bir bölgenin rengini değiştirmek için listeden bölgeyi seçip **Bölge Rengi** düğmesiyle yeni rengi seçin.
4. Gerekirse başka bölgeler çizin, sonra **Kaydet**.

- *Geri Al* son noktayı, *Çizimi Temizle* henüz eklenmemiş çizimi siler.
- *Seçili Bölgeyi Sil* listedeki bölgeyi kaldırır. Bölge bir alarm kuralında kullanılıyorsa uyarı verilir;
  silinen bölgeye bağlı kural artık alarm üretmez.
- Bölge tanımlıysa yalnızca bölge içindeki nesneler (nesne merkezi bölgedeyse) dikkate alınır. Bir nesne
  üst üste binen birden çok bölgedeyse her birinde sayılır.
- Kamera çalışmıyorsa editör "Görüntü alınamadı" mesajı gösterir; önce kamerayı başlatın.

---

## 5. Alarm kuralları

Alarm kuralı kullanılmıyorsa: **bölgelerde herhangi bir tespit = alarm**.
Alarm kuralı ile alarmın ne zaman oluşacağını siz belirlersiniz: *"Bölgede şu sınıftan şu kadar varsa / yoksa"*.

![Alarm kuralı](images/alarm_kurali.png)

**Kural** = `<Bölge>'de <Sınıf ID> sayısı <koşul> <Adet>`

| Koşul                 | Örnek kullanım                                         |
| --------------------- | ------------------------------------------------------ |
| az ise (<)            | Eksik parça: vida sayısı < 4                            |
| az veya eşit ise (≤)  |                                                        |
| eşit ise (=)          | Tam N adet olmalı / ör. boş alan: insan = 0             |
| eşit değil ise (≠)    | Adet tam tutmuyorsa (eksik veya fazla)                  |
| fazla veya eşit ise (≥) | Yasak bölgede en az 1 kişi                            |
| fazla ise (>)         | Fazla nesne / kalabalık                                 |

**Alarm şartı**

- **Tüm kurallar sağlanınca (VE)**: bütün kurallar aynı anda sağlanmalı.
- **Herhangi bir kural sağlanınca (VEYA)**: tek bir kural yeterli.

> Eksik parça kontrolünde genellikle **VEYA** gerekir: "vida < 4" **veya** "somun < 2" → hangisi eksikse alarm.
> **VE** seçilirse alarm sadece ikisi birden eksikse oluşur.

**Kararlılık süresi** (varsayılan 1000 ms): koşul bu süre boyunca kesintisiz sağlanınca alarm oluşur, aynı süre
boyunca sağlanmayınca kalkar. Anlık yanlış tespitlerde alarm titremesini önler.

**Değerlendirme koşulu** (kurallar ne zaman kontrol edilsin?)

| Mod                                | Ne zaman?                                                       | Kullanım                                          |
| ---------------------------------- | -------------------------------------------------------------- | ------------------------------------------------- |
| Her zaman                          | Sürekli                                                         | Sürekli izlenen alanlar                           |
| Ana parça bölgede görüldüğünde     | Seçilen sınıftan en az *N* adet seçilen bölgedeyken             | Hat boşken alarm olmasın; parça gelince kontrol    |
| PLC tetik biti 1 iken              | PLC'deki seçilen bit 1 olduğu sürece                            | Parça istasyona geldiğinde PLC kontrolü başlatır   |

**Kurala özel PLC biti** (isteğe bağlı): o kural sağlandığında 1 olur; PLC hangi parçanın eksik olduğunu bilir.

**Canlı sütunu**: kayıtlı kuralların o anki sayımını gösterir (`görülen 2`); sağlanan kural kırmızı ⚠ ile işaretlenir.
Kuralı devreye alırken parçayı kameraya gösterip sayımları buradan kontrol edin.

> Kural değişiklikleri kamerayı yeniden başlatmadan anında uygulanır.

### Örnek: eksik parça kontrolü

1. Bölge editöründe parçanın tamamını kapsayan **Gövde** ve kapak bölgesini kapsayan **Kapak** bölgelerini çizin.
2. Alarm kuralında:
   - Alarm şartı: **Herhangi bir kural sağlanınca (VEYA)**
   - Değerlendirme: **Ana parça bölgede görüldüğünde** — Bölge: Gövde, Sınıf: gövde sınıfının ID'si, En az: 1
   - Kural 1: Gövde — vida sınıfı — **az ise (<)** — 4 — PLC: Ana PLC Byte 3 Bit 0
   - Kural 2: Kapak — somun sınıfı — **az ise (<)** — 2
3. Kaydedin ve **Canlı** sütunundan sayımları doğrulayın.

---

## 6. PLC ayarları

**PLC Ayarları** butonu kayıtlı PLC'leri listeler; *PLC Ekle*, *Düzenle*, *Sil*.

![PLC yönetimi](images/plc_yonetimi.png) ![PLC ayarları](images/plc_ayarlari.png)

| Alan                       | Açıklama                                                                   |
| -------------------------- | -------------------------------------------------------------------------- |
| Adı / Aktif                | Pasif PLC'ye bağlanılmaz                                                   |
| IP Adresi, Rack, Slot      | S7-1200/1500 için genellikle Rack 0, Slot 1; S7-300 için Rack 0, Slot 2      |
| DB Numarası                | Bitlerin yazılacağı veri bloğu (varsayılan)                                |
| Lifebit Byte / Bit         | Uygulama çalıştıkça saniyede ~10 kez 0/1 değişir (PLC "V-Detect yaşıyor" kontrolü) |
| Tetik (Detection) Byte / Bit | Bu PLC'ye bağlı kameralardan **herhangi biri alarmda** ise 1               |
| Kamera Arızası Byte / Bit  | Bu PLC'ye bağlı kameralardan **herhangi biri arızalı** ise 1 (boş = kullanılmaz) |

Bitler 0–7 arasındadır. V-Detect sadece kendi bitlerini değiştirir; aynı byte'taki PLC programına ait diğer bitlere
dokunmaz.

**Hangi bit ne zaman 1 olur?**

| Bit                    | Nerede tanımlanır       | 1 olduğu durum                                   |
| ---------------------- | ----------------------- | ------------------------------------------------ |
| Lifebit                | PLC ayarları            | Her döngüde değişir                              |
| Tetik (Detection)      | PLC ayarları            | Bağlı kameralardan biri alarmda                  |
| Kamera Arızası (ortak) | PLC ayarları            | Bağlı kameralardan biri arızalı                  |
| Kamera alarm biti      | Kamera ayarları         | O kamera alarmda                                 |
| Kamera arıza biti      | Kamera ayarları         | O kamera arızalı                                 |
| Kural biti             | Alarm kuralı            | O kural sağlanıyor                               |
| Tetik biti (okunur)    | Alarm kuralı            | PLC yazar; 1 iken kurallar değerlendirilir        |

> PLC bağlantısı koparsa 30 saniyede bir yeniden bağlanılır. PLC'nin IP / rack / slot ayarı değiştirilince eski
> bağlantı hemen kapatılır.

---

## 7. Kamera arızası

Çalışan bir kamera aşağıdaki durumlardan biri **3 saniye** sürerse arızalı sayılır:

| Arıza nedeni                     | Açıklama                                                      |
| -------------------------------- | ------------------------------------------------------------- |
| Kameradan görüntü alınamıyor     | 5 sn boyunca görüntü yok (açılışta 60 sn beklenir)             |
| Model yüklenemedi                | Yapay zekâ modeli yüklenemedi; tespit yapılamıyor              |
| PLC tetik biti okunamıyor        | Kural "PLC tetik biti" modunda ve tetik PLC'si okunamıyor      |

Arızada: kartta **⚠ Arıza** görünür, *Son Tespitler*'e ve kayıtlara yazılır, tanımlıysa arıza bitleri 1 olur.
Arıza sırasında o kamera **alarm üretmez**. Durdurulan kamera ve veri toplama arıza sayılmaz.

---

## 8. Veri toplama (model eğitimi için)

Kendi modelinizi eğitmek için ham görüntü toplar.

![Veri toplama](images/veri_toplama.png)

1. Kamera kartında **⚙** ile modu seçin: **Kare Kaydet** (her N karede bir görsel) veya **Video Kaydet**.
2. **Kaydet** ile başlatın; buton kırmızı **Durdur**'a döner. Tekrar basınca kayıt biter.

- Her başlatma yeni bir oturum klasörü açar: `captures/<kamera adı>/training/session_<zaman>/`.
- Kayıt sırasında işlemciyi korumak için **tespit durdurulur**; o kamera alarm üretmez.

---

## 9. Kayıtlar: olaylar, görseller ve Log

**Alarm görselleri**: alarm sürerken saniyede en fazla bir görsel kaydedilir:
`captures/<kamera adı>/detections/<YY.AA.GG>/<zaman>.jpg`. *Son Tespitler*'de çift tıklama ile açılır.

**Olay geçmişi**: alarm ve arızaların başlangıç / bitişi `events.db` dosyasında tutulur (90 günden eskiler silinir).

**Log penceresi** (üst çubukta **Log**): uygulamanın canlı kayıtları — kamera bağlantısı, model yükleme,
PLC bağlantısı ve hatalar.

![Log penceresi](images/log_penceresi.png)

- **Seviye**: Tümü / Bilgi ve üstü / Uyarı ve üstü / Sadece hatalar. Uyarılar sarı, hatalar kırmızı.
- **Kaynak**: tümü, Sistem, PLC veya tek bir kamera. **Ara** kutusu ile metin arama.
- **Log Klasörünü Aç**: kayıtlar ayrıca `logs/vdetect.log` dosyasına yazılır (5 MB × 5 dosya). Destek isterken bu
  dosyayı gönderin. Parolalar kayıtlarda `***` olarak gizlenir.

---

## 10. Bilgisayar açılınca otomatik başlatma

Komut satırında bir kez çalıştırın:

- **Windows**: `"C:\Program Files\V-Detect\VDetect.exe" --install-autostart`
- **Linux**: `./V-Detect-1.0.0-x86_64.AppImage --install-autostart`

Sonraki oturum açılışlarında V-Detect tam ekran başlar. Kaldırmak için aynı komutu `--remove-autostart` ile
çalıştırın. Linux'ta AppImage dosyasını taşırsanız komutu yeniden çalıştırın.

---

## 11. Sorun giderme

İlk adım her zaman **Log** penceresine bakmaktır (Seviye: *Uyarı ve üstü*).

| Belirti                                   | Olası neden / çözüm                                                                                   |
| ----------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| Görüntü yok, Log'da `Failed to connect`   | IP, port, kullanıcı/parola veya RTSP yolu yanlış; kamera ağda erişilebilir mi? (VLC ile `rtsp://…` deneyin) |
| ⚠ Arıza: Model yüklenemedi                | İnternet yok / indirme engelli → `yolo26n.pt` dosyasını `models` klasörüne kopyalayın                   |
| `PLC: offline`                            | PLC IP / rack / slot; PLC'de PUT/GET erişimine izin verilmiş mi (S7-1200/1500); DB "optimized access" kapalı mı |
| Alarm hiç oluşmuyor                       | Sınıf ID doğru mu? Değerlendirme koşulu kapalı mı (ana parça görünmüyor / tetik 0)? Canlı sütununa bakın |
| Hat boşken alarm                          | Değerlendirme koşulunu *Ana parça bölgede görüldüğünde* veya *PLC tetik biti* yapın                    |
| Alarm titriyor / yanlış alarm             | Kararlılık süresini artırın, Güven değerini yükseltin, bölgeyi daraltın                                |
| Tespit kaçıyor                            | Güven değerini düşürün, daha büyük model (`s`/`m`) seçin, Kare Atla'yı 0 yapın                         |
| Bölge editöründe görüntü yok              | Kamera durdurulmuş veya bağlantı yok; kamerayı başlatıp *Bölge Düzenle*'yi tekrar açın                  |
| Olay görseli bulunamadı                   | Görsel sadece alarm sırasında ve tespit yapılırken kaydedilir; görsel klasörü silinmiş olabilir          |

---

## 12. Veri klasörü ve yedekleme

Veri klasörü: **Windows** `%APPDATA%\VDetect` · **Linux** `~/.local/share/v-detect`

| Dosya / klasör      | İçerik                                                        |
| ------------------- | ------------------------------------------------------------- |
| `cameras_db.json`   | Kameralar, bölgeler, alarm kuralları, PLC çıkışları            |
| `plcs_db.json`      | PLC'ler                                                       |
| `*.bak`             | Bir önceki kayıtlı ayarlar (otomatik)                          |
| `events.db`         | Alarm / arıza geçmişi                                         |
| `models/`           | Yapay zekâ modelleri                                          |
| `captures/`         | Alarm görselleri ve veri toplama kayıtları                     |
| `logs/`             | Uygulama kayıtları                                            |

- **Yedekleme**: uygulamayı kapatıp bu klasörü kopyalayın. Ayarları başka bilgisayara taşımak için
  `cameras_db.json` ve `plcs_db.json` yeterlidir.
- Ayar dosyası bozulursa uygulama `.bak` yedeğinden otomatik kurtarır; okunamayan dosya silinmez, yanına
  `.invalid-…` / `.unreadable` adıyla saklanır.
- Kamera parolaları `cameras_db.json` içinde şifrelenmeden tutulur; klasöre erişimi sınırlayın.
