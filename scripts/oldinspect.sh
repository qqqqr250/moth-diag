#!/bin/bash
set -euo pipefail
R=/tmp/old
rm -rf "$R"; mkdir -p "$R"
tar --zstd -xf oldroot.tar.zst -C "$R"
chroot "$R" /bin/bash -c '
echo "=== packages ==="
dpkg-query -W -f="PKG ${Package} ${Version} ${Status}\n" olddeb-base olddeb-desktop olddeb-browser olddeb-repo olddeb-fetch moth-base 2>&1 || true
for p in olddeb-base olddeb-desktop olddeb-browser olddeb-repo olddeb-fetch; do
  echo "--- $p conffiles"
  dpkg-query -W -f="\${Conffiles}\n" "$p" 2>&1 || true
  echo "--- $p files (non-doc)"
  dpkg-query -L "$p" 2>&1 | grep -v "^/usr/share/doc" | head -n 80 || true
done
echo "=== olddeb dirs ==="
find /usr/lib/olddeb /usr/share/olddeb /usr/share/doc/olddeb -maxdepth 4 2>/dev/null || true
echo "=== etc olddeb ==="
find /etc/olddeb -maxdepth 2 -ls 2>/dev/null || true
echo "=== os-release ==="
ls -l /etc/os-release /usr/lib/os-release 2>&1; head -n 12 /etc/os-release
echo "=== firewall.nft ==="
md5sum /etc/olddeb/firewall.nft /usr/share/moth/firewall.nft 2>&1 || true
head -n 8 /etc/olddeb/firewall.nft 2>/dev/null || true
'
