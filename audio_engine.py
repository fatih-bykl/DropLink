"""
audio_engine.py — Ses yakalama (capture) ve çalma (playback) katmanı.

Platform stratejisi
-------------------
Windows
  * Sistem sesi  : PyAudioWPatch ile WASAPI Loopback (ek sürücü gerekmez).
                   PyAudioWPatch yoksa `soundcard` kütüphanesinin loopback desteği.
  * Mikrofon/VB-Cable vb. : sounddevice (WASAPI host API).
  * Çalma        : sounddevice (WASAPI, düşük gecikmeli callback modu).
Linux (PipeWire / PulseAudio)
  * Sistem sesi  : `soundcard` (libpulse) ile çıkış aygıtlarının ".monitor" kaynakları.
                   soundcard yoksa `pactl` ile kaynak listesi + sounddevice "pulse" aygıtı.
  * Çalma        : `soundcard` ile doğrudan PipeWire/Pulse sink'leri;
                   ek olarak sounddevice üzerinden ALSA aygıtları.

Tüm yakalayıcılar float32 (frames x channels) numpy blokları üretir ve
thread-safe bir kuyruğa koyar. Tüm çalıcılar bir `pull(n)` fonksiyonundan
tam olarak n kare veri çeker (jitter buffer bu fonksiyonun arkasındadır).
"""
from __future__ import annotations

import logging
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable, Optional

import numpy as np

IS_WINDOWS = sys.platform.startswith("win")
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"

log = logging.getLogger("droplink.audio")

# --------------------------------------------------------------------------- #
# İsteğe bağlı kütüphaneler
# --------------------------------------------------------------------------- #
try:
    import sounddevice as sd
except Exception as _exc:  # PortAudio kütüphanesi bulunamadıysa
    sd = None
    log.warning("sounddevice yüklenemedi (%s). PortAudio kurulu mu?", _exc)

pawp = None
if IS_WINDOWS:
    try:
        import pyaudiowpatch as pawp  # type: ignore
    except Exception as _exc:
        pawp = None
        log.warning("PyAudioWPatch yüklenemedi (%s); WASAPI loopback için soundcard denenecek.", _exc)

try:
    import soxr  # yüksek kaliteli örnekleme hızı dönüştürücü
except Exception:
    soxr = None

_sc_module = None
_sc_tried = False
_sc_lock = threading.Lock()


def get_soundcard():
    """`soundcard` modülünü tembel (lazy) ve güvenli şekilde yükler."""
    global _sc_module, _sc_tried
    with _sc_lock:
        if _sc_tried:
            return _sc_module
        _sc_tried = True
        if not (IS_LINUX or IS_WINDOWS):
            return None
        # soundcard, PulseAudio istemci adını sys.argv'den türetir ve
        # bazı argv biçimlerinde çöker; içe aktarma sırasında sabit bir ad ver.
        saved_argv = sys.argv
        try:
            sys.argv = ["DropLink"]
            import soundcard  # type: ignore

            _sc_module = soundcard
        except Exception as exc:
            log.warning("soundcard yüklenemedi: %s", exc)
            _sc_module = None
        finally:
            sys.argv = saved_argv
        return _sc_module


# --------------------------------------------------------------------------- #
# Kalite profilleri ve aygıt tanımı
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class QualityProfile:
    key: str
    label: str
    sample_rate: int
    sample_format: str  # "f32" | "s16"


PROFILES: list[QualityProfile] = [
    QualityProfile("48k_f32", "48 kHz · 32-bit Float (en yüksek kalite, ~3.1 Mbps)", 48000, "f32"),
    QualityProfile("48k_s16", "48 kHz · 16-bit PCM (kayıpsız, ~1.5 Mbps)", 48000, "s16"),
    QualityProfile("44k_s16", "44.1 kHz · 16-bit PCM (CD kalitesi, ~1.4 Mbps)", 44100, "s16"),
    QualityProfile("44k_f32", "44.1 kHz · 32-bit Float (~2.8 Mbps)", 44100, "f32"),
]
DEFAULT_PROFILE_KEY = "48k_s16"


def profile_by_key(key: str) -> QualityProfile:
    for p in PROFILES:
        if p.key == key:
            return p
    return next(p for p in PROFILES if p.key == DEFAULT_PROFILE_KEY)


@dataclass
class AudioDevice:
    key: str                      # oturumlar arası kalıcı kimlik (ayarlarda saklanır)
    name: str                     # kullanıcıya gösterilen ad
    backend: str                  # "pawp" | "soundcard" | "sd" | "tone"
    direction: str                # "in" | "out"
    ident: Optional[str] = None   # arka uca özgü kimlik (aygıt adı / pulse id)
    index: Optional[int] = None   # PortAudio indeksi (yeniden taramada değişebilir)
    hostapi: str = ""
    channels: int = 2
    default_rate: int = 48000
    loopback: bool = False
    is_default: bool = False
    env: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Yardımcılar: kanal dönüşümü, seviye ölçümü, örnekleme hızı dönüştürücüleri
# --------------------------------------------------------------------------- #
_INV_SQRT2 = np.float32(0.70710677)


def to_stereo(x: np.ndarray) -> np.ndarray:
    """Herhangi bir kanal sayısındaki float32 bloğu stereo'ya çevirir."""
    if x.ndim == 1:
        x = x[:, None]
    ch = x.shape[1]
    if ch == 2:
        return x
    if ch == 1:
        return np.repeat(x, 2, axis=1)
    left = x[:, 0].astype(np.float32, copy=True)
    right = x[:, 1].astype(np.float32, copy=True)
    if ch == 3:          # FL FR FC
        left += x[:, 2] * _INV_SQRT2
        right += x[:, 2] * _INV_SQRT2
    elif ch == 4:        # FL FR BL BR
        left += x[:, 2] * _INV_SQRT2
        right += x[:, 3] * _INV_SQRT2
    elif ch >= 5:        # FL FR FC LFE BL BR [SL SR] (WASAPI sırası)
        left += x[:, 2] * _INV_SQRT2
        right += x[:, 2] * _INV_SQRT2
        if ch >= 6:
            left += x[:, 4] * _INV_SQRT2
            right += x[:, 5] * _INV_SQRT2
        if ch >= 8:
            left += x[:, 6] * _INV_SQRT2
            right += x[:, 7] * _INV_SQRT2
    out = np.stack((left, right), axis=1) * np.float32(0.6)
    np.clip(out, -1.0, 1.0, out=out)
    return out


def peak_levels(x: np.ndarray) -> np.ndarray:
    if x.size == 0:
        return np.zeros(2, dtype=np.float32)
    p = np.max(np.abs(x), axis=0)
    if p.shape[0] == 1:
        p = np.repeat(p, 2)
    return p[:2].astype(np.float32)


class LinearPushResampler:
    """Akış tabanlı doğrusal (linear) örnekleme hızı dönüştürücü (soxr yoksa yedek)."""

    def __init__(self, in_rate: int, out_rate: int, channels: int):
        self.ratio = float(in_rate) / float(out_rate)
        self.prev = np.zeros((1, channels), dtype=np.float32)
        self.pos = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        if len(x) == 0:
            return x
        buf = np.concatenate((self.prev, x.astype(np.float32, copy=False)))
        m = len(buf) - 1
        if m <= self.pos:
            self.pos -= len(x)
            self.prev = buf[-1:]
            return np.zeros((0, buf.shape[1]), dtype=np.float32)
        n_out = int(np.ceil((m - self.pos) / self.ratio))
        t = self.pos + self.ratio * np.arange(n_out)
        i0 = np.minimum(t.astype(np.int64), m - 1)
        frac = (t - i0)[:, None].astype(np.float32)
        out = buf[i0] * (1.0 - frac) + buf[i0 + 1] * frac
        self.pos = self.pos + n_out * self.ratio - m
        self.prev = buf[-1:]
        return out.astype(np.float32, copy=False)


class SoxrPushResampler:
    def __init__(self, in_rate: int, out_rate: int, channels: int):
        self._rs = soxr.ResampleStream(in_rate, out_rate, channels, dtype="float32", quality="HQ")

    def process(self, x: np.ndarray) -> np.ndarray:
        return self._rs.resample_chunk(np.ascontiguousarray(x, dtype=np.float32))


def make_push_resampler(in_rate: int, out_rate: int, channels: int = 2):
    if soxr is not None:
        try:
            return SoxrPushResampler(in_rate, out_rate, channels)
        except Exception as exc:
            log.warning("soxr başlatılamadı (%s), doğrusal dönüştürücü kullanılacak.", exc)
    return LinearPushResampler(in_rate, out_rate, channels)


class PullResampler:
    """
    Çalma tarafı için 'çekme' (pull) tabanlı dönüştürücü.

    Hem örnekleme hızı farkını hem de iki bilgisayarın saat kaymasını (clock drift)
    telafi eder: oran 1.0 olduğunda örnekler bit-bit aynen geçer, jitter buffer
    hedefin dışına çıktığında oran çok küçük miktarda (±%0.5) ayarlanır.
    """

    def __init__(self, source: Callable[[int], np.ndarray], channels: int = 2):
        self._source = source
        self._prev = np.zeros((1, channels), dtype=np.float32)
        self._pos = 0.0

    def read(self, n: int, ratio: float) -> np.ndarray:
        if ratio == 1.0 and self._pos != 0.0:
            self._pos = 0.0  # tam orana dönüldüğünde bit-perfect yola geri geç
        if ratio == 1.0:
            new = self._source(n)
            buf = np.concatenate((self._prev, new))
            self._prev = buf[-1:]
            return buf[:-1]
        t = self._pos + ratio * np.arange(n)
        t_end = self._pos + ratio * n
        need = max(int(np.floor(t[-1])) + 1, int(np.floor(t_end)))
        new = self._source(need)
        buf = np.concatenate((self._prev, new))
        i0 = np.minimum(t.astype(np.int64), len(buf) - 2)
        frac = (t - i0)[:, None].astype(np.float32)
        out = buf[i0] * (1.0 - frac) + buf[i0 + 1] * frac
        consumed = min(int(np.floor(t_end)), len(buf) - 1)
        self._prev = buf[consumed:consumed + 1]
        self._pos = t_end - consumed
        return out.astype(np.float32, copy=False)


@contextmanager
def _temp_env(env: dict):
    if not env:
        yield
        return
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        yield
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# --------------------------------------------------------------------------- #
# sounddevice (PortAudio) yardımcıları
# --------------------------------------------------------------------------- #
_pa_lock = threading.Lock()


def refresh_portaudio() -> None:
    """PortAudio aygıt listesini yeniler (açık akış yokken çağrılmalı)."""
    if sd is None:
        return
    with _pa_lock:
        try:
            sd._terminate()
            sd._initialize()
        except Exception as exc:
            log.debug("PortAudio yenilenemedi: %s", exc)


def _hostapi_name(idx: int) -> str:
    try:
        return sd.query_hostapis(idx)["name"]
    except Exception:
        return ""


def _wasapi_index() -> Optional[int]:
    if sd is None:
        return None
    for i, h in enumerate(sd.query_hostapis()):
        if "WASAPI" in h["name"]:
            return i
    return None


def _wasapi_extra(auto_convert: bool = True):
    try:
        return sd.WasapiSettings(exclusive=False, auto_convert=auto_convert)
    except TypeError:
        try:
            return sd.WasapiSettings(exclusive=False)
        except Exception:
            return None
    except Exception:
        return None


def _resolve_sd_index(device: AudioDevice, kind: str) -> Optional[int]:
    """Kaydedilmiş aygıtı (ad + host API) güncel PortAudio indeksine çözer."""
    chan_key = "max_output_channels" if kind == "out" else "max_input_channels"
    if device.ident == "__default__":
        if IS_WINDOWS:
            w = _wasapi_index()
            if w is not None:
                key = "default_output_device" if kind == "out" else "default_input_device"
                idx = sd.query_hostapis(w)[key]
                if idx is not None and idx >= 0:
                    return int(idx)
        return None  # PortAudio varsayılanı
    devices = sd.query_devices()
    for i, d in enumerate(devices):
        if d["name"] == device.ident and d[chan_key] > 0 and (
            not device.hostapi or _hostapi_name(d["hostapi"]) == device.hostapi
        ):
            return i
    if device.index is not None and 0 <= device.index < len(devices):
        if devices[device.index][chan_key] > 0:
            return device.index
    raise RuntimeError(f"Ses aygıtı bulunamadı: {device.name}")


def _find_sd_device_by_name(name: str, kind: str) -> Optional[int]:
    if sd is None:
        return None
    chan_key = "max_output_channels" if kind == "out" else "max_input_channels"
    for i, d in enumerate(sd.query_devices()):
        if d["name"] == name and d[chan_key] > 0:
            return i
    return None


def _pactl_list(kind: str) -> list[str]:
    """`pactl list short sources|sinks` çıktısından ad listesi (soundcard yedeği)."""
    if not shutil.which("pactl"):
        return []
    try:
        out = subprocess.run(["pactl", "list", "short", kind], capture_output=True, text=True, timeout=3).stdout
    except Exception:
        return []
    names = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2:
            names.append(parts[1])
    return names


# --------------------------------------------------------------------------- #
# Aygıt listeleme
# --------------------------------------------------------------------------- #
TONE_DEVICE = AudioDevice(key="tone", name="🧪 Test tonu (440/554 Hz) — bağlantı testi için",
                          backend="tone", direction="in", channels=2)


def list_capture_devices() -> list[AudioDevice]:
    devs: list[AudioDevice] = []

    if IS_WINDOWS:
        if pawp is not None:
            pa = None
            try:
                pa = pawp.PyAudio()
                devs.append(AudioDevice(key="pawp:default", name="🔊 Varsayılan hoparlör (WASAPI Loopback)",
                                        backend="pawp", direction="in", ident="__default__",
                                        loopback=True, is_default=True))
                for lb in pa.get_loopback_device_info_generator():
                    devs.append(AudioDevice(key=f"pawp:{lb['name']}", name=f"🔊 {lb['name']}",
                                            backend="pawp", direction="in", ident=lb["name"],
                                            channels=int(lb["maxInputChannels"]),
                                            default_rate=int(lb["defaultSampleRate"]), loopback=True))
            except Exception as exc:
                log.warning("WASAPI loopback aygıtları listelenemedi: %s", exc)
            finally:
                if pa is not None:
                    pa.terminate()
        else:
            sc = get_soundcard()
            if sc is not None:
                try:
                    for mic in sc.all_microphones(include_loopback=True):
                        if mic.isloopback:
                            devs.append(AudioDevice(key=f"sc-in:{mic.id}", name=f"🔊 {mic.name} (Loopback)",
                                                    backend="soundcard", direction="in", ident=mic.id,
                                                    loopback=True))
                except Exception as exc:
                    log.warning("soundcard loopback listelenemedi: %s", exc)

    linux_pulse_ok = False
    if IS_LINUX:
        sc = get_soundcard()
        if sc is not None:
            try:
                mics = sc.all_microphones(include_loopback=True)
                linux_pulse_ok = True
                devs.append(AudioDevice(key="sc-in:__default_monitor__",
                                        name="🔊 Varsayılan çıkışın sesi (Monitor / sistem sesi)",
                                        backend="soundcard", direction="in", ident="__default_monitor__",
                                        loopback=True, is_default=True))
                for mic in sorted(mics, key=lambda m: not m.isloopback):
                    icon = "🔊" if mic.isloopback else "🎤"
                    devs.append(AudioDevice(key=f"sc-in:{mic.id}", name=f"{icon} {mic.name}",
                                            backend="soundcard", direction="in", ident=mic.id,
                                            loopback=bool(mic.isloopback)))
            except Exception as exc:
                log.warning("PulseAudio/PipeWire kaynakları listelenemedi: %s", exc)
        if not linux_pulse_ok and sd is not None:
            pulse_idx = _find_sd_device_by_name("pulse", "in")
            if pulse_idx is not None:
                for src in sorted(_pactl_list("sources"), key=lambda s: not s.endswith(".monitor")):
                    icon = "🔊" if src.endswith(".monitor") else "🎤"
                    devs.append(AudioDevice(key=f"pulse-in:{src}", name=f"{icon} {src}", backend="sd",
                                            direction="in", ident="pulse", hostapi="ALSA",
                                            loopback=src.endswith(".monitor"), env={"PULSE_SOURCE": src}))
                linux_pulse_ok = bool(devs)

    if sd is not None and (IS_WINDOWS or IS_MAC or (IS_LINUX and not linux_pulse_ok)):
        try:
            wasapi = _wasapi_index() if IS_WINDOWS else None
            for i, d in enumerate(sd.query_devices()):
                if d["max_input_channels"] <= 0:
                    continue
                if IS_WINDOWS and wasapi is not None and d["hostapi"] != wasapi:
                    continue
                hn = _hostapi_name(d["hostapi"])
                devs.append(AudioDevice(key=f"sd-in:{hn}:{d['name']}", name=f"🎤 {d['name']}",
                                        backend="sd", direction="in", ident=d["name"], index=i, hostapi=hn,
                                        channels=int(d["max_input_channels"]),
                                        default_rate=int(d["default_samplerate"])))
        except Exception as exc:
            log.warning("Giriş aygıtları listelenemedi: %s", exc)

    devs.append(TONE_DEVICE)
    return devs


def list_playback_devices() -> list[AudioDevice]:
    devs: list[AudioDevice] = []
    have_pulse = False

    if IS_LINUX:
        sc = get_soundcard()
        if sc is not None:
            try:
                speakers = sc.all_speakers()
                have_pulse = True
                devs.append(AudioDevice(key="sc-out:__default__", name="🔈 Varsayılan çıkış (sistem ayarı)",
                                        backend="soundcard", direction="out", ident="__default__",
                                        is_default=True))
                for spk in speakers:
                    devs.append(AudioDevice(key=f"sc-out:{spk.id}", name=f"🔈 {spk.name}",
                                            backend="soundcard", direction="out", ident=spk.id))
            except Exception as exc:
                log.warning("PipeWire/Pulse çıkışları listelenemedi: %s", exc)
        if not have_pulse and sd is not None and _find_sd_device_by_name("pulse", "out") is not None:
            for sink in _pactl_list("sinks"):
                devs.append(AudioDevice(key=f"pulse-out:{sink}", name=f"🔈 {sink}", backend="sd",
                                        direction="out", ident="pulse", hostapi="ALSA",
                                        env={"PULSE_SINK": sink}))

    if sd is not None:
        try:
            wasapi = _wasapi_index() if IS_WINDOWS else None
            if IS_WINDOWS or not devs:
                devs.insert(0, AudioDevice(key="sd-out:default", name="🔈 Varsayılan çıkış (sistem ayarı)",
                                           backend="sd", direction="out", ident="__default__",
                                           is_default=True, hostapi="Windows WASAPI" if wasapi is not None else ""))
            for i, d in enumerate(sd.query_devices()):
                if d["max_output_channels"] <= 0:
                    continue
                if IS_WINDOWS and wasapi is not None and d["hostapi"] != wasapi:
                    continue
                hn = _hostapi_name(d["hostapi"])
                prefix = "[ALSA] " if IS_LINUX else ""
                devs.append(AudioDevice(key=f"sd-out:{hn}:{d['name']}", name=f"🔈 {prefix}{d['name']}",
                                        backend="sd", direction="out", ident=d["name"], index=i, hostapi=hn,
                                        channels=int(d["max_output_channels"]),
                                        default_rate=int(d["default_samplerate"])))
        except Exception as exc:
            log.warning("Çıkış aygıtları listelenemedi: %s", exc)
    return devs


# --------------------------------------------------------------------------- #
# Yakalama (Capture) arka uçları
# --------------------------------------------------------------------------- #
class CaptureBase:
    """Ses bloklarını thread-safe kuyruğa koyan yakalayıcıların ortak tabanı."""

    def __init__(self, device: AudioDevice, rate: int, block_frames: int):
        self.device = device
        self.requested_rate = int(rate)
        self.block_frames = max(32, int(block_frames))
        self.rate = int(rate)
        self.channels = 2
        self.overflows = 0
        self.error: Optional[str] = None
        self._q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=256)
        self._running = threading.Event()

    def _push(self, data: np.ndarray) -> None:
        try:
            self._q.put_nowait(data)
        except queue.Full:
            try:
                self._q.get_nowait()
            except queue.Empty:
                pass
            self.overflows += 1
            try:
                self._q.put_nowait(data)
            except queue.Full:
                pass

    def read(self, timeout: float = 0.02) -> Optional[np.ndarray]:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        self._running.clear()

    def describe(self) -> str:
        return f"{self.rate} Hz · {self.channels} kanal"


class ToneCapture(CaptureBase):
    """Gerçek zamanlı hızda stereo test tonu üretir (L: 440 Hz, R: 554 Hz)."""

    def start(self) -> None:
        self.rate = self.requested_rate
        self.channels = 2
        self._running.set()
        self._thread = threading.Thread(target=self._run, name="tone-capture", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        n = self.block_frames
        dt = n / self.rate
        idx = 0
        amp = 0.25
        w_l = 2.0 * np.pi * 440.0 / self.rate
        w_r = 2.0 * np.pi * 554.37 / self.rate
        t_next = time.perf_counter()
        while self._running.is_set():
            k = idx + np.arange(n, dtype=np.float64)
            block = np.stack((amp * np.sin(w_l * k), amp * np.sin(w_r * k)), axis=1).astype(np.float32)
            idx += n
            self._push(block)
            t_next += dt
            delay = t_next - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            elif delay < -0.25:
                t_next = time.perf_counter()

    def stop(self) -> None:
        super().stop()
        t = getattr(self, "_thread", None)
        if t is not None:
            t.join(timeout=1.0)


class SoundcardCapture(CaptureBase):
    """libpulse (PipeWire/PulseAudio) veya Windows soundcard üzerinden yakalama."""

    def start(self) -> None:
        sc = get_soundcard()
        if sc is None:
            raise RuntimeError("soundcard kütüphanesi kullanılamıyor (pip install soundcard).")
        ident = self.device.ident
        mic = None
        if ident == "__default_monitor__":
            spk = sc.default_speaker()
            mons = [m for m in sc.all_microphones(include_loopback=True) if m.isloopback]
            mic = next((m for m in mons if m.id == f"{spk.id}.monitor"), None)
            if mic is None:
                mic = next((m for m in mons if spk.name in m.name), None)
            if mic is None and mons:
                mic = mons[0]
        else:
            for m in sc.all_microphones(include_loopback=True):
                if m.id == ident:
                    mic = m
                    break
        if mic is None:
            raise RuntimeError(f"Kaynak bulunamadı: {self.device.name}")
        self._mic = mic
        self.rate = self.requested_rate   # PipeWire/Pulse gerekli dönüşümü kendisi yapar
        self.channels = 2
        self._started = threading.Event()
        self._running.set()
        self._thread = threading.Thread(target=self._run, name="sc-capture", daemon=True)
        self._thread.start()
        if not self._started.wait(3.0):
            log.warning("Kayıt akışı geç açılıyor…")
        if self.error:
            raise RuntimeError(self.error)
        log.info("Yakalama kaynağı: %s", mic.name)

    def _run(self) -> None:
        try:
            with self._mic.recorder(samplerate=self.rate, channels=2, blocksize=self.block_frames) as rec:
                self._started.set()
                while self._running.is_set():
                    data = rec.record(numframes=self.block_frames)
                    self._push(np.asarray(data, dtype=np.float32))
        except Exception as exc:
            self.error = f"Yakalama hatası: {exc}"
            log.error(self.error)
        finally:
            self._started.set()

    def stop(self) -> None:
        super().stop()
        t = getattr(self, "_thread", None)
        if t is not None:
            t.join(timeout=1.5)


class WasapiLoopbackCapture(CaptureBase):
    """Windows: PyAudioWPatch ile WASAPI Loopback (sistemde çalan her şey)."""

    def start(self) -> None:
        if pawp is None:
            raise RuntimeError("PyAudioWPatch kurulu değil (pip install PyAudioWPatch).")
        self._pa = pawp.PyAudio()
        try:
            info = self._resolve()
            self.rate = int(info["defaultSampleRate"])
            self.channels = max(1, int(info["maxInputChannels"]))
            fpb = max(64, self.rate // 100)  # ~10 ms (WASAPI motor periyodu)
            self._stream = self._pa.open(format=pawp.paFloat32, channels=self.channels, rate=self.rate,
                                         input=True, input_device_index=int(info["index"]),
                                         frames_per_buffer=fpb, stream_callback=self._callback)
            self._stream.start_stream()
            log.info("WASAPI loopback: %s (%d Hz, %d kanal)", info["name"], self.rate, self.channels)
        except Exception:
            self._pa.terminate()
            raise

    def _resolve(self) -> dict:
        if self.device.ident == "__default__":
            try:
                return self._pa.get_default_wasapi_loopback()
            except Exception:
                pass
            wasapi = self._pa.get_host_api_info_by_type(pawp.paWASAPI)
            spk = self._pa.get_device_info_by_index(wasapi["defaultOutputDevice"])
            if spk.get("isLoopbackDevice"):
                return spk
            for lb in self._pa.get_loopback_device_info_generator():
                if spk["name"] in lb["name"]:
                    return lb
            raise RuntimeError("Varsayılan hoparlör için loopback aygıtı bulunamadı.")
        for lb in self._pa.get_loopback_device_info_generator():
            if lb["name"] == self.device.ident:
                return lb
        raise RuntimeError(f"Loopback aygıtı bulunamadı: {self.device.ident}")

    def _callback(self, in_data, frame_count, time_info, status):
        if status:
            self.overflows += 1
        if in_data:
            arr = np.frombuffer(in_data, dtype=np.float32).reshape(-1, self.channels).copy()
            self._push(arr)
        return (None, pawp.paContinue)

    def stop(self) -> None:
        super().stop()
        try:
            self._stream.stop_stream()
            self._stream.close()
        except Exception:
            pass
        try:
            self._pa.terminate()
        except Exception:
            pass


class SdInputCapture(CaptureBase):
    """sounddevice (PortAudio) giriş aygıtı: mikrofon, VB-Cable, ALSA, pulse(env) vb."""

    def start(self) -> None:
        if sd is None:
            raise RuntimeError("sounddevice kullanılamıyor (PortAudio kurulu mu?).")
        dev = self.device
        with _temp_env(dev.env):
            if dev.env:
                idx = _find_sd_device_by_name(dev.ident, "in")
                max_ch, def_rate, is_wasapi = 2, self.requested_rate, False
            else:
                idx = _resolve_sd_index(dev, "in")
                info = sd.query_devices(idx, "input")
                max_ch = int(info["max_input_channels"])
                def_rate = int(info["default_samplerate"])
                is_wasapi = "WASAPI" in _hostapi_name(info["hostapi"])
            ch2 = min(2, max_ch)
            candidates = []
            if is_wasapi:
                candidates.append((self.requested_rate, ch2, _wasapi_extra(True)))
                candidates.append((def_rate, max_ch, None))
            else:
                candidates += [(self.requested_rate, ch2, None), (def_rate, ch2, None), (def_rate, max_ch, None)]
            last_exc: Optional[Exception] = None
            self._stream = None
            for rate, ch, extra in candidates:
                try:
                    self._stream = sd.InputStream(device=idx, samplerate=rate, channels=ch, dtype="float32",
                                                  latency="low", callback=self._callback, extra_settings=extra)
                    self.channels = ch
                    break
                except Exception as exc:
                    last_exc = exc
            if self._stream is None:
                raise RuntimeError(f"Giriş aygıtı açılamadı: {last_exc}")
            self.rate = int(self._stream.samplerate)
            self._stream.start()
        log.info("Giriş aygıtı: %s (%d Hz, %d kanal)", dev.name, self.rate, self.channels)

    def _callback(self, indata, frames, time_info, status):
        if status.input_overflow:
            self.overflows += 1
        self._push(indata.copy())

    def stop(self) -> None:
        super().stop()
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass


def create_capture(device: AudioDevice, rate: int, block_frames: int) -> CaptureBase:
    if device.backend == "tone":
        return ToneCapture(device, rate, block_frames)
    if device.backend == "pawp":
        return WasapiLoopbackCapture(device, rate, block_frames)
    if device.backend == "soundcard":
        return SoundcardCapture(device, rate, block_frames)
    if device.backend == "sd":
        return SdInputCapture(device, rate, block_frames)
    raise ValueError(f"Bilinmeyen yakalama arka ucu: {device.backend}")


# --------------------------------------------------------------------------- #
# Çalma (Playback) arka uçları
# --------------------------------------------------------------------------- #
PullFn = Callable[[int], np.ndarray]


class PlaybackBase:
    def __init__(self, device: AudioDevice, rate: int, pull: PullFn):
        self.device = device
        self.requested_rate = int(rate)
        self.rate = int(rate)
        self.channels = 2
        self._pull = pull
        self.underflows = 0
        self.latency = 0.0     # saniye
        self.error: Optional[str] = None

    def open(self) -> None:
        raise NotImplementedError

    def start(self) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError


class SdPlayback(PlaybackBase):
    """sounddevice callback tabanlı çıkış (Windows WASAPI / Linux ALSA)."""

    def open(self) -> None:
        if sd is None:
            raise RuntimeError("sounddevice kullanılamıyor (PortAudio kurulu mu?).")
        dev = self.device
        with _temp_env(dev.env):
            if dev.env:
                idx = _find_sd_device_by_name(dev.ident, "out")
                max_ch, def_rate, is_wasapi = 2, self.requested_rate, False
            else:
                idx = _resolve_sd_index(dev, "out")
                info = sd.query_devices(idx, "output") if idx is not None else sd.query_devices(kind="output")
                max_ch = int(info["max_output_channels"])
                def_rate = int(info["default_samplerate"])
                is_wasapi = "WASAPI" in _hostapi_name(info["hostapi"])
            ch = min(2, max_ch)
            latency = "low" if (IS_WINDOWS or IS_MAC) else 0.02
            candidates = []
            if is_wasapi:
                candidates.append((self.requested_rate, ch, _wasapi_extra(True)))
            candidates += [(self.requested_rate, ch, None), (def_rate, ch, None)]
            last_exc: Optional[Exception] = None
            self._stream = None
            for rate, c, extra in candidates:
                try:
                    self._stream = sd.OutputStream(device=idx, samplerate=rate, channels=c, dtype="float32",
                                                   latency=latency, callback=self._callback, extra_settings=extra)
                    self.channels = c
                    break
                except Exception as exc:
                    last_exc = exc
            if self._stream is None:
                raise RuntimeError(f"Çıkış aygıtı açılamadı: {last_exc}")
            self.rate = int(self._stream.samplerate)
            self.latency = float(self._stream.latency)

    def start(self) -> None:
        with _temp_env(self.device.env):
            self._stream.start()
        log.info("Çıkış: %s (%d Hz, çıkış gecikmesi %.1f ms)", self.device.name, self.rate, self.latency * 1000)

    def _callback(self, outdata, frames, time_info, status):
        if status.output_underflow:
            self.underflows += 1
        try:
            data = self._pull(frames)
            if self.channels == 2:
                outdata[:] = data
            elif self.channels == 1:
                outdata[:, 0] = data.mean(axis=1)
            else:
                outdata.fill(0)
                outdata[:, :2] = data
        except Exception as exc:  # ses iş parçacığında asla istisna yükseltme
            outdata.fill(0)
            self.error = str(exc)

    def stop(self) -> None:
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass


class SoundcardPlayback(PlaybackBase):
    """Linux: libpulse üzerinden doğrudan PipeWire/Pulse sink'ine çalma."""

    BLOCK_MS = 10

    def open(self) -> None:
        sc = get_soundcard()
        if sc is None:
            raise RuntimeError("soundcard kütüphanesi kullanılamıyor.")
        if self.device.ident == "__default__":
            spk = sc.default_speaker()
        else:
            spk = next((s for s in sc.all_speakers() if s.id == self.device.ident), None)
            if spk is None:
                raise RuntimeError(f"Çıkış aygıtı bulunamadı: {self.device.name}")
        self._speaker = spk
        self.rate = self.requested_rate     # sunucu gerekirse dönüştürür
        self.channels = 2
        self._block = max(64, self.rate * self.BLOCK_MS // 1000)
        self.latency = self.BLOCK_MS / 1000.0

    def start(self) -> None:
        self._running = threading.Event()
        self._running.set()
        self._opened = threading.Event()
        self._thread = threading.Thread(target=self._run, name="sc-playback", daemon=True)
        self._thread.start()
        self._opened.wait(3.0)
        if self.error:
            raise RuntimeError(self.error)
        log.info("Çıkış: %s (%d Hz)", self._speaker.name, self.rate)

    def _run(self) -> None:
        try:
            with self._speaker.player(samplerate=self.rate, channels=2, blocksize=self._block) as player:
                self._opened.set()
                i = 0
                while self._running.is_set():
                    player.play(self._pull(self._block))
                    i += 1
                    if i % 50 == 1:
                        try:
                            lat = float(player.latency)
                            if 0.0 <= lat < 2.0:
                                self.latency = lat
                        except Exception:
                            pass
        except Exception as exc:
            self.error = f"Çalma hatası: {exc}"
            log.error(self.error)
        finally:
            self._opened.set()

    def stop(self) -> None:
        running = getattr(self, "_running", None)
        if running is not None:
            running.clear()
        t = getattr(self, "_thread", None)
        if t is not None:
            t.join(timeout=1.5)


def create_playback(device: AudioDevice, rate: int, pull: PullFn) -> PlaybackBase:
    if device.backend == "soundcard":
        return SoundcardPlayback(device, rate, pull)
    if device.backend == "sd":
        return SdPlayback(device, rate, pull)
    raise ValueError(f"Bilinmeyen çalma arka ucu: {device.backend}")


def backend_summary() -> str:
    parts = []
    if IS_WINDOWS:
        parts.append("WASAPI Loopback: " + ("PyAudioWPatch" if pawp else ("soundcard" if get_soundcard() else "YOK")))
    if IS_LINUX:
        parts.append("PipeWire/Pulse: " + ("soundcard (libpulse)" if get_soundcard() else "pactl + PortAudio"))
    parts.append("PortAudio: " + ("var" if sd else "YOK"))
    parts.append("Resampler: " + ("soxr (HQ)" if soxr else "doğrusal"))
    return " | ".join(parts)
