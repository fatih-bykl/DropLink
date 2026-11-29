"""
make_icon.py — Uygulamanın koddaki simgesinden (ui_main.make_app_icon) Windows .ico dosyası üretir.

Kullanım:  python packaging/make_icon.py packaging/droplink.ico
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QSize
from PyQt6.QtGui import QGuiApplication


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "droplink.ico"
    app = QGuiApplication([sys.argv[0]])  # QPixmap için gerekli
    from ui_main import make_app_icon

    # En büyük boyutu kaydet; Qt'nin ICO eklentisi tek görüntü yazar, Windows küçültür.
    pm = make_app_icon().pixmap(QSize(256, 256))
    if not pm.save(out, "ICO"):
        print(f"ICO yazılamadı: {out}", file=sys.stderr)
        return 1
    print(f"Simge yazıldı: {out}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
