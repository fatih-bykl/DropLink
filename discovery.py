"""
discovery.py — Yerel ağda alıcıların otomatik bulunması.

İki mekanizma birlikte çalışır:
  1. UDP Broadcast işaretçileri (beacon): Alıcı her saniye tüm yayın (broadcast)
     adreslerine küçük bir JSON paketi gönderir. Göndericiler DISCOVERY_PORT'u dinler.
     Bağımlılık gerektirmez, Windows ve Linux'ta aynı şekilde çalışır.
  2. mDNS / Zeroconf (isteğe bağlı, `zeroconf` paketi kuruluysa):
     "_droplink._udp.local." servisi yayınlanır ve taranır.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import platform
import socket
import sys
import threading
import time
import uuid
from typing import Callable, Optional

from PyQt6.QtCore import QThread, pyqtSignal

log = logging.getLogger("droplink.discovery")

IS_WINDOWS = sys.platform.startswith("win")

DISCOVERY_PORT = 50555
SERVICE_TYPE = "_droplink._udp.local."
APP_TAG = "DropLink"
PROTO_VERSION = 1
INSTANCE_ID = uuid.uuid4().hex[:12]
BEACON_TIMEOUT = 4.0

try:
    import ifaddr  # zeroconf'un da bağımlılığı
except Exception:
    ifaddr = None

try:
    from zeroconf import IPVersion, ServiceBrowser, ServiceInfo, ServiceStateChange, Zeroconf
except Exception:
    Zeroconf = None


def _ipv4_interfaces() -> list[ipaddress.IPv4Interface]:
    result: list[ipaddress.IPv4Interface] = []
    if ifaddr is not None:
        try:
            for adapter in ifaddr.get_adapters():
                for ip in adapter.ips:
                    if isinstance(ip.ip, str):
                        try:
                            result.append(ipaddress.IPv4Interface(f"{ip.ip}/{ip.network_prefix}"))
                        except ValueError:
                            pass
        except Exception as exc:
            log.debug("Arayüzler okunamadı: %s", exc)
    if not result:
        # ifaddr yoksa: varsayılan rotanın kaynak IP'sini bul (paket gönderilmez)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            result.append(ipaddress.IPv4Interface(f"{s.getsockname()[0]}/24"))
            s.close()
        except Exception:
            pass
    return result


def local_ipv4_addresses() -> list[str]:
    ips = []
    for itf in _ipv4_interfaces():
        ip = itf.ip
        if ip.is_loopback or ip.is_link_local:
            continue
        ips.append(str(ip))
    return sorted(set(ips))


def broadcast_addresses() -> list[str]:
    addrs = {"255.255.255.255", "127.0.0.1"}  # 127.0.0.1: aynı bilgisayardaki göndericiler için
    for itf in _ipv4_interfaces():
        if itf.ip.is_loopback or itf.network.prefixlen >= 31:
            continue
        addrs.add(str(itf.network.broadcast_address))
    return sorted(addrs)


def is_local_ip(ip: str) -> bool:
    return ip.startswith("127.") or ip in local_ipv4_addresses()


def _safe_instance_name(name: str) -> str:
    clean = "".join(ch for ch in name if ch.isprintable() and ch not in ".\\")
    raw = clean.encode("utf-8")[:40].decode("utf-8", "ignore") or "DropLink"
    return f"{raw}-{INSTANCE_ID}"


class Announcer(threading.Thread):
    """Alıcı tarafı: kendini ağda duyurur (broadcast + isteğe bağlı mDNS)."""

    def __init__(self, name: str, port: int, state_fn: Optional[Callable[[], str]] = None, interval: float = 1.0):
        super().__init__(name="discovery-announcer", daemon=True)
        self.device_name = name
        self.port = int(port)
        self.state_fn = state_fn
        self.interval = interval
        self._stop_evt = threading.Event()
        self._zc = None
        self._zc_info = None

    def _beacon(self, bye: bool = False) -> bytes:
        msg = {
            "app": APP_TAG, "v": PROTO_VERSION, "role": "receiver", "id": INSTANCE_ID,
            "name": self.device_name, "port": self.port, "os": platform.system(),
            "state": (self.state_fn() if self.state_fn else "idle"),
        }
        if bye:
            msg["bye"] = True
        return json.dumps(msg, ensure_ascii=False).encode("utf-8")

    def _start_zeroconf(self) -> None:
        if Zeroconf is None:
            return
        try:
            ips = local_ipv4_addresses()
            if not ips:
                return
            host = socket.gethostname().split(".")[0] or "droplink"
            info = ServiceInfo(
                SERVICE_TYPE,
                f"{_safe_instance_name(self.device_name)}.{SERVICE_TYPE}",
                addresses=[socket.inet_aton(ip) for ip in ips],
                port=self.port,
                properties={"name": self.device_name, "id": INSTANCE_ID, "v": str(PROTO_VERSION)},
                server=f"{host}-{INSTANCE_ID}.local.",
            )
            zc = Zeroconf(ip_version=IPVersion.V4Only)
            zc.register_service(info, allow_name_change=True)
            self._zc, self._zc_info = zc, info
            log.info("mDNS servisi yayınlandı (%s)", SERVICE_TYPE)
        except Exception as exc:
            log.info("mDNS yayını başlatılamadı (broadcast kullanılacak): %s", exc)
            self._zc = None

    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._start_zeroconf()
        addrs = broadcast_addresses()
        last_refresh = time.monotonic()
        try:
            while not self._stop_evt.is_set():
                if time.monotonic() - last_refresh > 10.0:
                    addrs = broadcast_addresses()
                    last_refresh = time.monotonic()
                pkt = self._beacon()
                for a in addrs:
                    try:
                        sock.sendto(pkt, (a, DISCOVERY_PORT))
                    except OSError:
                        pass
                self._stop_evt.wait(self.interval)
            pkt = self._beacon(bye=True)
            for a in addrs:
                try:
                    sock.sendto(pkt, (a, DISCOVERY_PORT))
                except OSError:
                    pass
        finally:
            sock.close()
            if self._zc is not None:
                try:
                    self._zc.unregister_service(self._zc_info)
                    self._zc.close()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop_evt.set()
        if self.is_alive():
            self.join(timeout=3.0)


class DiscoveryBrowser(QThread):
    """Gönderici tarafı: ağdaki alıcıları toplar ve listeyi sinyal ile UI'ya iletir."""

    devices_changed = pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop_evt = threading.Event()
        self._lock = threading.Lock()
        self._devices: dict[str, dict] = {}
        self._mdns: dict[str, dict] = {}   # mDNS servis adı -> kayıt
        self._zc = None

    def stop(self) -> None:
        self._stop_evt.set()

    # ---- mDNS -------------------------------------------------------------
    def _on_service(self, zeroconf, service_type, name, state_change) -> None:
        try:
            if state_change is ServiceStateChange.Removed:
                with self._lock:
                    self._mdns.pop(name, None)
                return
            info = zeroconf.get_service_info(service_type, name, timeout=1500)
            if info is None:
                return
            ips = info.parsed_addresses(IPVersion.V4Only)
            if not ips:
                return
            props = {k.decode(): (v.decode("utf-8", "ignore") if v else "") for k, v in info.properties.items()}
            with self._lock:
                self._mdns[name] = {
                    "id": props.get("id") or name, "name": props.get("name") or name.split(".")[0],
                    "ip": ips[0], "port": int(info.port), "state": "idle", "source": "mDNS",
                    "last_seen": time.monotonic(), "os": "",
                }
        except Exception as exc:
            log.debug("mDNS kaydı işlenemedi: %s", exc)

    def _start_zeroconf(self) -> None:
        if Zeroconf is None:
            return
        try:
            self._zc = Zeroconf(ip_version=IPVersion.V4Only)
            self._browser = ServiceBrowser(self._zc, SERVICE_TYPE, handlers=[self._on_service])
        except Exception as exc:
            log.info("mDNS taraması başlatılamadı: %s", exc)
            self._zc = None

    # ---- ana döngü --------------------------------------------------------
    def run(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if hasattr(socket, "SO_REUSEPORT") and not IS_WINDOWS:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
            except OSError:
                pass
        try:
            sock.bind(("", DISCOVERY_PORT))
            sock.settimeout(0.25)
        except OSError as exc:
            log.warning("Keşif portu %d açılamadı (%s); yalnızca mDNS/manuel IP kullanılabilir.",
                        DISCOVERY_PORT, exc)
            sock.close()
            sock = None
        self._start_zeroconf()
        last_emit = 0.0
        last_snapshot: list = []
        try:
            while not self._stop_evt.is_set():
                if sock is not None:
                    try:
                        data, addr = sock.recvfrom(4096)
                        self._handle_beacon(data, addr)
                    except socket.timeout:
                        pass
                    except OSError:
                        self._stop_evt.wait(0.25)
                else:
                    self._stop_evt.wait(0.25)
                now = time.monotonic()
                if now - last_emit >= 0.5:
                    snap = self._snapshot(now)
                    if snap != last_snapshot or now - last_emit >= 2.0:
                        self.devices_changed.emit(snap)
                        last_snapshot = snap
                    last_emit = now
        finally:
            if sock is not None:
                sock.close()
            if self._zc is not None:
                try:
                    self._zc.close()
                except Exception:
                    pass

    def _handle_beacon(self, data: bytes, addr) -> None:
        try:
            msg = json.loads(data.decode("utf-8"))
        except Exception:
            return
        if not isinstance(msg, dict) or msg.get("app") != APP_TAG or msg.get("role") != "receiver":
            return
        dev_id = str(msg.get("id", ""))
        if not dev_id:
            return
        ip = addr[0]
        with self._lock:
            if msg.get("bye"):
                self._devices.pop(dev_id, None)
                return
            old = self._devices.get(dev_id)
            # Aynı alıcı hem 127.0.0.1 hem LAN IP'den duyulabilir: LAN IP'yi tercih et.
            if old and not old["ip"].startswith("127.") and ip.startswith("127.") \
                    and time.monotonic() - old["last_seen"] < BEACON_TIMEOUT:
                old["last_seen"] = time.monotonic()
                old["state"] = str(msg.get("state", "idle"))
                return
            self._devices[dev_id] = {
                "id": dev_id, "name": str(msg.get("name", ip))[:64], "ip": ip,
                "port": int(msg.get("port", 0)), "state": str(msg.get("state", "idle")),
                "source": "broadcast", "last_seen": time.monotonic(), "os": str(msg.get("os", "")),
            }

    def _snapshot(self, now: float) -> list:
        with self._lock:
            for k in [k for k, v in self._devices.items() if now - v["last_seen"] > BEACON_TIMEOUT]:
                del self._devices[k]
            merged = {k: dict(v) for k, v in self._devices.items()}
            for rec in self._mdns.values():
                if rec["id"] not in merged:
                    merged[rec["id"]] = dict(rec)
        out = []
        local_ips = set(local_ipv4_addresses()) if merged else set()
        for rec in merged.values():
            rec.pop("last_seen", None)
            rec["local"] = rec["ip"].startswith("127.") or rec["ip"] in local_ips
            out.append(rec)
        out.sort(key=lambda r: (r["local"], r["name"].lower(), r["ip"]))
        return out
