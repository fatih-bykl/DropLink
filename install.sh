#!/usr/bin/env bash
# DropLink — genel Linux kurulum betiği (Ubuntu, Debian, Mint, Fedora, openSUSE, Arch, CachyOS…)
#
# Uygulamayı kullanıcı dizinine kurar (root gerekmez; yalnızca eksik sistem paketleri için sudo istenir):
#   ~/.local/share/droplink/      uygulama + Python sanal ortamı
#   ~/.local/bin/droplink         terminal komutu
#   Uygulama menüsü + masaüstü kısayolu + simge
#
# Kullanım:   ./install.sh          (kurar veya günceller)
# Kaldırma:   ~/.local/share/droplink/uninstall.sh
#
# Arch / CachyOS'ta sisteme pacman paketi olarak kurmak isterseniz: ./install-cachyos.sh
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
APP_DIR="$DATA_HOME/droplink"
BIN_DIR="$HOME/.local/bin"
DESKTOP_DIR="$DATA_HOME/applications"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"

say() { printf '==> %s\n' "$*"; }
die() { printf 'HATA: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || die "Lütfen root olarak değil, normal kullanıcı olarak çalıştırın."
[ -f "$SRC/main.py" ] || die "main.py bulunamadı. Betiği DropLink klasörünün içinden çalıştırın."

# --------------------------------------------------------------------------- #
# 1) Sistem paketleri: Python 3.10+, venv, PortAudio, libpulse
# --------------------------------------------------------------------------- #
need_pkgs() {
  local missing=0
  command -v python3 >/dev/null 2>&1 || missing=1
  python3 -c 'import venv, ensurepip' >/dev/null 2>&1 || missing=1
  ldconfig -p 2>/dev/null | grep -q 'libportaudio\.so' || missing=1
  ldconfig -p 2>/dev/null | grep -q 'libpulse\.so' || missing=1
  return $missing
}

if ! need_pkgs; then
  say "Gerekli sistem paketleri kuruluyor (sudo şifresi istenebilir)…"
  if command -v apt-get >/dev/null 2>&1; then
    sudo apt-get update
    sudo apt-get install -y python3 python3-venv python3-pip libportaudio2 libpulse0
  elif command -v dnf >/dev/null 2>&1; then
    sudo dnf install -y python3 portaudio pulseaudio-libs
  elif command -v pacman >/dev/null 2>&1; then
    sudo pacman -S --needed --noconfirm python portaudio libpulse
  elif command -v zypper >/dev/null 2>&1; then
    sudo zypper --non-interactive install python3 portaudio libpulse0
  else
    say "Paket yöneticiniz tanınmadı. Şunları kendiniz kurun: python3 (3.10+), python3-venv, portaudio, libpulse"
  fi
fi

command -v python3 >/dev/null 2>&1 || die "python3 bulunamadı."
python3 - <<'EOF' || die "Python 3.10 veya üstü gerekli."
import sys
sys.exit(0 if sys.version_info >= (3, 10) else 1)
EOF

if command -v pactl >/dev/null 2>&1; then
  pactl info >/dev/null 2>&1 || say "Uyarı: 'pactl info' çalışmadı. PipeWire kullanıyorsanız 'pipewire-pulse' kurulu olmalı."
else
  say "Uyarı: 'pactl' yok. PipeWire sistemlerinde 'pipewire-pulse' paketinin kurulu olduğundan emin olun."
fi

# --------------------------------------------------------------------------- #
# 2) Uygulama dosyaları + sanal ortam
# --------------------------------------------------------------------------- #
say "Uygulama kuruluyor: $APP_DIR"
mkdir -p "$APP_DIR"
install -m644 "$SRC"/*.py "$SRC/requirements.txt" "$APP_DIR/"
[ -f "$SRC/LICENSE" ] && install -m644 "$SRC/LICENSE" "$APP_DIR/"
[ -f "$SRC/README.md" ] && install -m644 "$SRC/README.md" "$APP_DIR/"

if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/.venv"
fi
say "Python bağımlılıkları yükleniyor (ilk kurulumda birkaç dakika sürebilir)…"
"$APP_DIR/.venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
"$APP_DIR/.venv/bin/python" -m pip install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"

# --------------------------------------------------------------------------- #
# 3) Komut, menü girdisi, simge, masaüstü kısayolu
# --------------------------------------------------------------------------- #
mkdir -p "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR"
cat > "$BIN_DIR/droplink" <<EOF
#!/bin/sh
exec "$APP_DIR/.venv/bin/python" "$APP_DIR/main.py" "\$@"
EOF
chmod 755 "$BIN_DIR/droplink"

install -m644 "$SRC/packaging/linux/droplink.svg" "$ICON_DIR/droplink.svg"
sed "s|^Exec=.*|Exec=$BIN_DIR/droplink|" "$SRC/packaging/linux/droplink.desktop" > "$DESKTOP_DIR/droplink.desktop"
chmod 644 "$DESKTOP_DIR/droplink.desktop"

DESKTOP_FOLDER="$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")"
if [ -d "$DESKTOP_FOLDER" ]; then
  install -m755 "$DESKTOP_DIR/droplink.desktop" "$DESKTOP_FOLDER/droplink.desktop"
  command -v gio >/dev/null 2>&1 && gio set "$DESKTOP_FOLDER/droplink.desktop" metadata::trusted true 2>/dev/null || true
fi

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$DESKTOP_DIR" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q "$DATA_HOME/icons/hicolor" >/dev/null 2>&1 || true

# --------------------------------------------------------------------------- #
# 4) Kaldırma betiği
# --------------------------------------------------------------------------- #
cat > "$APP_DIR/uninstall.sh" <<EOF
#!/bin/sh
# DropLink kaldırma (ayarlar ~/.config/DropLink/ altında kalır)
rm -f "$BIN_DIR/droplink" "$DESKTOP_DIR/droplink.desktop" "$ICON_DIR/droplink.svg" "$DESKTOP_FOLDER/droplink.desktop"
rm -rf "$APP_DIR"
echo "DropLink kaldırıldı."
EOF
chmod 755 "$APP_DIR/uninstall.sh"

# --------------------------------------------------------------------------- #
# 5) Güvenlik duvarı (isteğe bağlı)
# --------------------------------------------------------------------------- #
if command -v ufw >/dev/null 2>&1 && systemctl is-active --quiet ufw 2>/dev/null; then
  read -r -p "==> ufw açık. Yerel ağdan ses alabilmek için UDP 50500/50555 portlarına izin verilsin mi? [E/h] " ans
  case "${ans:-E}" in
    [EeYy]*) sudo ufw allow from 192.168.0.0/16 to any port 50500,50555 proto udp ;;
    *) say "Atlandı. Daha sonra: sudo ufw allow from 192.168.0.0/16 to any port 50500,50555 proto udp" ;;
  esac
elif command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
  read -r -p "==> firewalld açık. UDP 50500/50555 portlarına izin verilsin mi? [E/h] " ans
  case "${ans:-E}" in
    [EeYy]*) sudo firewall-cmd --permanent --add-port=50500/udp --add-port=50555/udp && sudo firewall-cmd --reload ;;
    *) say "Atlandı. Daha sonra: sudo firewall-cmd --permanent --add-port=50500/udp --add-port=50555/udp && sudo firewall-cmd --reload" ;;
  esac
fi

echo
say "Kurulum tamamlandı. Uygulama menüsünden 'DropLink' ile veya terminalden 'droplink' ile başlatın."
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say "Not: $BIN_DIR PATH'te değil; terminal komutu için oturumu yeniden açın veya PATH'e ekleyin." ;;
esac
say "Kaldırmak için: $APP_DIR/uninstall.sh"
