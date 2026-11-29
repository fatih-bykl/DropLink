"""
headless.py — Arayüzsüz (komut satırı) çalışma modu.

Test, otomasyon ve sunucu kullanımı içindir. Telemetri her saniye tek satır olarak
standart çıktıya yazılır; böylece iki bilgisayar arasındaki testler terminalden izlenebilir.

Örnekler:
    python main.py --list-devices
    python main.py --headless receiver --output default --jitter 30
    python main.py --headless sender --host 192.168.1.222 --source tone --fec
    python main.py --headless sender --host 192.168.1.222 --source loopback --duration 60
"""
from __future__ import annotations

import logging
import signal
import socket
import sys
import time
from typing import Optional

import audio_engine as ae
import network_manager as nm

log = logging.getLogger("droplink.headless")


def _pick(devices: list, query: Optional[str], prefer_loopback: bool = False) -> ae.AudioDevice:
    """Aygıtı anahtar, 'default', 'loopback', 'tone' veya ad parçasına göre seçer."""
    q = (query or "default").strip()
    if q == "tone":
        return ae.TONE_DEVICE
    if q in ("default", "loopback"):
        for d in devices:
            if d.is_default and (d.loopback or not prefer_loopback):
                return d
        if prefer_loopback:
            for d in devices:
                if d.loopback:
                    return d
        if devices:
            return devices[0]
        raise SystemExit("Uygun aygıt bulunamadı.")
    for d in devices:
        if d.key == q:
            return d
    matches = [d for d in devices if q.lower() in d.name.lower()]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SystemExit(f"Aygıt bulunamadı: {q!r}. Liste için: python main.py --list-devices")
    raise SystemExit(f"Birden fazla aygıt eşleşti ({q!r}): " + "; ".join(d.name for d in matches))


def list_devices() -> int:
    print("== Yakalama kaynakları (gönderici --source) ==")
    for d in ae.list_capture_devices():
        flags = ("varsayılan " if d.is_default else "") + ("loopback" if d.loopback else "")
        print(f"  {d.key:<60} {d.name}  {('[' + flags.strip() + ']') if flags.strip() else ''}")
    print("\n== Çıkış aygıtları (alıcı --output) ==")
    for d in ae.list_playback_devices():
        print(f"  {d.key:<60} {d.name}{'  [varsayılan]' if d.is_default else ''}")
    print("\n" + ae.backend_summary())
    return 0


def _fmt(v, unit: str = "", digits: int = 1) -> str:
    return "—" if v is None else f"{v:.{digits}f}{unit}"


def _db(p: float) -> str:
    import math
    return "-inf" if p <= 1e-6 else f"{20 * math.log10(p):.0f}"


def run(args) -> int:
    from PyQt6.QtCore import QCoreApplication, QTimer

    app = QCoreApplication([sys.argv[0]])
    name = args.name or socket.gethostname()

    if args.headless == "sender":
        if not args.host:
            raise SystemExit("--host gerekli (alıcının IP adresi).")
        dev = _pick(ae.list_capture_devices(), args.source, prefer_loopback=True)
        profile = ae.profile_by_key(args.profile)
        worker = nm.SenderWorker(dev, profile, args.host, args.port, args.fec, name)
        print(f"Gönderici: {dev.name} → {args.host}:{args.port} | {profile.label} | FEC={'açık' if args.fec else 'kapalı'}",
              flush=True)
    else:
        dev = _pick(ae.list_playback_devices(), args.output)
        worker = nm.ReceiverWorker(dev, args.port, args.jitter, not args.no_adaptive,
                                   args.volume / 100.0, args.volume <= 0, name)
        print(f"Alıcı: {dev.name} | UDP {args.port} | jitter {args.jitter} ms "
              f"{'(uyarlamalı)' if not args.no_adaptive else ''} | ses %{args.volume:.0f}", flush=True)

    state = {"last": {}, "peak": [0.0, 0.0], "failed": None, "t0": time.monotonic()}

    def on_tel(d: dict) -> None:
        state["last"] = d
        pk = d.get("peaks") or (0.0, 0.0)
        state["peak"] = [max(state["peak"][0], pk[0]), max(state["peak"][1], pk[1])]

    def on_fail(msg: str) -> None:
        state["failed"] = msg
        print(f"HATA: {msg}", flush=True)

    def report() -> None:
        d = state["last"]
        if not d:
            return
        el = time.monotonic() - state["t0"]
        line = (f"[{el:6.1f}s] {d.get('status_text', ''):<34} "
                f"gecikme={_fmt(d.get('latency_ms'), 'ms', 0)} kayıp={_fmt(d.get('loss_pct'), '%', 2)} "
                f"tampon={_fmt(d.get('buffer_ms'), 'ms', 0)}/{_fmt(d.get('target_ms'), 'ms', 0)} "
                f"jitter={_fmt(d.get('jitter_ms'), 'ms')} rtt={_fmt(d.get('rtt_ms'), 'ms')} "
                f"hız={(d.get('kbps') or 0):.0f}kbps boşalma={d.get('underruns', 0)} "
                f"fec={d.get('fec_recovered', 0)} seviye(dB)={_db(state['peak'][0])}/{_db(state['peak'][1])}")
        print(line, flush=True)
        state["peak"] = [0.0, 0.0]

    worker.telemetry.connect(on_tel)
    worker.failed.connect(on_fail)
    worker.finished.connect(app.quit)

    def shutdown(*_) -> None:
        worker.stop()

    signal.signal(signal.SIGINT, shutdown)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, shutdown)
    timer = QTimer()
    timer.timeout.connect(report)
    timer.start(1000)
    if args.duration > 0:
        QTimer.singleShot(int(args.duration * 1000), shutdown)

    worker.start()
    app.exec()
    worker.wait(3000)
    print("Bitti.", flush=True)
    return 1 if state["failed"] else 0
