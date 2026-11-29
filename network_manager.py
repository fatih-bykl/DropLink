"""
network_manager.py — UDP ses protokolü, jitter buffer ve gönderici/alıcı iş parçacıkları.

Protokol (tüm başlıklar network byte order / big-endian; PCM örnekleri little-endian)
------------------------------------------------------------------------------------
Ortak başlık : MAGIC(4s="DRL1") TYPE(B)
AUDIO (1)    : MAGIC TYPE FMT(B) CH(B) NBLOCKS(B) STREAM_ID(I) RATE(I) SEQ(I) FRAMES(H)
               + NBLOCKS adet PCM bloğu. Blok 0 = SEQ, blok 1 = SEQ-1 (FEC yedeği) ...
PING  (2)    : MAGIC TYPE T(d)      — alıcı → gönderici (RTT ölçümü)
PONG  (3)    : MAGIC TYPE T(d)      — gönderici → alıcı (T aynen geri döner)
REPORT(4)    : MAGIC TYPE + JSON    — alıcı → gönderici (telemetri: gecikme, kayıp, tampon)
HELLO (5)    : MAGIC TYPE + JSON    — gönderici → alıcı (kalp atışı, ses olmasa da)
BYE   (6)    : MAGIC TYPE           — akış sonlandı

Paketler IP parçalanmasını (fragmentation) önlemek için ≤1400 bayt tutulur;
48 kHz/16-bit stereo'da paket başına 240 kare (5 ms) gönderilir.
"""
from __future__ import annotations

import json
import logging
import random
import socket
import struct
import sys
import threading
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

import audio_engine as ae
import discovery

log = logging.getLogger("droplink.net")

IS_WINDOWS = sys.platform.startswith("win")

DEFAULT_AUDIO_PORT = 50500
MAGIC = b"DRL1"
T_AUDIO, T_PING, T_PONG, T_REPORT, T_HELLO, T_BYE = 1, 2, 3, 4, 5, 6
FMT_S16, FMT_F32 = 0, 1
FMT_NAMES = {FMT_S16: "16-bit PCM", FMT_F32: "32-bit Float"}

AUDIO_HDR = struct.Struct("!4sBBBBIIIH")
BASIC_HDR = struct.Struct("!4sB")
PING_PKT = struct.Struct("!4sBd")
MAX_UDP_PAYLOAD = 1400
SOURCE_TIMEOUT = 3.0

JITTER_MIN_MS = 10
JITTER_MAX_MS = 100


# --------------------------------------------------------------------------- #
# Kodlama yardımcıları
# --------------------------------------------------------------------------- #
def bytes_per_sample(fmt: int) -> int:
    return 2 if fmt == FMT_S16 else 4


def encode_block(x: np.ndarray, fmt: int) -> bytes:
    if fmt == FMT_S16:
        return np.rint(np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
    return np.ascontiguousarray(x, dtype="<f4").tobytes()


def decode_block(buf, fmt: int, channels: int) -> np.ndarray:
    if fmt == FMT_S16:
        return np.frombuffer(buf, dtype="<i2").astype(np.float32).reshape(-1, channels) * np.float32(1.0 / 32768.0)
    return np.frombuffer(buf, dtype="<f4").astype(np.float32).reshape(-1, channels)


def frames_per_packet(rate: int, fmt: int, channels: int, nblocks: int) -> int:
    by_time = max(32, int(rate * 0.005))
    by_size = (MAX_UDP_PAYLOAD - AUDIO_HDR.size) // (nblocks * channels * bytes_per_sample(fmt))
    return max(16, min(by_time, by_size))


def _tune_socket(sock: socket.socket, rcvbuf: int = 0, sndbuf: int = 0) -> None:
    if rcvbuf:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
        except OSError:
            pass
    if sndbuf:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, sndbuf)
        except OSError:
            pass
    try:  # DSCP EF (46): Wi-Fi WMM'de "ses" kuyruğuna alınması için
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0xB8)
    except (OSError, AttributeError):
        pass
    if IS_WINDOWS and hasattr(socket, "SIO_UDP_CONNRESET"):
        try:  # Windows'ta ICMP 'port unreachable' sonrası recvfrom hatasını kapat
            sock.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (OSError, ValueError):
            pass


def _json_packet(ptype: int, obj: dict) -> bytes:
    return BASIC_HDR.pack(MAGIC, ptype) + json.dumps(obj, ensure_ascii=False).encode("utf-8")


# --------------------------------------------------------------------------- #
# Jitter Buffer
# --------------------------------------------------------------------------- #
class JitterBuffer:
    """
    Sıra numarasına göre paketleri sıralayan, kaybı gizleyen (PLC) uyarlamalı tampon.

    * Hedef doluluk (target) kadar veri birikmeden çalmaya başlamaz.
    * Boşalırsa (underrun) kısa bir fade-out ile susar, hedef kadar dolunca fade-in ile döner.
    * Eksik paket: sonraki paketler gelmişse "kayıp" sayılır; son blok sönümlenerek tekrarlanır.
    * Uyarlamalı modda hedef, ölçülen jitter ve yaşanan underrun'lara göre otomatik büyür
      ve zamanla tekrar kullanıcı değerine iner.
    * Ani patlamalarda (Wi-Fi takılması sonrası) tampon hedef değere kırpılır; gecikme birikmez.
    """

    FADE = 64

    def __init__(self, channels: int, rate: int, frames_per_packet: int, target_ms: float, adaptive: bool):
        self.lock = threading.Lock()
        self.channels = channels
        self.rate = rate
        self.fpp = frames_per_packet
        self.packet_ms = 1000.0 * frames_per_packet / rate
        self.base_target_ms = float(target_ms)
        self.adaptive = adaptive
        self.boost_ms = 0.0
        self.jitter_ms = 0.0
        self.packets: dict[int, np.ndarray] = {}
        self.dict_frames = 0
        self.next_seq: Optional[int] = None
        self.cur: Optional[np.ndarray] = None
        self.cur_pos = 0
        self.cur_real = False
        self.last_block: Optional[np.ndarray] = None
        self.conceal_run = 0
        self.playing = False
        self.fade_in = False
        self.last_underrun = 0.0
        # istatistikler
        self.received = 0
        self.fec_recovered = 0
        self.lost = 0
        self.late = 0
        self.dup = 0
        self.underruns = 0
        self.trimmed = 0

    # ---- yardımcılar -----------------------------------------------------
    def target_ms(self) -> float:
        t = self.base_target_ms
        if self.adaptive:
            t = max(t + self.boost_ms, min(150.0, self.jitter_ms * 3.0 + self.packet_ms))
        return max(5.0, min(200.0, t))

    def _level_frames(self) -> int:
        lvl = self.dict_frames
        if self.cur is not None and self.cur_real:
            lvl += len(self.cur) - self.cur_pos
        return lvl

    def level_ms(self) -> float:
        return 1000.0 * self._level_frames() / self.rate

    def tick(self, now: float) -> None:
        """Periyodik çağrılır: uyarlamalı artışı zamanla geri al."""
        if self.boost_ms > 0 and now - self.last_underrun > 8.0:
            self.boost_ms = max(0.0, self.boost_ms - 2.0)
            self.last_underrun = now - 6.0

    # ---- yazma (ağ iş parçacığı) ------------------------------------------
    def push(self, seq: int, block: np.ndarray, fec: bool = False) -> bool:
        with self.lock:
            if self.next_seq is None:
                self.next_seq = seq
            if seq < self.next_seq:
                if not fec:
                    self.late += 1
                return False
            if seq in self.packets:
                if not fec:
                    self.dup += 1
                return False
            max_ahead = int(2.0 * self.rate / self.fpp)  # 2 sn ileri sıçrama → akış yeniden başladı
            if seq - self.next_seq > max_ahead:
                self._reset_locked(seq)
            self.packets[seq] = block
            self.dict_frames += len(block)
            if fec:
                self.fec_recovered += 1
            else:
                self.received += 1
            limit_ms = self.target_ms() + max(60.0, self.target_ms())
            if self.level_ms() > limit_ms:
                self._trim_locked()
            return True

    def _reset_locked(self, seq: int) -> None:
        self.packets.clear()
        self.dict_frames = 0
        self.next_seq = seq
        self.cur = None
        self.cur_real = False
        self.playing = False

    def _trim_locked(self) -> None:
        target_frames = int(self.target_ms() * self.rate / 1000.0)
        if self.cur is not None and self.cur_real:
            self.cur = None
            self.cur_real = False
        while self.packets and self.dict_frames > target_frames:
            oldest = min(self.packets)
            blk = self.packets.pop(oldest)
            self.dict_frames -= len(blk)
            self.next_seq = oldest + 1
            self.trimmed += 1
        if self.packets:
            self.next_seq = min(self.packets)

    # ---- okuma (ses iş parçacığı) -----------------------------------------
    def pull(self, n: int) -> np.ndarray:
        out = np.zeros((n, self.channels), dtype=np.float32)
        with self.lock:
            if not self.playing:
                target_frames = self.target_ms() * self.rate / 1000.0
                if self.next_seq is not None and self.dict_frames >= target_frames:
                    self.playing = True
                    self.fade_in = True
                else:
                    return out
            filled = 0
            while filled < n:
                if self.cur is not None and self.cur_pos < len(self.cur):
                    k = min(n - filled, len(self.cur) - self.cur_pos)
                    out[filled:filled + k] = self.cur[self.cur_pos:self.cur_pos + k]
                    self.cur_pos += k
                    filled += k
                    continue
                blk = self.packets.pop(self.next_seq, None)
                if blk is not None:
                    self.dict_frames -= len(blk)
                    self.cur, self.cur_pos, self.cur_real = blk, 0, True
                    self.next_seq += 1
                    self.last_block = blk
                    self.conceal_run = 0
                    continue
                if self.packets:
                    # Delik: paket kayboldu. Kaybı gizle (sönümlenen tekrar) ve atla.
                    self.lost += 1
                    self.next_seq += 1
                    self.conceal_run += 1
                    if self.last_block is not None and self.conceal_run <= 3:
                        gain = np.float32(0.6 ** self.conceal_run)
                        self.cur = self.last_block * gain
                    else:
                        self.cur = np.zeros((self.fpp, self.channels), dtype=np.float32)
                    self.cur_pos, self.cur_real = 0, False
                    continue
                # Tampon boşaldı (underrun)
                self.underruns += 1
                self.playing = False
                self.cur = None
                self.cur_real = False
                self.last_underrun = time.monotonic()
                if self.adaptive:
                    self.boost_ms = min(60.0, self.boost_ms + 5.0)
                if filled > 0:
                    f = min(self.FADE, filled)
                    out[filled - f:filled] *= np.linspace(1.0, 0.0, f, dtype=np.float32)[:, None]
                break
            if self.fade_in:
                f = min(self.FADE, n)
                out[:f] *= np.linspace(0.0, 1.0, f, dtype=np.float32)[:, None]
                self.fade_in = False
        return out


# --------------------------------------------------------------------------- #
# Gönderici
# --------------------------------------------------------------------------- #
class SenderWorker(QThread):
    """Ses yakalar, paketler ve UDP ile alıcıya gönderir. UI'yı asla bloklamaz."""

    telemetry = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, device: ae.AudioDevice, profile: ae.QualityProfile, host: str, port: int,
                 fec: bool, name: str, parent=None):
        super().__init__(parent)
        self.device = device
        self.profile = profile
        self.host = host.strip()
        self.port = int(port)
        self.fec = bool(fec)
        self.device_name = name
        self._stop_evt = threading.Event()

    def stop(self) -> None:
        self._stop_evt.set()

    def run(self) -> None:
        sock = None
        cap = None
        addr = None
        try:
            try:
                infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_DGRAM)
                addr = infos[0][4]
            except socket.gaierror as exc:
                raise RuntimeError(f"Adres çözümlenemedi: {self.host} ({exc})")
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            _tune_socket(sock, rcvbuf=1 << 18, sndbuf=1 << 20)
            sock.setblocking(False)

            fmt = FMT_F32 if self.profile.sample_format == "f32" else FMT_S16
            out_rate = self.profile.sample_rate
            nblocks = 2 if self.fec else 1
            fpp = frames_per_packet(out_rate, fmt, 2, nblocks)

            cap = ae.create_capture(self.device, out_rate, block_frames=max(64, out_rate // 200))
            cap.start()
            rs = None
            if cap.rate != out_rate:
                rs = ae.make_push_resampler(cap.rate, out_rate, 2)
                log.info("Örnekleme hızı dönüştürme: %d → %d Hz (%s)", cap.rate, out_rate, type(rs).__name__)
            stream_id = random.getrandbits(32)
            log.info("Gönderim başladı → %s:%d | %d Hz · %s · stereo · %d kare/paket%s",
                     addr[0], addr[1], out_rate, FMT_NAMES[fmt], fpp, " · FEC" if self.fec else "")

            self._loop(sock, addr, cap, rs, fmt, out_rate, nblocks, fpp, stream_id)
        except Exception as exc:
            log.error("Gönderici hatası: %s", exc)
            self.failed.emit(str(exc))
        finally:
            self._stop_evt.set()  # kontrol iş parçacığını da durdur
            if sock is not None:
                if addr is not None:
                    try:
                        sock.sendto(BASIC_HDR.pack(MAGIC, T_BYE), addr)
                    except OSError:
                        pass
                sock.close()
            if cap is not None:
                cap.stop()
            log.info("Gönderim durdu.")

    def _control_loop(self, sock: socket.socket, addr) -> None:
        """PING'lere anında PONG döner (doğru RTT için) ve alıcı raporlarını toplar."""
        import select

        target_ip = addr[0]
        while not self._stop_evt.is_set():
            try:
                readable, _, _ = select.select([sock], [], [], 0.2)
            except (OSError, ValueError):
                return  # soket kapandı
            if not readable:
                continue
            while True:
                try:
                    data, src = sock.recvfrom(65535)
                except (BlockingIOError, InterruptedError):
                    break
                except OSError:
                    break
                if len(data) < BASIC_HDR.size or data[:4] != MAGIC:
                    continue
                if src[0] != target_ip and src[1] != addr[1]:
                    continue
                ptype = data[4]
                if ptype == T_PING and len(data) >= PING_PKT.size:
                    try:
                        sock.sendto(BASIC_HDR.pack(MAGIC, T_PONG) + data[5:PING_PKT.size], src)
                    except OSError:
                        pass
                elif ptype == T_REPORT:
                    try:
                        self._report = json.loads(data[5:].decode("utf-8"))
                        self._report_time = time.monotonic()
                    except Exception:
                        pass

    def _loop(self, sock, addr, cap, rs, fmt, out_rate, nblocks, fpp, stream_id) -> None:
        fifo = np.zeros((0, 2), dtype=np.float32)
        prev_enc: Optional[bytes] = None
        seq = 0
        peaks = np.zeros(2, dtype=np.float32)
        bytes_win = 0
        pkts_win = 0
        drops = 0
        win_start = time.monotonic()
        kbps = 0.0
        pps = 0.0
        last_tel = 0.0
        last_hello = 0.0
        last_audio = 0.0
        last_err_log = 0.0
        packet_ms = 1000.0 * fpp / out_rate
        self._report: dict = {}
        self._report_time = 0.0
        ctl = threading.Thread(target=self._control_loop, args=(sock, addr), name="sender-control", daemon=True)
        ctl.start()

        while not self._stop_evt.is_set():
            chunk = cap.read(timeout=0.01)
            if cap.error:
                raise RuntimeError(cap.error)
            now = time.monotonic()
            if chunk is not None and len(chunk):
                st = ae.to_stereo(chunk).astype(np.float32, copy=False)
                peaks = np.maximum(peaks, ae.peak_levels(st))
                if rs is not None:
                    st = rs.process(st)
                fifo = st if fifo.size == 0 else np.concatenate((fifo, st))
                pos = 0
                while len(fifo) - pos >= fpp:
                    enc = encode_block(fifo[pos:pos + fpp], fmt)
                    pos += fpp
                    nb = 2 if (nblocks == 2 and prev_enc is not None) else 1
                    pkt = AUDIO_HDR.pack(MAGIC, T_AUDIO, fmt, 2, nb, stream_id, out_rate, seq, fpp) + enc
                    if nb == 2:
                        pkt += prev_enc
                    try:
                        sock.sendto(pkt, addr)
                        bytes_win += len(pkt) + 28  # + IP/UDP başlıkları
                        pkts_win += 1
                    except BlockingIOError:
                        drops += 1
                    except OSError as exc:
                        drops += 1
                        if now - last_err_log > 2.0:
                            log.warning("Gönderim hatası: %s", exc)
                            last_err_log = now
                    prev_enc = enc
                    seq += 1
                    last_audio = now
                fifo = fifo[pos:]

            report, report_time = self._report, self._report_time

            if now - last_hello >= 1.0:
                try:
                    sock.sendto(_json_packet(T_HELLO, {"name": self.device_name, "stream_id": stream_id}), addr)
                except OSError:
                    pass
                last_hello = now

            if now - win_start >= 1.0:
                dt = now - win_start
                kbps = bytes_win * 8 / 1000.0 / dt
                pps = pkts_win / dt
                bytes_win = pkts_win = 0
                win_start = now

            if now - last_tel >= 0.1:
                connected = (now - report_time) < 2.0
                streaming = (now - last_audio) < 0.5
                if connected and streaming:
                    state, text = "streaming", "Aktarılıyor"
                elif connected:
                    state, text = "idle_audio", "Bağlı — kaynakta ses yok"
                elif streaming:
                    state, text = "no_receiver", "Gönderiliyor — alıcıdan yanıt yok"
                else:
                    state, text = "waiting", "Ses bekleniyor"
                self.telemetry.emit({
                    "role": "sender", "state": state, "status_text": text,
                    "target": f"{addr[0]}:{addr[1]}", "receiver_name": report.get("name", "") if connected else "",
                    "format": f"{out_rate} Hz · {FMT_NAMES[fmt]} · stereo · {packet_ms:.1f} ms/paket"
                              + (" · FEC" if nblocks == 2 else ""),
                    "capture": cap.describe(),
                    "kbps": kbps, "pps": pps, "drops": drops,
                    "latency_ms": report.get("latency_ms") if connected else None,
                    "rtt_ms": report.get("rtt_ms") if connected else None,
                    "loss_pct": report.get("loss_pct") if connected else None,
                    "buffer_ms": report.get("buffer_ms") if connected else None,
                    "target_ms": report.get("target_ms") if connected else None,
                    "jitter_ms": report.get("jitter_ms") if connected else None,
                    "underruns": report.get("underruns", 0) if connected else 0,
                    "fec_recovered": report.get("fec_recovered", 0) if connected else 0,
                    "peaks": (float(peaks[0]), float(peaks[1])),
                })
                peaks = np.zeros(2, dtype=np.float32)
                last_tel = now


# --------------------------------------------------------------------------- #
# Alıcı
# --------------------------------------------------------------------------- #
class ReceiverWorker(QThread):
    """UDP paketlerini alır, jitter buffer'a koyar ve seçilen çıkıştan çalar."""

    telemetry = pyqtSignal(dict)
    failed = pyqtSignal(str)

    def __init__(self, device: ae.AudioDevice, port: int, jitter_ms: int, adaptive: bool,
                 volume: float, muted: bool, name: str, parent=None):
        super().__init__(parent)
        self.device = device
        self.port = int(port)
        self.device_name = name
        self._jitter_ms = float(jitter_ms)
        self._adaptive = bool(adaptive)
        self._volume = float(volume)
        self._muted = bool(muted)
        self._stop_evt = threading.Event()
        # akış durumu
        self._source = None
        self._sender_name = ""
        self._last_seen = 0.0
        self._cfg = None
        self._jb: Optional[JitterBuffer] = None
        self._resampler: Optional[ae.PullResampler] = None
        self._playback: Optional[ae.PlaybackBase] = None
        self._in_rate = 48000
        self._out_rate = 48000
        self._gain = 0.0
        self._lvl_ema = 0.0
        self._drift_on = False
        self._drift = 1.0
        self._peaks = np.zeros(2, dtype=np.float32)
        self._jitter_s = 0.0
        self._prev_transit: Optional[float] = None
        self._rtt_ms: Optional[float] = None
        self._ignored = 0

    # ---- canlı ayarlar (UI iş parçacığından çağrılır) ---------------------
    def stop(self) -> None:
        self._stop_evt.set()

    def set_volume(self, v: float) -> None:
        self._volume = max(0.0, min(1.0, float(v)))

    def set_muted(self, m: bool) -> None:
        self._muted = bool(m)

    def set_jitter_ms(self, ms: int) -> None:
        self._jitter_ms = float(ms)
        jb = self._jb
        if jb is not None:
            jb.base_target_ms = self._jitter_ms

    def set_adaptive(self, a: bool) -> None:
        self._adaptive = bool(a)
        jb = self._jb
        if jb is not None:
            jb.adaptive = self._adaptive
            if not a:
                jb.boost_ms = 0.0

    # ---- ana döngü --------------------------------------------------------
    def run(self) -> None:
        sock = None
        announcer = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            # Ses portu tek bir alıcıya ait olmalı: SO_REUSEADDR kullanılmaz (Linux'ta iki alıcının
            # aynı portu sessizce paylaşmasına yol açar). Windows'ta başka bir uygulamanın portu
            # SO_REUSEADDR ile ele geçirmesini de engelle.
            if IS_WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            _tune_socket(sock, rcvbuf=1 << 20, sndbuf=1 << 18)
            try:
                sock.bind(("0.0.0.0", self.port))
            except OSError as exc:
                raise RuntimeError(f"UDP {self.port} portu açılamadı (başka bir uygulama kullanıyor olabilir): {exc}")
            sock.settimeout(0.02)
            announcer = discovery.Announcer(self.device_name, self.port,
                                            state_fn=lambda: "busy" if self._source else "idle")
            announcer.start()
            log.info("Alıcı dinlemede: UDP %d (%s)", self.port, ", ".join(discovery.local_ipv4_addresses()) or "?")
            self._loop(sock)
        except Exception as exc:
            log.error("Alıcı hatası: %s", exc)
            self.failed.emit(str(exc))
        finally:
            self._close_playback()
            if announcer is not None:
                announcer.stop()
            if sock is not None:
                sock.close()
            log.info("Alıcı durdu.")

    def _loop(self, sock: socket.socket) -> None:
        last_ping = last_report = last_tel = 0.0
        win_start = time.monotonic()
        win_base = (0, 0, 0, 0)  # received, fec, lost, late
        kbps = 0.0
        loss_pct = 0.0
        last_tick = 0.0
        self._win_bytes = 0

        while not self._stop_evt.is_set():
            try:
                data, addr = sock.recvfrom(65535)
            except socket.timeout:
                data = None
            except ConnectionResetError:
                data = None
            except OSError:
                if self._stop_evt.is_set():
                    break
                time.sleep(0.01)
                data = None
            now = time.monotonic()
            if data:
                self._handle(sock, data, addr, now)

            if self._playback is not None and self._playback.error:
                raise RuntimeError(self._playback.error)

            if self._source is not None and now - self._last_seen > SOURCE_TIMEOUT:
                log.info("Gönderici zaman aşımına uğradı: %s", self._fmt_addr(self._source))
                self._drop_source()

            jb = self._jb
            if now - win_start >= 1.0:
                dt = now - win_start
                kbps = self._win_bytes * 8 / 1000.0 / dt
                self._win_bytes = 0
                if jb is not None:
                    cur = (jb.received, jb.fec_recovered, jb.lost, jb.late)
                    d_recv, d_fec, d_lost, d_late = (c - b for c, b in zip(cur, win_base))
                    total = d_recv + d_fec + d_lost
                    loss_pct = 100.0 * (d_lost + d_late) / total if total > 0 else 0.0
                    win_base = cur
                else:
                    loss_pct = 0.0
                    win_base = (0, 0, 0, 0)
                win_start = now

            if jb is not None and now - last_tick >= 1.0:
                jb.tick(now)
                last_tick = now

            if self._source is not None and now - last_ping >= 0.5:
                try:
                    sock.sendto(PING_PKT.pack(MAGIC, T_PING, time.perf_counter()), self._source)
                except OSError:
                    pass
                last_ping = now

            need_report = self._source is not None and now - last_report >= 0.5
            if not (need_report or now - last_tel >= 0.1):
                continue
            stats = self._stats(kbps, loss_pct)
            if need_report:
                rep = {k: stats[k] for k in ("latency_ms", "rtt_ms", "buffer_ms", "target_ms", "jitter_ms",
                                             "loss_pct", "underruns", "fec_recovered", "state")}
                rep["name"] = self.device_name
                try:
                    sock.sendto(_json_packet(T_REPORT, rep), self._source)
                except OSError:
                    pass
                last_report = now

            if now - last_tel >= 0.1:
                self.telemetry.emit(stats)
                self._peaks = np.zeros(2, dtype=np.float32)
                last_tel = now

        self.telemetry.emit({"role": "receiver", "state": "stopped", "status_text": "Durduruldu"})

    # ---- paket işleme -----------------------------------------------------
    @staticmethod
    def _fmt_addr(a) -> str:
        return f"{a[0]}:{a[1]}" if a else "—"

    def _handle(self, sock, data: bytes, addr, now: float) -> None:
        if len(data) < BASIC_HDR.size or data[:4] != MAGIC:
            return
        ptype = data[4]
        if ptype == T_AUDIO:
            self._on_audio(data, addr, now)
        elif ptype == T_PONG and addr == self._source and len(data) >= PING_PKT.size:
            t0 = PING_PKT.unpack_from(data)[2]
            rtt = (time.perf_counter() - t0) * 1000.0
            if 0.0 <= rtt < 5000.0:
                self._rtt_ms = rtt if self._rtt_ms is None else self._rtt_ms * 0.8 + rtt * 0.2
        elif ptype == T_HELLO:
            if self._accept_source(addr, now):
                try:
                    self._sender_name = str(json.loads(data[5:].decode("utf-8")).get("name", ""))[:64]
                except Exception:
                    pass
        elif ptype == T_BYE and addr == self._source:
            log.info("Gönderici akışı sonlandırdı: %s", self._fmt_addr(addr))
            self._drop_source()
        elif ptype == T_PING and len(data) >= PING_PKT.size:
            try:
                sock.sendto(BASIC_HDR.pack(MAGIC, T_PONG) + data[5:PING_PKT.size], addr)
            except OSError:
                pass

    def _accept_source(self, addr, now: float) -> bool:
        if self._source is None:
            self._source = addr
            self._last_seen = now
            self._rtt_ms = None
            log.info("Gönderici bağlandı: %s", self._fmt_addr(addr))
            return True
        if addr == self._source:
            self._last_seen = now
            return True
        self._ignored += 1
        if self._ignored % 500 == 1:
            log.warning("Başka bir gönderici yok sayıldı (%s); şu an %s dinleniyor.",
                        self._fmt_addr(addr), self._fmt_addr(self._source))
        return False

    def _on_audio(self, data: bytes, addr, now: float) -> None:
        if len(data) < AUDIO_HDR.size:
            return
        _, _, fmt, ch, nblocks, stream_id, rate, seq, frames = AUDIO_HDR.unpack_from(data)
        if fmt not in (FMT_S16, FMT_F32) or not (1 <= ch <= 8) or not (1 <= nblocks <= 4) \
                or not (8000 <= rate <= 192000) or frames == 0:
            return
        bsize = frames * ch * bytes_per_sample(fmt)
        if len(data) < AUDIO_HDR.size + nblocks * bsize:
            return
        if not self._accept_source(addr, now):
            return
        cfg = (stream_id, fmt, ch, rate, frames)
        if cfg != self._cfg:
            self._configure(cfg)
        jb = self._jb
        if jb is None:
            return
        self._win_bytes += len(data) + 28
        for i in range(nblocks):
            s = seq - i
            if s < 0:
                break
            off = AUDIO_HDR.size + i * bsize
            blk = decode_block(data[off:off + bsize], fmt, ch)
            if ch != 2:
                blk = ae.to_stereo(blk)
            jb.push(s, blk, fec=(i > 0))
        # RFC 3550 tarzı varış jitter'ı
        transit = now - seq * frames / rate
        if self._prev_transit is not None:
            d = abs(transit - self._prev_transit)
            if d < 1.0:
                self._jitter_s += (d - self._jitter_s) / 16.0
        self._prev_transit = transit
        jb.jitter_ms = self._jitter_s * 1000.0

    def _configure(self, cfg) -> None:
        stream_id, fmt, ch, rate, frames = cfg
        self._close_playback()
        self._cfg = cfg
        self._in_rate = rate
        self._jitter_s = 0.0
        self._prev_transit = None
        jb = JitterBuffer(2, rate, frames, self._jitter_ms, self._adaptive)
        self._resampler = ae.PullResampler(jb.pull, 2)
        self._lvl_ema = 0.0
        self._drift_on = False
        self._drift = 1.0
        self._gain = 0.0
        self._jb = jb
        pb = ae.create_playback(self.device, rate, self._pull)
        pb.open()
        self._out_rate = pb.rate
        if pb.rate != rate:
            log.info("Çıkış aygıtı %d Hz çalışıyor; %d Hz akış dönüştürülecek.", pb.rate, rate)
        pb.start()
        self._playback = pb
        log.info("Akış: %d Hz · %s · %d kanal · %.1f ms/paket", rate, FMT_NAMES[fmt], ch, 1000.0 * frames / rate)

    def _close_playback(self) -> None:
        pb = self._playback
        self._playback = None
        if pb is not None:
            pb.stop()
        self._jb = None
        self._resampler = None
        self._cfg = None

    def _drop_source(self) -> None:
        self._close_playback()
        self._source = None
        self._sender_name = ""
        self._rtt_ms = None

    # ---- ses iş parçacığı: çıkış aygıtı buradan veri çeker --------------
    def _pull(self, n: int) -> np.ndarray:
        jb = self._jb
        rs = self._resampler
        if jb is None or rs is None:
            return np.zeros((n, 2), dtype=np.float32)
        target = jb.target_ms()
        level = jb.level_ms()
        self._lvl_ema += (level - self._lvl_ema) * 0.05
        drift = 1.0
        if jb.playing:
            err = self._lvl_ema - target
            band = max(4.0, target * 0.3)
            if abs(err) > band:
                self._drift_on = True
            elif abs(err) < 1.0:
                self._drift_on = False
            if self._drift_on:
                drift = 1.0 + max(-0.005, min(0.005, err * 0.00015))
        else:
            self._drift_on = False
            self._lvl_ema = level
        self._drift = drift
        ratio = (self._in_rate / self._out_rate) * drift
        out = rs.read(n, ratio)
        self._peaks = np.maximum(self._peaks, ae.peak_levels(out))
        target_gain = 0.0 if self._muted else self._volume ** 2  # algısal (yaklaşık logaritmik) eğri
        if target_gain != 1.0 or self._gain != 1.0:
            g = np.linspace(self._gain, target_gain, n, dtype=np.float32)[:, None]
            out = out * g
            self._gain = target_gain
        np.clip(out, -1.0, 1.0, out=out)
        return out

    # ---- telemetri --------------------------------------------------------
    def _stats(self, kbps: float, loss_pct: float) -> dict:
        jb = self._jb
        pb = self._playback
        base = {"role": "receiver", "source": self._fmt_addr(self._source), "sender_name": self._sender_name,
                "kbps": kbps, "loss_pct": loss_pct if self._source else None,
                "rtt_ms": self._rtt_ms, "peaks": (float(self._peaks[0]), float(self._peaks[1]))}
        if self._source is None:
            base.update(state="listening", status_text=f"Dinleniyor (UDP {self.port})", latency_ms=None,
                        buffer_ms=None, target_ms=None, jitter_ms=None, underruns=0, fec_recovered=0,
                        format="", drift_ppm=0)
            return base
        if jb is None:
            base.update(state="connected", status_text="Bağlandı — ses bekleniyor", latency_ms=None,
                        buffer_ms=None, target_ms=None, jitter_ms=None, underruns=0, fec_recovered=0,
                        format="", drift_ppm=0)
            return base
        level = jb.level_ms()
        out_lat = pb.latency * 1000.0 if pb is not None else 0.0
        net_ms = (self._rtt_ms or 0.0) / 2.0
        latency = net_ms + level + out_lat + jb.packet_ms
        _, fmt, ch, rate, frames = self._cfg if self._cfg else (0, FMT_S16, 2, jb.rate, jb.fpp)
        state, text = ("playing", "Çalıyor") if jb.playing else ("buffering", "Tamponlanıyor…")
        conv = f" → {self._out_rate} Hz" if self._out_rate != rate else ""
        base.update(state=state, status_text=text, latency_ms=latency, buffer_ms=level,
                    target_ms=jb.target_ms(), jitter_ms=jb.jitter_ms, underruns=jb.underruns,
                    fec_recovered=jb.fec_recovered, out_latency_ms=out_lat,
                    drift_ppm=(self._drift - 1.0) * 1e6,
                    format=f"{rate} Hz{conv} · {FMT_NAMES.get(fmt, '?')} · stereo · {jb.packet_ms:.1f} ms/paket")
        return base
