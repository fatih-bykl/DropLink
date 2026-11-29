#!/usr/bin/env bash
# DropLink — CachyOS / Arch Linux kurulum betiği
#
# Depodaki kaynak koddan bir pacman paketi üretir ve sisteme kurar.
# Kurulumdan sonra uygulama menüsünde "DropLink" olarak görünür, terminalden `droplink` ile açılır.
# Güncellemek için: git pull && ./install-cachyos.sh
# Kaldırmak için:   sudo pacman -R droplink
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v makepkg >/dev/null 2>&1 || ! command -v pacman >/dev/null 2>&1; then
  echo "Bu betik yalnızca Arch tabanlı dağıtımlarda (CachyOS, Arch, EndeavourOS, Manjaro) çalışır." >&2
  exit 1
fi
if [ "$(id -u)" -eq 0 ]; then
  echo "Lütfen root olarak değil, normal kullanıcı olarak çalıştırın (gerektiğinde sudo şifresi istenir)." >&2
  exit 1
fi

WORK="$(mktemp -d -t droplink-build.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT

cp "$REPO/packaging/arch/PKGBUILD" "$REPO/packaging/arch/droplink.install" "$WORK/"
cd "$WORK"

echo "==> DropLink paketi hazırlanıyor (kaynak: $REPO)"
# -s: eksik bağımlılıkları pacman ile kur, -i: üretilen paketi kur, -f: aynı sürüm olsa da yeniden üret
DROPLINK_SRC="$REPO" makepkg -sif --noconfirm --needed

if command -v ufw >/dev/null 2>&1 && systemctl is-active --quiet ufw 2>/dev/null; then
  echo
  read -r -p "==> ufw açık. Yerel ağdan ses alabilmek için UDP 50500/50555 portlarına izin verilsin mi? [E/h] " ans
  case "${ans:-E}" in
    [EeYy]*) sudo ufw allow from 192.168.0.0/16 to any port 50500,50555 proto udp ;;
    *) echo "    Atlandı. Daha sonra: sudo ufw allow from 192.168.0.0/16 to any port 50500,50555 proto udp" ;;
  esac
fi

echo
echo "==> Kurulum tamamlandı. Uygulama menüsünden 'DropLink' ile veya terminalden 'droplink' ile başlatın."
