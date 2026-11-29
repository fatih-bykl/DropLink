# 🔊 DropLink — LAN Üzerinden Düşük Gecikmeli Sistem Sesi Aktarımı

Aynı yerel ağdaki (kablolu veya Wi-Fi) iki bilgisayar arasında, bir bilgisayarda çalan **tüm sistem
sesini** (YouTube, oyun, müzik, film…) diğer bilgisayarın hoparlöründen veya kulaklığından **anlık** olarak çalar.
Sanal ses kablosu ya da ek sürücü gerektirmez. **Windows** ve **Linux** her yönde birlikte çalışır:
Windows → Windows, Linux → Linux, Windows → Linux, Linux → Windows.

---

## 📥 İndirme Bağlantıları (Sürüm v1.0.0)

Doğrudan kullanıma hazır en güncel sürüm paketleri:

| Platform | Paket Türü | Doğrudan İndirme Bağlantısı | Açıklama |
| :--- | :--- | :--- | :--- |
| 🪟 **Windows 10 / 11 (64-bit)** | **Kurulum Sihirbazı (.exe)** | [**DropLink-Setup-1.0.0.exe**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Setup-1.0.0.exe) | **Önerilen.** Türkçe kurulum sihirbazı; Başlat menüsü ve masaüstü kısayolu ekler, güvenlik duvarı izinlerini ayarlar. Python gerekmez. |
| 🪟 **Windows 10 / 11 (64-bit)** | **Taşınabilir Arşiv (.zip)** | [**DropLink-Windows-v1.0.0.zip**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Windows-v1.0.0.zip) | Kurulum yapmadan klasörden çalıştırmak için (`DropLink.exe`). |
| 🐧 **Linux** (Ubuntu, Debian, Mint, Fedora, openSUSE, Arch, CachyOS) | **Otomatik Kurulum (.tar.gz)** | [**DropLink-Linux-v1.0.0.tar.gz**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Linux-v1.0.0.tar.gz) | **Önerilen.** Arşivi açıp `./install.sh` çalıştırın; menü, masaüstü kısayolu ve `droplink` komutu eklenir. Arch/CachyOS'ta `./install-cachyos.sh` ile pacman paketi olarak da kurulabilir. |
| 🐧 **Linux** | **Sıkıştırılmış Arşiv (.zip)** | [**DropLink-Linux-v1.0.0.zip**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Linux-v1.0.0.zip) | Aynı içerik, zip biçiminde. |
| 🔐 Tümü | Sağlama toplamları | [**SHA256SUMS.txt**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/SHA256SUMS.txt) | İndirilen dosyaların bütünlüğünü doğrulamak için. |

Tüm sürümleri ve değişiklik geçmişini incelemek için: **[GitHub Releases Sayfası](https://github.com/fatih-bykl/DropLink/releases)**

> 🍎 **macOS** şu an desteklenmiyor: macOS sistem sesini ek bir sanal ses sürücüsü olmadan yakalamaya izin vermiyor.

---

## 🚀 Hızlı Başlangıç

### 🪟 Windows Kullanıcıları İçin
1. [**DropLink-Setup-1.0.0.exe**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Setup-1.0.0.exe) dosyasını indirin.
2. Çift tıklayın. Windows SmartScreen *"Windows bilgisayarınızı korudu"* uyarısı gösterirse
   **Ek bilgi → Yine de çalıştır** deyin (kurulum dosyası dijital olarak imzalı değildir).
3. Sihirbazda **İleri → Kur → Bitir**. Kurulum bitince DropLink otomatik açılır.
4. Sonraki açılışlar için Başlat menüsünde veya masaüstünde **DropLink** kısayolunu kullanın.

Kurulum sihirbazı:
- uygulamayı `C:\Program Files\DropLink` klasörüne kurar,
- Başlat menüsü ve (isteğe bağlı) masaüstü kısayolu ekler,
- isteğe bağlı olarak Windows açılışında sistem tepsisinde başlatır,
- alıcı modu ve otomatik keşif için Windows Güvenlik Duvarı'nda UDP **50500** ve **50555**'e
  (özel ve etki alanı ağlarında) izin verir,
- **Ayarlar → Uygulamalar** listesine eklenir; kaldırıldığında güvenlik duvarı kuralını da siler.

### 🐧 Linux Kullanıcıları İçin
1. [**DropLink-Linux-v1.0.0.tar.gz**](https://github.com/fatih-bykl/DropLink/releases/download/v1.0.0/DropLink-Linux-v1.0.0.tar.gz) arşivini indirin.
2. Terminalde açıp kurun:
   ```bash
   tar xzf DropLink-Linux-v1.0.0.tar.gz
   cd DropLink-1.0.0
   ./install.sh
   ```
3. Uygulama menüsünden **DropLink**'i açın veya terminalde `droplink` yazın.

`install.sh` eksik sistem paketlerini (Python, PortAudio, libpulse) dağıtımınızın paket yöneticisiyle
(`apt`, `dnf`, `pacman`, `zypper`) kurar; uygulamayı `~/.local/share/droplink` altına kendi Python sanal
ortamıyla yerleştirir; ufw veya firewalld açıksa ses portlarına izin vermeyi önerir.
Kaldırmak için: `~/.local/share/droplink/uninstall.sh`

#### CachyOS / Arch Linux — pacman paketi olarak kurulum
Bağımlılıkları resmi depolardan alan gerçek bir `droplink` paketi üretip kurar:

```bash
git clone https://github.com/fatih-bykl/DropLink.git
cd DropLink
./install-cachyos.sh
```

- Güncelleme: `git pull && ./install-cachyos.sh`
- Kaldırma: `sudo pacman -R droplink` (ayarlar `~/.config/DropLink/` altında kalır)
- Depolarda bulunmayan `sounddevice` ve `soundcard` (saf Python) paketin içine gömülür.

---

## 🎧 Kullanım

1. **Alıcı bilgisayar** (sesin çalacağı): Mod → *Alıcı (Ses Al)*, çıkış aygıtını seçin, **Başlat**.
   Ekranda bu bilgisayarın IP adresi görünür.
2. **Gönderici bilgisayar** (sesin kaynağı): Mod → *Gönderici (Ses Ver)*, kaynağı seçin
   (sistem sesi için **🔊 Varsayılan hoparlör (WASAPI Loopback)** veya Linux'ta **Monitor** kaynağı),
   *Ağda bulunan alıcılar* listesinden alıcıya tıklayın (veya IP'yi elle yazın), **Başlat**.
3. Bağlantıyı denemek için önce **🧪 Test tonu** kaynağını kullanabilirsiniz.

Alıcıda ses seviyesi, sessize alma ve jitter buffer **aktarım sırasında** değiştirilebilir.
Pencere kapatıldığında uygulama sistem tepsisinde çalışmaya devam eder (tepsi menüsünden Başlat/Durdur/Çıkış).

### Önerilen ayarlar

| Ağ | Jitter Buffer | FEC | Beklenen uçtan uca gecikme |
| :--- | :--- | :--- | :--- |
| Kablolu Ethernet | 10–20 ms | kapalı | ~25–45 ms |
| İyi 5 GHz Wi-Fi | 30–40 ms | açık | ~45–70 ms |
| Kalabalık / 2.4 GHz Wi-Fi | 60–100 ms + Uyarlamalı | açık | ~80–140 ms |

Kalite profilleri: **48 kHz / 16-bit** (varsayılan, kayıpsız, ~1.6 Mbps),
**48 kHz / 32-bit float** (sistem karıştırıcısının ürettiği verinin birebir kopyası, ~3.2 Mbps) ve 44.1 kHz seçenekleri.

---

## ⚙️ Özellikler

- **Ek sürücüsüz sistem sesi yakalama:** Windows'ta WASAPI Loopback, Linux'ta PipeWire/PulseAudio *monitor* kaynakları.
- **Düşük gecikme:** Paket başına ~3.6–5 ms ses; kablolu ağda uçtan uca ~25–45 ms.
- **Uyarlamalı Jitter Buffer:** Yeniden sıralama, kayıp gizleme (PLC), boşalmada yumuşak geçiş (cızırtı yok);
  Wi-Fi takılmalarından sonra gecikme birikmez.
- **Saat kayması düzeltme:** İki ses kartı arasındaki saat farkı, çalma hızı ±%0.5'e kadar fark edilmeden ayarlanarak giderilir.
- **FEC (kayıp koruması):** Tek paket kayıpları ek gecikme olmadan onarılır.
- **Otomatik keşif:** Alıcılar UDP broadcast ve mDNS (`_droplink._udp`) ile kendini duyurur; IP girmeye gerek kalmaz.
- **Canlı telemetri:** Gecikme, kayıp %, bit hızı, tampon, jitter, RTT ve stereo VU metre.
- **Sistem tepsisi:** Arka planda çalışma, açılışta otomatik başlatma (`--minimized`, `--autostart`).
- **Arayüzsüz (headless) mod:** Sunucu, test ve otomasyon için komut satırından çalışma.

---

## 🖥️ Komut Satırı

```bash
droplink --mode receiver --autostart --minimized   # açılışta tepsiden alıcı olarak dinle
droplink --debug                                   # ayrıntılı günlük
```

### Arayüzsüz (headless) mod

Telemetri her saniye tek satır olarak terminale yazılır.

```bash
droplink --list-devices                                                    # aygıt anahtarlarını göster
droplink --headless receiver --output default --jitter 30                  # alıcı
droplink --headless sender --host 192.168.1.50 --source tone --fec         # test tonu gönder
droplink --headless sender --host 192.168.1.50 --source loopback --duration 60   # sistem sesi, 60 sn
```

`--source` ve `--output` için `loopback`/`default`, `tone`, `--list-devices` çıktısındaki anahtar
veya aygıt adının bir parçası kullanılabilir. Alıcıda `--volume 0` sessiz dinler.

> Windows'ta kurulan `DropLink.exe` pencereli bir uygulamadır; headless çıktısını görmek için yönlendirin:
> `"C:\Program Files\DropLink\DropLink.exe" --list-devices > aygitlar.txt`

---

## 🛠️ Sorun Giderme

| Belirti | Çözüm |
| :--- | :--- |
| Alıcı listede görünmüyor | Güvenlik duvarında UDP 50555 açık olmalı; Windows ağ profili *Özel* olmalı; modemde "istemci yalıtımı" kapalı olmalı. IP'yi elle girmek her zaman çalışır. |
| "Gönderiliyor — alıcıdan yanıt yok" | Alıcıda DropLink çalışıyor mu, port aynı mı, alıcıda UDP 50500 açık mı? |
| Ara ara kesilme | Jitter Buffer'ı artırın, *Uyarlamalı* ve *FEC*'i açın; mümkünse 5 GHz Wi-Fi veya kablo kullanın. |
| Windows'ta "Bağlı — kaynakta ses yok" | WASAPI loopback yalnızca ses çalarken veri üretir; bir şey oynatın. |
| Linux'ta kaynak listesi boş | `pipewire-pulse` / `libpulse` kurulu mu? `pactl list short sources` çıktı veriyor mu? |
| Yankı / geri besleme | Aynı bilgisayarda hem gönderici hem alıcı çalıştırıp kendi sesinizi dinlemeyin. |

**Güvenlik duvarı kuralları (elle):**

```powershell
# Windows (yönetici PowerShell) — kurulum sihirbazı bunu otomatik yapar
netsh advfirewall firewall add rule name="DropLink" dir=in action=allow protocol=UDP localport=50500,50555 profile=private
```

```bash
# Linux
sudo ufw allow 50500,50555/udp
# veya
sudo firewall-cmd --permanent --add-port=50500/udp --add-port=50555/udp && sudo firewall-cmd --reload
```

### İsteğe bağlı (Linux): yalnızca belirli uygulamaları aktarmak

Kendi bilgisayarınızda duymadan yalnızca karşıya ses göndermek için sanal bir çıkış oluşturun:

```bash
pactl load-module module-null-sink sink_name=DropLink sink_properties=device.description=DropLink
```

Uygulamaların çıkışını (pavucontrol / KDE ses ayarları) "DropLink" aygıtına yönlendirin ve gönderici kaynağı
olarak **"Monitor of DropLink"** seçin. Kaldırmak için: `pactl unload-module module-null-sink`.

---

## 🧩 Mimari

```
┌──────────────── GÖNDERİCİ ────────────────┐            ┌──────────────────── ALICI ─────────────────────┐
│ Ses yakalama (audio_engine)               │            │ UDP alım (ReceiverWorker / QThread)            │
│  • Win: WASAPI Loopback (PyAudioWPatch)   │   UDP      │   ↓ sıra no. + FEC yedeği                      │
│  • Linux: PipeWire/Pulse ".monitor"       │  ───────▶  │ Jitter Buffer (10–100 ms, uyarlamalı, PLC)     │
│   ↓ stereo'ya indirgeme + soxr resample   │  ≤1400 B   │   ↓ saat kayması (drift) düzeltmeli resampler  │
│ Paketleyici (SenderWorker / QThread)      │  ~5 ms     │ Çıkış (audio callback'i buffer'dan çeker)      │
│   16-bit PCM / 32-bit Float, isteğe FEC   │  ◀───────  │  • Win: WASAPI (sounddevice)                   │
│ Kontrol iş parçacığı: PING→PONG, RAPOR    │  PING/RAPOR│  • Linux: PipeWire/Pulse sink (soundcard)      │
└───────────────────────────────────────────┘            └────────────────────────────────────────────────┘
         ▲  Keşif: UDP broadcast (50555) + mDNS "_droplink._udp"  ◀── Alıcı her saniye kendini duyurur
```

- **Taşıma:** UDP, paket başına ~3.6–5 ms ses; IP parçalanmasını önlemek için paketler ≤1400 bayt.
  DSCP EF işaretlemesiyle Wi-Fi'da "ses" önceliği istenir.
- **Jitter Buffer:** Sıra numarasıyla yeniden sıralama, geç/çift paket ayıklama, kayıp gizleme
  (son bloğun sönümlenerek tekrarı), boşalmada fade-out/fade-in. *Uyarlamalı* modda hedef, ölçülen jitter'a
  ve boşalmalara göre büyür, ağ düzelince kullanıcı değerine geri iner.
- **Saat kayması:** Alıcı tampon doluluğunu izleyip çalma hızını ±%0.5'e kadar ayarlar. Tampon hedefteyken
  örnekler bit-bit aynen geçer (kayıpsız yol).
- **FEC:** Her paket bir önceki bloğun kopyasını da taşır (bant genişliği ×2).
- **Telemetri:** Alıcı 0.5 sn'de bir PING atar (RTT) ve göndericiye rapor yollar.
- **İş parçacıkları:** UI ana iş parçacığında; gönderici/alıcı/keşif/aygıt tarama `QThread`,
  ses G/Ç PortAudio/libpulse iş parçacıklarında. UI'ya veri yalnızca Qt sinyalleriyle gelir.

### Protokol (özet)

| Tür | İçerik |
| :--- | :--- |
| `AUDIO` | `"DRL1"`, tür, format (s16/f32), kanal, blok sayısı, akış kimliği, örnekleme hızı, sıra no., kare sayısı + PCM blokları (blok 1 = FEC yedeği) |
| `PING`/`PONG` | Alıcının `perf_counter` zaman damgası → RTT |
| `REPORT` | Alıcı → gönderici JSON telemetri |
| `HELLO`/`BYE` | Gönderici kalp atışı / akış sonu |
| Keşif | UDP 50555'e JSON: `{app, id, name, port, state, os}` |

---

## 💻 Geliştiriciler İçin

### Kaynaktan çalıştırma

**Windows** (Python 3.11–3.13):
```powershell
py -3.13 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

**Linux** (Python 3.10+):
```bash
# Sistem paketleri
sudo pacman -S --needed portaudio libpulse pipewire-pulse python     # Arch / CachyOS / Manjaro
sudo apt install libportaudio2 libpulse0 python3-venv                # Debian / Ubuntu / Mint
sudo dnf install portaudio pulseaudio-libs                           # Fedora

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

### Paketleme

| Komut | Çıktı |
| :--- | :--- |
| `.\packaging\build.ps1 -Version 1.0.0` | `dist\installer\DropLink-Setup-1.0.0.exe` (PyInstaller + [Inno Setup 6/7](https://jrsoftware.org/isdl.php)) |
| `.\packaging\release.ps1 -Version 1.0.0` | `dist\release\` altında sürümdeki tüm indirme dosyaları + `SHA256SUMS.txt` |
| `cd packaging/arch && makepkg -si` | Arch / CachyOS `droplink` paketi |

---

## 📁 Proje Dizin Yapısı

```text
DropLink/
├── main.py                  # Giriş noktası, komut satırı seçenekleri, Windows öncelik/zamanlayıcı ayarları
├── ui_main.py               # PyQt6 ana pencere, VU metre, telemetri kartları, sistem tepsisi, ayarlar
├── audio_engine.py          # Aygıt listeleme, yakalama/çalma arka uçları, kanal indirgeme, resampler'lar
├── network_manager.py       # UDP protokolü, Jitter Buffer, SenderWorker / ReceiverWorker (QThread)
├── discovery.py             # UDP broadcast + mDNS ile alıcıların otomatik bulunması
├── headless.py              # Arayüzsüz (komut satırı) mod
├── requirements.txt         # Python bağımlılıkları
├── install.sh               # Genel Linux kurulum betiği (kullanıcı dizinine)
├── install-cachyos.sh       # Arch / CachyOS pacman paketi kurulumu
└── packaging/
    ├── build.ps1            # Windows kurulum dosyası derlemesi
    ├── release.ps1          # Sürüm indirme dosyalarının hazırlanması
    ├── droplink.iss         # Inno Setup kurulum betiği
    ├── make_icon.py         # Uygulama simgesinden .ico üretimi
    ├── arch/                # PKGBUILD ve pacman kurulum kancaları
    └── linux/               # .desktop girdisi ve SVG simge
```

---

## 👨‍💻 Geliştirici & Lisans

- **Geliştirici:** Fatih Bıyıklı
- **Web Sitesi:** [internetsihirbazi.com](https://www.internetsihirbazi.com)
- **GitHub:** [github.com/fatih-bykl/DropLink](https://github.com/fatih-bykl/DropLink)
- **Lisans:** [MIT](LICENSE)
