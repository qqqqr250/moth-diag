#!/bin/bash
set -x
R=/tmp/r
id
cp /etc/resolv.conf "$R/etc/resolv.conf" 2>/dev/null || true
mount --bind /proc "$R/proc" 2>/dev/null || true
chroot "$R" /bin/bash -c '
dpkg-query -W coreutils dpkg
echo "=== install -d test as root ==="
rm -rf /home/user/.kodi
mkdir -p /home/user/.kodi/media
install -d /home/user/.kodi /home/user/.kodi/temp /home/user/.kodi/userdata /home/user/.kodi/addons /home/user/.kodi/media
echo "root rc=$?"
ls -la /home/user/.kodi
echo "=== install -d test as uid 1000 ==="
rm -rf /home/user/.kodi
mkdir -p /home/user/.kodi/media
chown -R 1000:1000 /home/user
chroot --userspec=1000:1000 / /bin/sh -c "install -d /home/user/.kodi /home/user/.kodi/temp /home/user/.kodi/userdata /home/user/.kodi/addons /home/user/.kodi/media; echo user rc=\$?"
ls -la /home/user/.kodi
echo "=== install -d single nested test ==="
rm -rf /tmp/it; mkdir -p /tmp/it
install -d /tmp/it/a /tmp/it/a/b /tmp/it/a/c
echo "single rc=$?"; find /tmp/it
echo "=== mkdir -p test as uid 1000 ==="
rm -rf /home/user/.kodi
mkdir -p /home/user/.kodi/media
chown -R 1000:1000 /home/user
chroot --userspec=1000:1000 / /bin/sh -c "mkdir -p /home/user/.kodi/temp /home/user/.kodi/userdata /home/user/.kodi/addons /home/user/.kodi/media; echo mkdir rc=\$?"
ls -la /home/user/.kodi
echo "=== helper rm_conffile ==="
sed -n "/^prepare_rm_conffile()/,/^}/p;/^commit_rm_conffile()/,/^}/p;/^abort_rm_conffile()/,/^}/p" /usr/bin/dpkg-maintscript-helper
'
