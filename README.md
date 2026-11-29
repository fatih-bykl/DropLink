# DropLink — LAN Üzerinden Düşük Gecikmeli Sistem Sesi Aktarımı

Aynı yerel ağdaki (kablolu/Wi-Fi) iki bilgisayar arasında, bir bilgisayarda çalan **tüm sistem
sesini** (YouTube, oyun, müzik…) diğer bilgisayarın hoparlöründen/kulaklığından anlık olarak çalar.
Windows ↔ Linux her yönde çalışır (Windows→Windows, Linux→Linux, Windows→Linux, Linux→Windows).

## Mimari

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

* **Taşıma:** UDP, paket başına ~3.6–5 ms ses; paketler IP parçalanmasını önlemek için ≤1400 bayt.
  DSCP EF işaretlemesi ile Wi-Fi'da "ses" önceliği istenir.
* **Jitter Buffer:** Sıra numarasıyla yeniden sıralama, geç/çift paket ayıklama, kayıp gizleme
  (son bloğun sönümlenerek tekrarı), boşalmada fade-out/fade-in (cızırtı yok). *Uyarlamalı* modda hedef,
  ölçülen jitter'a ve boşalmalara göre büyür, ağ düzelince kullanıcı değerine geri iner. Wi-Fi
  takılmasından sonra biriken fazla veri kırpılır, yani gecikme birikmez.
* **Saat kayması (clock drift):** İki ses kartının saati asla aynı değildir. Alıcı, tampon doluluğunu
  izleyip çalma hızını ±%0.5'e kadar *fark edilmeden* ayarlar. Tampon hedefteyken örnekler
  bit-bit aynen geçer (kayıpsız yol).
* **FEC (isteğe bağlı):** Her paket bir önceki bloğun kopyasını da taşır → tek paket kayıpları
  ek gecikme olmadan onarılır (bant genişliği ×2).
* **Telemetri:** Alıcı 0.5 sn'de bir PING atar (RTT) ve göndericiye rapor yollar; her iki tarafta da
  uçtan uca gecikme, kayıp %, bit hızı, tampon, jitter, RTT ve VU metre görünür.
* **Thread modeli:** UI ana iş parçacığında; gönderici/alıcı/keşif/aygıt tarama `QThread`,
  ses G/Ç PortAudio/libpulse iş parçacıklarında. UI'ya veri yalnızca Qt sinyalleriyle gelir.

## Proje Yapısı

| Dosya | Görev |
|---|---|
| `main.py` | Giriş noktası, komut satırı seçenekleri, Windows öncelik/zamanlayıcı ayarları |
| `ui_main.py` | PyQt6 ana pencere, VU metre, telemetri kartları, sistem tepsisi, ayarların saklanması |
| `audio_engine.py` | Aygıt listeleme, yakalama/çalma arka uçları, kanal indirgeme, resampler'lar |
| `network_manager.py` | UDP protokolü, Jitter Buffer, `SenderWorker` ve `ReceiverWorker` (QThread) |
| `discovery.py` | UDP broadcast + mDNS ile alıcıların otomatik bulunması |

## Kurulum

### Windows 10/11

```powershell
py -3.12 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

* Sistem sesini yakalamak için **ek sürücü gerekmez**: kaynak listesinde
  "🔊 Varsayılan hoparlör (WASAPI Loopback)" veya belirli bir hoparlörün loopback'ini seçin.
* VB-Cable gibi sanal bir aygıt kuruluysa o da "🎤 CABLE Output" olarak listede görünür.
* İlk çalıştırmada **Windows Güvenlik Duvarı** izin isteyecektir: *Özel ağlar* için izin verin.
  İzin penceresi çıkmadıysa (yönetici PowerShell):
  ```powershell
  netsh advfirewall firewall add rule name="DropLink UDP" dir=in action=allow protocol=UDP localport=50500,50555 profile=private
  ```
* Ağ profiliniz "Ortak (Public)" ise keşif çalışmayabilir; Ayarlar → Ağ → *Özel* yapın.

### CachyOS / Arch Linux — sisteme kalıcı kurulum (önerilen)

Depodaki kaynak koddan gerçek bir pacman paketi (`droplink`) üretip kurar. Eksik bağımlılıkları pacman ile
yükler, uygulama menüsüne "DropLink" girdisini ve simgesini ekler, terminale `droplink` komutunu ekler.
`ufw` açıksa ses portlarına izin vermeyi de önerir.

```bash
git clone https://github.com/fatih-bykl/DropLink.git
cd DropLink
./install-cachyos.sh
```

* Güncelleme: `git pull && ./install-cachyos.sh`
* Kaldırma: `sudo pacman -R droplink` (ayarlar `~/.config/DropLink/` altında kalır)
* Depolarda bulunmayan `sounddevice` ve `soundcard` (saf Python) paketin içine gömülür;
  diğer tüm bağımlılıklar resmi depolardan gelir.

### Linux (PipeWire veya PulseAudio) — geliştirme ortamı (venv)

Sistem paketleri (PortAudio ve libpulse):

```bash
# Arch / CachyOS / Manjaro
sudo pacman -S --needed portaudio libpulse pipewire-pulse python
# Debian / Ubuntu / Mint
sudo apt install libportaudio2 libpulse0 python3-venv
# Fedora
sudo dnf install portaudio pulseaudio-libs
```

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

* PipeWire sistemlerinde `pipewire-pulse` (çoğu dağıtımda varsayılan) gereklidir; `pactl info` komutu
  "Server Name: PulseAudio (on PipeWire …)" göstermelidir.
* Sistem sesi için **"🔊 Varsayılan çıkışın sesi (Monitor)"** seçin — o an varsayılan hoparlörde
  ne çalıyorsa yakalanır. Belirli bir kartı dinlemek için "Monitor of …" kaynaklarını seçin.
* Güvenlik duvarı açıksa (ufw/firewalld) UDP 50500 ve 50555'e izin verin:
  `sudo ufw allow 50500,50555/udp` veya
  `sudo firewall-cmd --add-port=50500/udp --add-port=50555/udp --permanent && sudo firewall-cmd --reload`

#### İsteğe bağlı: yalnızca belirli uygulamaları aktarmak (PipeWire sanal sink)

Kendi bilgisayarınızda duymadan sadece karşıya ses göndermek isterseniz sanal bir çıkış oluşturun:

```bash
pactl load-module module-null-sink sink_name=DropLink sink_properties=device.description=DropLink
```

Sonra uygulamaların çıkışını (pavucontrol / KDE ses ayarları) "DropLink" aygıtına yönlendirin ve
gönderici kaynağı olarak **"Monitor of DropLink"** seçin. Kaldırmak için:
`pactl unload-module module-null-sink`.

## Kullanım

1. **Alıcı bilgisayar:** Mod → *Alıcı (Ses Al)*, çıkış aygıtını seçin, **Başlat**. Ekranda IP adresi görünür.
2. **Gönderici bilgisayar:** Mod → *Gönderici (Ses Ver)*, kaynağı seçin (sistem sesi için loopback/monitor),
   "Ağda bulunan alıcılar" listesinden alıcıya tıklayın (veya IP'yi elle yazın), **Başlat**.
3. Bağlantıyı doğrulamak için önce **🧪 Test tonu** kaynağını kullanabilirsiniz.

Alıcı tarafında ses seviyesi, sessize alma ve jitter buffer **aktarım sırasında** değiştirilebilir.
Pencere kapatıldığında uygulama sistem tepsisinde çalışmaya devam eder (tepsi menüsünden Başlat/Durdur/Çıkış).

### Önerilen ayarlar

| Ağ | Jitter Buffer | FEC | Beklenen uçtan uca gecikme |
|---|---|---|---|
| Kablolu Ethernet | 10–20 ms | kapalı | ~25–45 ms |
| İyi 5 GHz Wi-Fi | 30–40 ms | açık | ~45–70 ms |
| Kalabalık / 2.4 GHz Wi-Fi | 60–100 ms + Uyarlamalı | açık | ~80–140 ms |

Kalite profilleri: **48 kHz/16-bit** (varsayılan, kayıpsız CD üstü kalite, ~1.6 Mbps),
**48 kHz/32-bit float** (sistem karıştırıcısının ürettiği verinin birebir kopyası, ~3.2 Mbps), 44.1 kHz seçenekleri.

### Komut satırı

```bash
python main.py --mode receiver --autostart --minimized   # açılışta tepsiden alıcı olarak dinle
python main.py --debug                                   # ayrıntılı günlük
```

### Arayüzsüz (headless) mod — test ve otomasyon için

Telemetri her saniye tek satır olarak terminale yazılır.

```bash
python main.py --list-devices                                        # aygıt anahtarlarını göster
python main.py --headless receiver --output default --jitter 30      # alıcı
python main.py --headless sender --host 192.168.1.222 --source tone --fec            # test tonu gönder
python main.py --headless sender --host 192.168.1.222 --source loopback --duration 60 # sistem sesi, 60 sn
```

`--source` ve `--output` için `loopback`/`default`, `tone`, `--list-devices` çıktısındaki anahtar
veya aygıt adının bir parçası (ör. `--source DDJ`) kullanılabilir. Alıcıda `--volume 0` sessiz dinler.

## Sorun Giderme

| Belirti | Çözüm |
|---|---|
| Alıcı listede görünmüyor | Güvenlik duvarı (UDP 50555), Windows ağ profili *Özel* olmalı, AP'de "istemci yalıtımı" kapalı olmalı. IP'yi elle girmek her zaman çalışır. |
| "Gönderiliyor — alıcıdan yanıt yok" | Alıcı çalışıyor mu, port aynı mı, alıcıda UDP 50500 açık mı? |
| Ara ara kesilme | Jitter Buffer'ı artırın, *Uyarlamalı* ve *FEC*'i açın; mümkünse 5 GHz Wi-Fi/kablo kullanın. |
| Windows'ta "Bağlı — kaynakta ses yok" | WASAPI loopback yalnızca ses çalarken veri üretir; bir şey oynatın. |
| Linux'ta kaynak listesi boş | `pipewire-pulse`/`libpulse` kurulu mu? `pactl list short sources` çıktı veriyor mu? |
| Yankı / geri besleme | Aynı bilgisayarda hem gönderici hem alıcı çalıştırıp monitörü dinlemeyin. |

## Protokol (özet)

| Tür | İçerik |
|---|---|
| `AUDIO` | `"DRL1"`, tür, format (s16/f32), kanal, blok sayısı, akış kimliği, örnekleme hızı, sıra no., kare sayısı + PCM blokları (blok 1 = FEC yedeği) |
| `PING`/`PONG` | Alıcının `perf_counter` zaman damgası → RTT |
| `REPORT` | Alıcı → gönderici JSON telemetri |
| `HELLO`/`BYE` | Gönderici kalp atışı / akış sonu |
| Keşif beacon'ı | UDP 50555'e JSON: `{app, id, name, port, state, os}` |

## Paketleme: Windows kurulum dosyası

`packaging\build.ps1`, uygulamayı PyInstaller ile paketler ve Inno Setup ile tek bir
kurulum dosyası (`dist\installer\DropLink-Setup-<sürüm>.exe`) üretir.

Gerekenler: proje kökünde `.venv` (yukarıdaki Windows kurulumu) ve
[Inno Setup 6 veya 7](https://jrsoftware.org/isdl.php).

```powershell
.\packaging\build.ps1 -Version 1.0.0
```

Kurulum dosyası:

- uygulamayı `Program Files\DropLink` altına kurar, Başlat menüsü ve (isteğe bağlı) masaüstü kısayolu ekler,
- isteğe bağlı olarak Windows açılışında sistem tepsisinde başlatır (`--minimized`),
- alıcı modu ve otomatik keşif için Windows Güvenlik Duvarı'nda UDP 50500 ve 50555'e
  (özel ve etki alanı ağlarında) izin verir; kaldırılınca bu kuralı siler,
- kurulum bitince uygulamayı açar.

Paketlenmiş `DropLink.exe` pencereli bir uygulamadır; headless mod çıktısını görmek için
çıktıyı yönlendirin: `DropLink.exe --list-devices > aygitlar.txt`.
