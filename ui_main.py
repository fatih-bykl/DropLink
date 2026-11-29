"""
ui_main.py — PyQt6 ana pencere, VU metre, sistem tepsisi (tray) ve ayarlar.

Tüm ağır işler (ses yakalama/çalma, ağ, aygıt taraması, keşif) QThread'lerde
çalışır; UI yalnızca sinyallerle güncellenir, böylece arayüz asla donmaz.
"""
from __future__ import annotations

import logging
import math
import socket
import time
from typing import Optional

from PyQt6.QtCore import QObject, QPointF, QRectF, QSettings, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap)
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout,
                             QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                             QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
                             QSlider, QSpinBox, QStackedWidget, QSystemTrayIcon, QVBoxLayout, QWidget)

import audio_engine as ae
import discovery
import network_manager as nm

APP_NAME = "DropLink"
APP_VERSION = "1.0.0"
log = logging.getLogger("droplink.ui")

ACCENT = "#4f8cff"
GOOD = "#3ecf8e"
WARN = "#f5b942"
BAD = "#ff5d5d"
MUTED = "#8a93a6"


# --------------------------------------------------------------------------- #
# Simge (harici dosya gerektirmez)
# --------------------------------------------------------------------------- #
def make_app_icon(active: bool = False) -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = size / 64.0
        grad = QLinearGradient(0, 0, size, size)
        if active:
            grad.setColorAt(0, QColor("#3ecf8e"))
            grad.setColorAt(1, QColor("#1f9d6a"))
        else:
            grad.setColorAt(0, QColor("#5b8dff"))
            grad.setColorAt(1, QColor("#3a5bd9"))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(2 * s, 2 * s, 60 * s, 60 * s), 14 * s, 14 * s)
        # hoparlör
        path = QPainterPath()
        path.moveTo(12 * s, 26 * s)
        path.lineTo(20 * s, 26 * s)
        path.lineTo(30 * s, 17 * s)
        path.lineTo(30 * s, 47 * s)
        path.lineTo(20 * s, 38 * s)
        path.lineTo(12 * s, 38 * s)
        path.closeSubpath()
        p.setBrush(QColor("white"))
        p.drawPath(path)
        # dalgalar
        pen = QPen(QColor("white"))
        pen.setWidthF(max(1.2, 3.6 * s))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for r in (8, 15):
            p.drawArc(QRectF((34 - r) * s, (32 - r) * s, 2 * r * s, 2 * r * s), -45 * 16, 90 * 16)
        p.end()
        icon.addPixmap(pm)
    return icon


# --------------------------------------------------------------------------- #
# Günlük (log) köprüsü: herhangi bir iş parçacığından UI'ya güvenli aktarım
# --------------------------------------------------------------------------- #
class LogBridge(QObject):
    message = pyqtSignal(str, int)


class QtLogHandler(logging.Handler):
    def __init__(self, bridge: LogBridge):
        super().__init__(level=logging.INFO)
        self.bridge = bridge
        self.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.bridge.message.emit(self.format(record), record.levelno)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
# Arka planda aygıt taraması
# --------------------------------------------------------------------------- #
class DeviceScanner(QThread):
    done = pyqtSignal(list, list)

    def __init__(self, rescan: bool, parent=None):
        super().__init__(parent)
        self.rescan = rescan

    def run(self) -> None:
        if self.rescan:
            ae.refresh_portaudio()
        caps, outs = [], []
        try:
            caps = ae.list_capture_devices()
        except Exception as exc:
            log.error("Kaynaklar listelenemedi: %s", exc)
        try:
            outs = ae.list_playback_devices()
        except Exception as exc:
            log.error("Çıkışlar listelenemedi: %s", exc)
        self.done.emit(caps, outs)


# --------------------------------------------------------------------------- #
# Özel bileşenler
# --------------------------------------------------------------------------- #
class VUMeter(QWidget):
    """Stereo tepe (peak) seviye göstergesi: anlık yükseliş, yumuşak düşüş, tepe tutma."""

    MIN_DB = -60.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._db = [self.MIN_DB, self.MIN_DB]
        self._hold = [self.MIN_DB, self.MIN_DB]
        self._hold_t = [0.0, 0.0]
        self._last = time.monotonic()
        self.setMinimumHeight(58)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._decay)
        self._timer.start(33)

    def set_peaks(self, peaks) -> None:
        now = time.monotonic()
        for i in range(2):
            p = float(peaks[i]) if i < len(peaks) else 0.0
            db = 20.0 * math.log10(p) if p > 1e-6 else self.MIN_DB
            db = max(self.MIN_DB, min(0.0, db))
            if db > self._db[i]:
                self._db[i] = db
            if db >= self._hold[i]:
                self._hold[i] = db
                self._hold_t[i] = now

    def reset(self) -> None:
        self._db = [self.MIN_DB, self.MIN_DB]
        self._hold = [self.MIN_DB, self.MIN_DB]
        self.update()

    def _decay(self) -> None:
        now = time.monotonic()
        dt = now - self._last
        self._last = now
        for i in range(2):
            self._db[i] = max(self.MIN_DB, self._db[i] - 26.0 * dt)
            if now - self._hold_t[i] > 1.2:
                self._hold[i] = max(self.MIN_DB, self._hold[i] - 20.0 * dt)
        self.update()

    def _x(self, db: float, x0: float, w: float) -> float:
        return x0 + w * (db - self.MIN_DB) / (0.0 - self.MIN_DB)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        label_w = 16.0
        x0, bw = label_w, w - label_w - 2
        bar_h = (h - 20) / 2.0 - 3
        grad = QLinearGradient(x0, 0, x0 + bw, 0)
        grad.setColorAt(0.0, QColor("#2fbf71"))
        grad.setColorAt((-12 - self.MIN_DB) / -self.MIN_DB, QColor("#8bd346"))
        grad.setColorAt((-6 - self.MIN_DB) / -self.MIN_DB, QColor("#f5c842"))
        grad.setColorAt(1.0, QColor("#ff4d4d"))
        font = QFont(self.font())
        font.setPointSizeF(max(7.0, font.pointSizeF() - 1.5))
        p.setFont(font)
        for i, name in enumerate(("L", "R")):
            y = 2 + i * (bar_h + 6)
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, y, label_w - 2, bar_h), Qt.AlignmentFlag.AlignCenter, name)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255, 18))
            p.drawRoundedRect(QRectF(x0, y, bw, bar_h), 4, 4)
            xe = self._x(self._db[i], x0, bw)
            if xe > x0 + 1:
                p.setBrush(QBrush(grad))
                p.drawRoundedRect(QRectF(x0, y, xe - x0, bar_h), 4, 4)
            xh = self._x(self._hold[i], x0, bw)
            if self._hold[i] > self.MIN_DB + 1:
                p.setBrush(QColor("white"))
                p.drawRect(QRectF(min(xh, x0 + bw - 2), y, 2, bar_h))
        # ölçek
        p.setPen(QColor(MUTED))
        ys = h - 16
        for db in (-60, -48, -36, -24, -18, -12, -6, -3, 0):
            x = self._x(db, x0, bw)
            p.drawLine(QPointF(x, ys), QPointF(x, ys + 3))
            p.drawText(QRectF(x - 14, ys + 2, 28, 14), Qt.AlignmentFlag.AlignCenter, str(db))
        p.end()


class StatTile(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName("statTile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("statTitle")
        self.value = QLabel("—")
        self.value.setObjectName("statValue")
        self.sub = QLabel("")
        self.sub.setObjectName("statSub")
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, value: str, color: Optional[str] = None, sub: str = "") -> None:
        self.value.setText(value)
        self.value.setStyleSheet(f"color: {color};" if color else "")
        self.sub.setText(sub)


def _fmt_ms(v) -> str:
    return "—" if v is None else f"{v:.0f} ms" if v >= 10 else f"{v:.1f} ms"


# --------------------------------------------------------------------------- #
# Ana pencere
# --------------------------------------------------------------------------- #
class MainWindow(QMainWindow):
    MODE_SENDER = 0
    MODE_RECEIVER = 1

    def __init__(self, log_bridge: Optional[LogBridge] = None):
        super().__init__()
        self.settings = QSettings(APP_NAME, APP_NAME)
        self._sender: Optional[nm.SenderWorker] = None
        self._receiver: Optional[nm.ReceiverWorker] = None
        self._discovery: Optional[discovery.DiscoveryBrowser] = None
        self._scanner: Optional[DeviceScanner] = None
        self._capture_devices: list[ae.AudioDevice] = []
        self._playback_devices: list[ae.AudioDevice] = []
        self._discovered: list[dict] = []
        self._selected_rx_id: Optional[str] = None
        self._stopping = False
        self._really_quit = False
        self._tray_hint_shown = False
        self._last_tooltip = 0.0
        self._icon_idle = make_app_icon(False)
        self._icon_active = make_app_icon(True)

        self.setWindowTitle(f"{APP_NAME} — LAN Ses Aktarımı")
        self.setWindowIcon(self._icon_idle)
        self.setMinimumSize(QSize(900, 640))

        self._build_ui()
        self._build_tray()
        self._load_settings()
        if log_bridge is not None:
            log_bridge.message.connect(self._append_log)
        self._on_mode_changed(self.mode_group.checkedId())
        self._scan_devices(rescan=False)
        log.info("%s %s hazır. %s", APP_NAME, APP_VERSION, ae.backend_summary())

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(12)

        # Başlık + mod seçimi
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel(APP_NAME)
        title.setObjectName("appTitle")
        subtitle = QLabel("Yerel ağda düşük gecikmeli, yüksek kaliteli sistem sesi aktarımı")
        subtitle.setObjectName("appSubtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch(1)
        self.mode_group = QButtonGroup(self)
        self.btn_mode_sender = QPushButton("📤  Gönderici (Ses Ver)")
        self.btn_mode_receiver = QPushButton("📥  Alıcı (Ses Al)")
        for i, b in enumerate((self.btn_mode_sender, self.btn_mode_receiver)):
            b.setCheckable(True)
            b.setObjectName("modeButton")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(b, i)
            header.addWidget(b)
        self.btn_mode_sender.setChecked(True)
        self.mode_group.idClicked.connect(self._on_mode_changed)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)

        # Sol: yapılandırma
        left = QVBoxLayout()
        left.setSpacing(10)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_sender_page())
        self.stack.addWidget(self._build_receiver_page())
        left.addWidget(self.stack, 1)
        self.btn_start = QPushButton("▶  Başlat")
        self.btn_start.setObjectName("startButton")
        self.btn_start.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_start.setMinimumHeight(46)
        self.btn_start.clicked.connect(self._toggle_running)
        left.addWidget(self.btn_start)
        left_w = QWidget()
        left_w.setLayout(left)
        left_w.setMinimumWidth(430)
        body.addWidget(left_w, 5)

        # Sağ: telemetri + günlük
        right = QVBoxLayout()
        right.setSpacing(10)
        tel = QGroupBox("Canlı Telemetri")
        tl = QVBoxLayout(tel)
        status_row = QHBoxLayout()
        self.status_dot = QLabel("●")
        self.status_dot.setObjectName("statusDot")
        self.status_label = QLabel("Hazır")
        self.status_label.setObjectName("statusLabel")
        status_row.addWidget(self.status_dot)
        status_row.addWidget(self.status_label, 1)
        tl.addLayout(status_row)
        self.detail_label = QLabel("")
        self.detail_label.setObjectName("detailLabel")
        self.detail_label.setWordWrap(True)
        tl.addWidget(self.detail_label)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.tile_latency = StatTile("Gecikme (uçtan uca)")
        self.tile_loss = StatTile("Paket Kaybı")
        self.tile_bitrate = StatTile("Bit Hızı")
        self.tile_buffer = StatTile("Jitter Buffer")
        self.tile_jitter = StatTile("Ağ Jitter")
        self.tile_rtt = StatTile("RTT (gidiş-dönüş)")
        for i, t in enumerate((self.tile_latency, self.tile_loss, self.tile_bitrate,
                               self.tile_buffer, self.tile_jitter, self.tile_rtt)):
            grid.addWidget(t, i // 3, i % 3)
        tl.addLayout(grid)
        vu_label = QLabel("Ses Seviyesi (dBFS)")
        vu_label.setObjectName("statTitle")
        tl.addWidget(vu_label)
        self.vu = VUMeter()
        tl.addWidget(self.vu)
        right.addWidget(tel)

        log_box = QGroupBox("Olay Günlüğü")
        ll = QVBoxLayout(log_box)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(400)
        self.log_view.setObjectName("logView")
        ll.addWidget(self.log_view)
        right.addWidget(log_box, 1)

        bottom = QHBoxLayout()
        self.chk_tray = QCheckBox("Pencere kapatılınca sistem tepsisinde çalışmaya devam et")
        self.chk_tray.setChecked(True)
        bottom.addWidget(self.chk_tray)
        bottom.addStretch(1)
        right.addLayout(bottom)
        right_w = QWidget()
        right_w.setLayout(right)
        body.addWidget(right_w, 6)

        self.setCentralWidget(central)

    def _build_sender_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        g_src = QGroupBox("Ses Kaynağı")
        gl = QVBoxLayout(g_src)
        row = QHBoxLayout()
        self.cmb_source = QComboBox()
        self.cmb_source.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_source.setMinimumContentsLength(20)
        self.cmb_source.currentIndexChanged.connect(self._update_source_hint)
        self.btn_refresh_src = QPushButton("⟳")
        self.btn_refresh_src.setToolTip("Aygıtları yeniden tara")
        self.btn_refresh_src.setFixedWidth(40)
        self.btn_refresh_src.clicked.connect(lambda: self._scan_devices(rescan=True))
        row.addWidget(self.cmb_source, 1)
        row.addWidget(self.btn_refresh_src)
        gl.addLayout(row)
        self.lbl_source_hint = QLabel("")
        self.lbl_source_hint.setObjectName("hint")
        self.lbl_source_hint.setWordWrap(True)
        gl.addWidget(self.lbl_source_hint)
        gl.addWidget(QLabel("Kalite profili"))
        self.cmb_quality = QComboBox()
        for p in ae.PROFILES:
            self.cmb_quality.addItem(p.label, p.key)
        gl.addWidget(self.cmb_quality)
        self.chk_fec = QCheckBox("Kayıp koruması (FEC) — Wi-Fi için önerilir")
        self.chk_fec.setToolTip("Her paket bir öncekinin yedeğini de taşır; tek paket kayıpları sessizce onarılır.\n"
                                "Bant genişliğini ~2 katına çıkarır, gecikmeyi artırmaz.")
        gl.addWidget(self.chk_fec)
        lay.addWidget(g_src)

        g_net = QGroupBox("Hedef Alıcı")
        nl = QVBoxLayout(g_net)
        self.lbl_disc = QLabel("Ağda bulunan alıcılar (aranıyor…)")
        self.lbl_disc.setObjectName("hint")
        nl.addWidget(self.lbl_disc)
        self.lst_receivers = QListWidget()
        self.lst_receivers.setMinimumHeight(110)
        self.lst_receivers.setWordWrap(True)
        self.lst_receivers.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lst_receivers.itemClicked.connect(self._on_receiver_clicked)
        self.lst_receivers.itemDoubleClicked.connect(lambda _: (not self._is_running()) and self._start())
        nl.addWidget(self.lst_receivers, 1)
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("IP / Ad:"))
        self.txt_host = QLineEdit()
        self.txt_host.setPlaceholderText("ör. 192.168.1.50")
        self.txt_host.textEdited.connect(lambda _: self._clear_receiver_selection())
        mrow.addWidget(self.txt_host, 1)
        mrow.addWidget(QLabel("Port:"))
        self.spn_port = QSpinBox()
        self.spn_port.setRange(1024, 65535)
        self.spn_port.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spn_port.setValue(nm.DEFAULT_AUDIO_PORT)
        mrow.addWidget(self.spn_port)
        nl.addLayout(mrow)
        lay.addWidget(g_net, 1)
        return page

    def _build_receiver_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        g_out = QGroupBox("Çıkış Aygıtı (Hoparlör / Kulaklık)")
        ol = QHBoxLayout(g_out)
        self.cmb_output = QComboBox()
        self.cmb_output.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_output.setMinimumContentsLength(20)
        self.btn_refresh_out = QPushButton("⟳")
        self.btn_refresh_out.setToolTip("Aygıtları yeniden tara")
        self.btn_refresh_out.setFixedWidth(40)
        self.btn_refresh_out.clicked.connect(lambda: self._scan_devices(rescan=True))
        ol.addWidget(self.cmb_output, 1)
        ol.addWidget(self.btn_refresh_out)
        lay.addWidget(g_out)

        g_net = QGroupBox("Ağ")
        nl = QGridLayout(g_net)
        nl.addWidget(QLabel("Cihaz adı:"), 0, 0)
        self.txt_rx_name = QLineEdit(socket.gethostname())
        nl.addWidget(self.txt_rx_name, 0, 1)
        nl.addWidget(QLabel("UDP portu:"), 1, 0)
        self.spn_rx_port = QSpinBox()
        self.spn_rx_port.setRange(1024, 65535)
        self.spn_rx_port.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spn_rx_port.setValue(nm.DEFAULT_AUDIO_PORT)
        nl.addWidget(self.spn_rx_port, 1, 1)
        ips = discovery.local_ipv4_addresses()
        self.lbl_ips = QLabel("Bu bilgisayarın IP adres(ler)i: " + (", ".join(ips) if ips else "bulunamadı"))
        self.lbl_ips.setObjectName("hint")
        self.lbl_ips.setWordWrap(True)
        self.lbl_ips.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        nl.addWidget(self.lbl_ips, 2, 0, 1, 2)
        lay.addWidget(g_net)

        g_jb = QGroupBox("Jitter Buffer")
        jl = QVBoxLayout(g_jb)
        jrow = QHBoxLayout()
        self.sld_jitter = QSlider(Qt.Orientation.Horizontal)
        self.sld_jitter.setRange(nm.JITTER_MIN_MS, nm.JITTER_MAX_MS)
        self.sld_jitter.setSingleStep(5)
        self.sld_jitter.setPageStep(10)
        self.sld_jitter.setValue(30)
        self.lbl_jitter = QLabel("30 ms")
        self.lbl_jitter.setMinimumWidth(52)
        self.sld_jitter.valueChanged.connect(self._on_jitter_changed)
        jrow.addWidget(self.sld_jitter, 1)
        jrow.addWidget(self.lbl_jitter)
        jl.addLayout(jrow)
        self.chk_adaptive = QCheckBox("Uyarlamalı (ağ durumuna göre otomatik)")
        self.chk_adaptive.setChecked(True)
        self.chk_adaptive.toggled.connect(lambda v: self._receiver and self._receiver.set_adaptive(v))
        jl.addWidget(self.chk_adaptive)
        hint = QLabel("Kablolu ağ: 10–20 ms · İyi Wi-Fi: 30–50 ms · Zayıf Wi-Fi: 60–100 ms")
        hint.setObjectName("hint")
        jl.addWidget(hint)
        lay.addWidget(g_jb)

        g_vol = QGroupBox("Ses")
        vl = QHBoxLayout(g_vol)
        self.btn_mute = QPushButton("🔊")
        self.btn_mute.setCheckable(True)
        self.btn_mute.setFixedWidth(44)
        self.btn_mute.setToolTip("Sessize al")
        self.btn_mute.toggled.connect(self._on_mute_toggled)
        self.sld_volume = QSlider(Qt.Orientation.Horizontal)
        self.sld_volume.setRange(0, 100)
        self.sld_volume.setValue(100)
        self.lbl_volume = QLabel("100%")
        self.lbl_volume.setMinimumWidth(44)
        self.sld_volume.valueChanged.connect(self._on_volume_changed)
        vl.addWidget(self.btn_mute)
        vl.addWidget(self.sld_volume, 1)
        vl.addWidget(self.lbl_volume)
        lay.addWidget(g_vol)
        lay.addStretch(1)
        return page

    def _build_tray(self) -> None:
        self.tray: Optional[QSystemTrayIcon] = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.chk_tray.setChecked(False)
            self.chk_tray.setEnabled(False)
            self.chk_tray.setToolTip("Bu masaüstü ortamında sistem tepsisi bulunamadı.")
            return
        self.tray = QSystemTrayIcon(self._icon_idle, self)
        menu = QMenu()
        self.act_show = QAction("Pencereyi göster", self)
        self.act_show.triggered.connect(self._show_window)
        self.act_toggle = QAction("Başlat", self)
        self.act_toggle.triggered.connect(self._toggle_running)
        self.act_mute = QAction("Sessize al (alıcı)", self)
        self.act_mute.setCheckable(True)
        self.act_mute.toggled.connect(self.btn_mute.setChecked)
        act_quit = QAction("Çıkış", self)
        act_quit.triggered.connect(self.quit_app)
        for a in (self.act_show, self.act_toggle, self.act_mute):
            menu.addAction(a)
        menu.addSeparator()
        menu.addAction(act_quit)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.setToolTip(APP_NAME)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    # ------------------------------------------------------------ ayarlar
    def _load_settings(self) -> None:
        s = self.settings
        mode = s.value("mode", self.MODE_SENDER, type=int)
        (self.btn_mode_receiver if mode == self.MODE_RECEIVER else self.btn_mode_sender).setChecked(True)
        idx = self.cmb_quality.findData(s.value("sender/profile", ae.DEFAULT_PROFILE_KEY, type=str))
        self.cmb_quality.setCurrentIndex(max(0, idx))
        self.chk_fec.setChecked(s.value("sender/fec", False, type=bool))
        self.txt_host.setText(s.value("sender/host", "", type=str))
        self.spn_port.setValue(s.value("sender/port", nm.DEFAULT_AUDIO_PORT, type=int))
        self._selected_rx_id = s.value("sender/rx_id", "", type=str) or None
        self.txt_rx_name.setText(s.value("receiver/name", socket.gethostname(), type=str))
        self.spn_rx_port.setValue(s.value("receiver/port", nm.DEFAULT_AUDIO_PORT, type=int))
        self.sld_jitter.setValue(s.value("receiver/jitter_ms", 30, type=int))
        self.chk_adaptive.setChecked(s.value("receiver/adaptive", True, type=bool))
        self.sld_volume.setValue(s.value("receiver/volume", 100, type=int))
        self.btn_mute.setChecked(s.value("receiver/muted", False, type=bool))
        if self.tray is not None:
            self.chk_tray.setChecked(s.value("ui/tray_on_close", True, type=bool))
        geo = s.value("ui/geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        self._on_jitter_changed(self.sld_jitter.value())
        self._on_volume_changed(self.sld_volume.value())

    def _save_settings(self) -> None:
        s = self.settings
        s.setValue("mode", self.mode_group.checkedId())
        s.setValue("sender/profile", self.cmb_quality.currentData())
        s.setValue("sender/fec", self.chk_fec.isChecked())
        s.setValue("sender/host", self.txt_host.text().strip())
        s.setValue("sender/port", self.spn_port.value())
        s.setValue("sender/rx_id", self._selected_rx_id or "")
        dev = self.cmb_source.currentData()
        if dev is not None:
            s.setValue("sender/device", dev.key)
        dev = self.cmb_output.currentData()
        if dev is not None:
            s.setValue("receiver/device", dev.key)
        s.setValue("receiver/name", self.txt_rx_name.text().strip())
        s.setValue("receiver/port", self.spn_rx_port.value())
        s.setValue("receiver/jitter_ms", self.sld_jitter.value())
        s.setValue("receiver/adaptive", self.chk_adaptive.isChecked())
        s.setValue("receiver/volume", self.sld_volume.value())
        s.setValue("receiver/muted", self.btn_mute.isChecked())
        s.setValue("ui/tray_on_close", self.chk_tray.isChecked())
        s.setValue("ui/geometry", self.saveGeometry())
        s.sync()

    # ------------------------------------------------------- aygıt tarama
    def _scan_devices(self, rescan: bool) -> None:
        if self._scanner is not None and self._scanner.isRunning():
            return
        if rescan and self._is_running():
            rescan = False  # açık akış varken PortAudio yeniden başlatılamaz
        self.btn_refresh_src.setEnabled(False)
        self.btn_refresh_out.setEnabled(False)
        self._scanner = DeviceScanner(rescan, self)
        self._scanner.done.connect(self._on_devices_scanned)
        self._scanner.start()

    def _on_devices_scanned(self, caps: list, outs: list) -> None:
        self._capture_devices = caps
        self._playback_devices = outs
        self._fill_combo(self.cmb_source, caps, "sender/device")
        self._fill_combo(self.cmb_output, outs, "receiver/device")
        if not self._is_running():
            self.btn_refresh_src.setEnabled(True)
            self.btn_refresh_out.setEnabled(True)
        log.info("Aygıtlar tarandı: %d kaynak, %d çıkış.", len(caps), len(outs))
        self._update_source_hint()

    def _fill_combo(self, combo: QComboBox, devices: list, key_setting: str) -> None:
        current = combo.currentData()
        wanted = current.key if current is not None else self.settings.value(key_setting, "", type=str)
        combo.blockSignals(True)
        combo.clear()
        sel = 0
        for i, d in enumerate(devices):
            combo.addItem(d.name, d)
            combo.setItemData(i, d.name, Qt.ItemDataRole.ToolTipRole)
            if d.key == wanted:
                sel = i
        if devices:
            combo.setCurrentIndex(sel)
        combo.blockSignals(False)

    def _update_source_hint(self) -> None:
        dev: Optional[ae.AudioDevice] = self.cmb_source.currentData()
        if dev is None:
            self.lbl_source_hint.setText("Ses kaynağı bulunamadı. ⟳ ile yeniden tarayın.")
            return
        if dev.backend == "tone":
            txt = "Sürekli bir test sinyali gönderir; ağ ve alıcı ayarlarını denemek için idealdir."
        elif dev.loopback and ae.IS_WINDOWS:
            txt = "WASAPI Loopback: seçilen hoparlörde çalan tüm sesler yakalanır (sürücü gerekmez)."
        elif dev.loopback:
            txt = "PipeWire/PulseAudio monitör kaynağı: bu çıkışta çalan tüm sistem sesleri yakalanır."
        else:
            txt = "Giriş aygıtı (mikrofon / sanal kablo / hat girişi)."
        self.lbl_source_hint.setText(txt)

    # --------------------------------------------------------------- keşif
    def _start_discovery(self) -> None:
        if self._discovery is not None:
            return
        self._discovery = discovery.DiscoveryBrowser(self)
        self._discovery.devices_changed.connect(self._on_discovered)
        self._discovery.start()

    def _stop_discovery(self) -> None:
        d = self._discovery
        self._discovery = None
        if d is not None:
            d.stop()
            d.wait(2000)

    def _on_discovered(self, devices: list) -> None:
        self._discovered = devices
        self.lst_receivers.blockSignals(True)
        self.lst_receivers.clear()
        for d in devices:
            tags = []
            if d.get("local"):
                tags.append("bu bilgisayar")
            if d.get("state") == "busy":
                tags.append("meşgul")
            if d.get("os"):
                tags.append(d["os"])
            if d.get("source") == "mDNS":
                tags.append("mDNS")
            text = f"🔈  {d['name']}\n      {d['ip']}:{d['port']}   ·   {' · '.join(t for t in tags if t)}"
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, d)
            self.lst_receivers.addItem(item)
            if d["id"] == self._selected_rx_id:
                item.setSelected(True)
                self.lst_receivers.setCurrentItem(item)
                if not self._is_running() and self.txt_host.text().strip() != d["ip"]:
                    self.txt_host.setText(d["ip"])
                    self.spn_port.setValue(d["port"])
        self.lst_receivers.blockSignals(False)
        n = len(devices)
        self.lbl_disc.setText(f"Ağda bulunan alıcılar: {n}" if n else
                              "Ağda alıcı bulunamadı — alıcıda uygulamayı 'Alıcı' modunda başlatın "
                              "veya IP adresini elle girin.")

    def _on_receiver_clicked(self, item: QListWidgetItem) -> None:
        d = item.data(Qt.ItemDataRole.UserRole)
        if not d or self._is_running():
            return
        self._selected_rx_id = d["id"]
        self.txt_host.setText(d["ip"])
        self.spn_port.setValue(d["port"])

    def _clear_receiver_selection(self) -> None:
        self._selected_rx_id = None
        self.lst_receivers.clearSelection()

    # --------------------------------------------------- mod ve çalıştırma
    def _mode(self) -> int:
        return self.mode_group.checkedId()

    def _on_mode_changed(self, mode_id: int) -> None:
        self.stack.setCurrentIndex(mode_id)
        if mode_id == self.MODE_SENDER:
            self._start_discovery()
        else:
            self._stop_discovery()
        self._reset_telemetry()
        self.act_mute.setVisible(mode_id == self.MODE_RECEIVER) if self.tray else None

    def _is_running(self) -> bool:
        return self._sender is not None or self._receiver is not None

    def _toggle_running(self) -> None:
        if self._stopping:
            return
        if self._is_running():
            self._stop()
        else:
            self._start()

    def _start(self) -> None:
        if self._is_running():
            return
        if self._mode() == self.MODE_SENDER:
            dev = self.cmb_source.currentData()
            host = self.txt_host.text().strip()
            if dev is None:
                self._warn("Lütfen bir ses kaynağı seçin.")
                return
            if not host:
                self._warn("Lütfen listeden bir alıcı seçin veya alıcının IP adresini girin.")
                return
            profile = ae.profile_by_key(self.cmb_quality.currentData())
            w = nm.SenderWorker(dev, profile, host, self.spn_port.value(), self.chk_fec.isChecked(),
                                socket.gethostname(), self)
            self._sender = w
        else:
            dev = self.cmb_output.currentData()
            if dev is None:
                self._warn("Lütfen bir çıkış aygıtı seçin.")
                return
            name = self.txt_rx_name.text().strip() or socket.gethostname()
            w = nm.ReceiverWorker(dev, self.spn_rx_port.value(), self.sld_jitter.value(),
                                  self.chk_adaptive.isChecked(), self.sld_volume.value() / 100.0,
                                  self.btn_mute.isChecked(), name, self)
            self._receiver = w
        w.telemetry.connect(self._on_telemetry)
        w.failed.connect(self._on_worker_failed)
        w.finished.connect(self._on_worker_finished)
        self._save_settings()
        w.start()
        self._set_running_ui(True)

    def _stop(self) -> None:
        w = self._sender or self._receiver
        if w is None:
            return
        self._stopping = True
        self.btn_start.setEnabled(False)
        self.btn_start.setText("Durduruluyor…")
        w.stop()

    def _on_worker_failed(self, msg: str) -> None:
        self._set_status(f"Hata: {msg}", BAD)
        if self.isVisible():
            QMessageBox.warning(self, APP_NAME, msg)
        elif self.tray is not None:
            self.tray.showMessage(APP_NAME, msg, QSystemTrayIcon.MessageIcon.Warning, 5000)

    def _on_worker_finished(self) -> None:
        w = self.sender()
        if w is self._sender:
            self._sender = None
        if w is self._receiver:
            self._receiver = None
        if w is not None:
            w.deleteLater()
        self._stopping = False
        self._set_running_ui(False)
        self._reset_telemetry(keep_status=True)

    def _set_running_ui(self, running: bool) -> None:
        self.btn_start.setEnabled(True)
        self.btn_start.setText("■  Durdur" if running else "▶  Başlat")
        self.btn_start.setProperty("running", running)
        self.btn_start.style().unpolish(self.btn_start)
        self.btn_start.style().polish(self.btn_start)
        for wdg in (self.btn_mode_sender, self.btn_mode_receiver, self.cmb_source, self.cmb_quality,
                    self.chk_fec, self.txt_host, self.spn_port, self.lst_receivers, self.cmb_output,
                    self.txt_rx_name, self.spn_rx_port, self.btn_refresh_src, self.btn_refresh_out):
            wdg.setEnabled(not running)
        icon = self._icon_active if running else self._icon_idle
        self.setWindowIcon(icon)
        if self.tray is not None:
            self.tray.setIcon(icon)
            self.act_toggle.setText("Durdur" if running else "Başlat")
            if not running:
                self.tray.setToolTip(APP_NAME)
        if running:
            self._set_status("Başlatılıyor…", WARN)

    # -------------------------------------------------- canlı kontroller
    def _on_jitter_changed(self, v: int) -> None:
        self.lbl_jitter.setText(f"{v} ms")
        if self._receiver is not None:
            self._receiver.set_jitter_ms(v)

    def _on_volume_changed(self, v: int) -> None:
        self.lbl_volume.setText(f"{v}%")
        if self._receiver is not None:
            self._receiver.set_volume(v / 100.0)

    def _on_mute_toggled(self, muted: bool) -> None:
        self.btn_mute.setText("🔇" if muted else "🔊")
        self.btn_mute.setToolTip("Sesi aç" if muted else "Sessize al")
        if self.tray is not None and self.act_mute.isChecked() != muted:
            self.act_mute.setChecked(muted)
        if self._receiver is not None:
            self._receiver.set_muted(muted)

    # -------------------------------------------------------- telemetri
    def _set_status(self, text: str, color: str) -> None:
        self.status_label.setText(text)
        self.status_dot.setStyleSheet(f"color: {color};")

    def _reset_telemetry(self, keep_status: bool = False) -> None:
        for t in (self.tile_latency, self.tile_loss, self.tile_bitrate, self.tile_buffer,
                  self.tile_jitter, self.tile_rtt):
            t.set("—")
        self.vu.reset()
        self.detail_label.setText("")
        if not keep_status or "Hata" not in self.status_label.text():
            self._set_status("Hazır", MUTED)

    def _on_telemetry(self, d: dict) -> None:
        if self.sender() is not (self._sender or self._receiver):
            return
        state = d.get("state", "")
        color = {"streaming": GOOD, "playing": GOOD, "buffering": WARN, "connected": WARN,
                 "idle_audio": WARN, "no_receiver": WARN, "waiting": WARN,
                 "listening": ACCENT}.get(state, MUTED)
        if state == "stopped":
            return
        self._set_status(d.get("status_text", ""), color)

        lat = d.get("latency_ms")
        self.tile_latency.set(_fmt_ms(lat), None if lat is None else (GOOD if lat < 60 else WARN if lat < 120 else BAD))
        loss = d.get("loss_pct")
        fec = d.get("fec_recovered", 0) or 0
        self.tile_loss.set("—" if loss is None else f"{loss:.2f} %",
                           None if loss is None else (GOOD if loss < 0.5 else WARN if loss < 3 else BAD),
                           f"FEC kurtarılan: {fec}" if fec else "")
        kbps = d.get("kbps") or 0.0
        sub = f"{d.get('pps', 0):.0f} paket/sn" if d.get("role") == "sender" else ""
        self.tile_bitrate.set(f"{kbps / 1000:.2f} Mbps" if kbps >= 1000 else f"{kbps:.0f} kbps", None, sub)
        buf, tgt = d.get("buffer_ms"), d.get("target_ms")
        und = d.get("underruns", 0) or 0
        self.tile_buffer.set(_fmt_ms(buf), None, (f"hedef {tgt:.0f} ms" if tgt else "")
                             + (f" · boşalma: {und}" if und else ""))
        jit = d.get("jitter_ms")
        self.tile_jitter.set(_fmt_ms(jit), None if jit is None else (GOOD if jit < 5 else WARN if jit < 20 else BAD))
        self.tile_rtt.set(_fmt_ms(d.get("rtt_ms")))
        self.vu.set_peaks(d.get("peaks", (0.0, 0.0)))

        if d.get("role") == "sender":
            who = d.get("receiver_name") or "?"
            detail = f"Hedef: {d.get('target')} ({who})  ·  {d.get('format', '')}\nYakalama: {d.get('capture', '')}"
            if d.get("drops"):
                detail += f"  ·  gönderilemeyen paket: {d['drops']}"
        else:
            src = d.get("source", "—")
            name = d.get("sender_name")
            detail = f"Kaynak: {src}" + (f" ({name})" if name else "")
            if d.get("format"):
                detail += f"  ·  {d['format']}"
            if d.get("out_latency_ms") is not None:
                detail += f"\nÇıkış aygıtı gecikmesi: {d['out_latency_ms']:.1f} ms"
                if abs(d.get("drift_ppm", 0)) > 1:
                    detail += f"  ·  saat kayması düzeltmesi: {d['drift_ppm']:+.0f} ppm"
        self.detail_label.setText(detail)

        now = time.monotonic()
        if self.tray is not None and now - self._last_tooltip > 1.0:
            self._last_tooltip = now
            tip = f"{APP_NAME} — {d.get('status_text', '')}"
            if lat is not None:
                tip += f"\nGecikme: {lat:.0f} ms"
            self.tray.setToolTip(tip)

    def _append_log(self, text: str, level: int) -> None:
        color = BAD if level >= logging.ERROR else WARN if level >= logging.WARNING else None
        if color:
            safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self.log_view.appendHtml(f'<span style="color:{color}">{safe}</span>')
        else:
            self.log_view.appendPlainText(text)

    def _warn(self, msg: str) -> None:
        QMessageBox.information(self, APP_NAME, msg)

    # ------------------------------------------------------ tepsi ve çıkış
    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._show_window()

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if not self._really_quit and self.tray is not None and self.chk_tray.isChecked():
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(APP_NAME, "Uygulama sistem tepsisinde çalışmaya devam ediyor.",
                                      QSystemTrayIcon.MessageIcon.Information, 3000)
            return
        self._shutdown()
        event.accept()
        QApplication.instance().quit()

    def quit_app(self) -> None:
        self._really_quit = True
        self.close()

    def _shutdown(self) -> None:
        self._save_settings()
        for w in (self._sender, self._receiver):
            if w is not None:
                w.stop()
                w.wait(3000)
        self._sender = self._receiver = None
        self._stop_discovery()
        if self._scanner is not None:
            self._scanner.wait(3000)
        if self.tray is not None:
            self.tray.hide()


# --------------------------------------------------------------------------- #
# Tema
# --------------------------------------------------------------------------- #
STYLESHEET = f"""
QWidget {{ background: #14171f; color: #e6e9ef; font-size: 10pt; }}
QMainWindow {{ background: #14171f; }}
QLabel#appTitle {{ font-size: 18pt; font-weight: 700; color: #ffffff; }}
QLabel#appSubtitle, QLabel#hint, QLabel#statSub, QLabel#detailLabel {{ color: {MUTED}; }}
QLabel#hint {{ font-size: 9pt; }}
QLabel#statusLabel {{ font-size: 12pt; font-weight: 600; }}
QLabel#statusDot {{ font-size: 14pt; color: {MUTED}; }}
QGroupBox {{ border: 1px solid #262b38; border-radius: 10px; margin-top: 14px; padding: 12px 10px 10px 10px;
            background: #191d27; font-weight: 600; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: #aeb6c7; }}
QGroupBox QLabel, QGroupBox QCheckBox {{ background: transparent; font-weight: 400; }}
QFrame#statTile {{ background: #11141b; border: 1px solid #242938; border-radius: 9px; }}
QFrame#statTile QLabel {{ background: transparent; }}
QLabel#statTitle {{ color: {MUTED}; font-size: 8.5pt; background: transparent; }}
QLabel#statValue {{ font-size: 15pt; font-weight: 700; }}
QPushButton {{ background: #232838; border: 1px solid #2f3547; border-radius: 8px; padding: 7px 12px; }}
QPushButton:hover {{ background: #2a3044; }}
QPushButton:disabled {{ color: #5d6475; background: #1b1f2a; }}
QPushButton#modeButton {{ padding: 9px 16px; font-weight: 600; }}
QPushButton#modeButton:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QPushButton#modeButton:checked:disabled {{ background: #34508f; color: #dfe6ff; }}
QPushButton#startButton {{ background: {GOOD}; color: #08130d; font-size: 12pt; font-weight: 700; border: none; }}
QPushButton#startButton:hover {{ background: #52dca0; }}
QPushButton#startButton[running="true"] {{ background: {BAD}; color: white; }}
QPushButton#startButton:disabled {{ background: #3a3f4d; color: #9aa1b2; }}
QComboBox, QLineEdit, QSpinBox {{ background: #11141b; border: 1px solid #2c3243; border-radius: 7px;
            padding: 6px 8px; selection-background-color: {ACCENT}; }}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {{ color: #6b7284; }}
QComboBox QAbstractItemView {{ background: #11141b; border: 1px solid #2c3243; selection-background-color: {ACCENT}; }}
QListWidget {{ background: #11141b; border: 1px solid #2c3243; border-radius: 8px; padding: 4px; }}
QListWidget::item {{ padding: 6px; border-radius: 6px; }}
QListWidget::item:selected {{ background: #2b4a8f; color: white; }}
QPlainTextEdit#logView {{ background: #0e1117; border: 1px solid #232838; border-radius: 8px;
            font-family: Consolas, "DejaVu Sans Mono", monospace; font-size: 8.5pt; color: #b8c0d0; }}
QSlider::groove:horizontal {{ height: 6px; background: #2a2f3e; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: white; width: 16px; margin: -6px 0; border-radius: 8px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; }}
QToolTip {{ background: #232838; color: #e6e9ef; border: 1px solid #3a4157; }}
QMenu {{ background: #1b1f2a; border: 1px solid #2c3243; }}
QMenu::item:selected {{ background: {ACCENT}; }}
"""
