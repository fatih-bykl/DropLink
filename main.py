"""
main.py — DropLink giriş noktası.

Kullanım:
    python main.py                 # normal başlat
    python main.py --minimized     # doğrudan sistem tepsisinde başlat
    python main.py --mode receiver --autostart   # alıcı modunda açılıp hemen dinlemeye başla
    python main.py --debug         # ayrıntılı günlük
"""
from __future__ import annotations

import argparse
import logging
import os
import signal
import sys

# Modüllerin, uygulama hangi dizinden çalıştırılırsa çalıştırılsın bulunabilmesi için
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _windows_setup() -> None:
    import ctypes

    try:  # Görev çubuğunda Python yerine uygulama simgesi görünsün
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("DropLink.App.1")
    except Exception:
        pass
    try:  # Ses iş parçacıklarının zamanlaması için süreci 'normalin üstü' önceliğe al
        ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(),
                                                ABOVE_NORMAL_PRIORITY_CLASS)
    except Exception:
        pass
    try:  # 1 ms zamanlayıcı çözünürlüğü (sleep/timeout hassasiyeti)
        ctypes.windll.winmm.timeBeginPeriod(1)
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description="DropLink — LAN üzerinden düşük gecikmeli sistem sesi aktarımı")
    parser.add_argument("--minimized", action="store_true", help="Sistem tepsisinde gizli başlat")
    parser.add_argument("--mode", choices=("sender", "receiver"), help="Açılış modu")
    parser.add_argument("--autostart", action="store_true", help="Açılışta aktarımı/dinlemeyi otomatik başlat")
    parser.add_argument("--debug", action="store_true", help="Ayrıntılı günlük")
    args, qt_args = parser.parse_known_args()

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S")

    if sys.platform.startswith("win"):
        _windows_setup()

    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("DropLink")
    app.setOrganizationName("DropLink")
    app.setDesktopFileName("droplink")
    app.setStyle("Fusion")
    app.setQuitOnLastWindowClosed(False)

    from ui_main import STYLESHEET, LogBridge, MainWindow, QtLogHandler

    bridge = LogBridge()
    logging.getLogger("droplink").addHandler(QtLogHandler(bridge))
    app.setStyleSheet(STYLESHEET)

    win = MainWindow(bridge)
    if args.mode:
        btn = win.btn_mode_receiver if args.mode == "receiver" else win.btn_mode_sender
        btn.click()
    if args.minimized and QSystemTrayIcon.isSystemTrayAvailable():
        pass  # pencere gizli kalır, tepsi simgesinden açılır
    else:
        win.show()
    if args.autostart:
        # aygıt taraması bitince başlat
        def _try_start(attempt: int = 0) -> None:
            has_dev = (win.cmb_source.count() if win._mode() == win.MODE_SENDER else win.cmb_output.count()) > 0
            if has_dev:
                win._start()
            elif attempt < 50:
                QTimer.singleShot(100, lambda: _try_start(attempt + 1))
        QTimer.singleShot(200, _try_start)

    # Ctrl+C ile temiz kapanış (Qt olay döngüsü sırasında Python sinyalleri işlensin)
    signal.signal(signal.SIGINT, lambda *_: win.quit_app())
    heartbeat = QTimer()
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start(250)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
