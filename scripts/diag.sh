#!/bin/bash
set -euo pipefail
ROOT="$PWD/root"
mkdir -p "$ROOT"
tar --zstd -xpf rootfs.tar.zst -C "$ROOT"
cp /etc/resolv.conf "$ROOT/etc/resolv.conf"
mount -t proc proc "$ROOT/proc"
mount --rbind /sys "$ROOT/sys"
mount --rbind /dev "$ROOT/dev"
install -m 0755 scripts/test_pam.py "$ROOT/tmp/test_pam.py"
install -m 0755 scripts/test_yami_askpass.py "$ROOT/tmp/test_yami_askpass.py"
PASS='Moth Test 123!@#'
printf 'user:%s\n' "$PASS" | chroot "$ROOT" /usr/sbin/chpasswd
echo "chpasswd rc=$?"
echo "shadow entry prefix: $(grep '^user:' "$ROOT/etc/shadow" | cut -d: -f1-2 | cut -c1-30)"
rm -f "$ROOT/etc/sudoers.d/moth-live"
echo "=== groups for user ==="
chroot "$ROOT" id user
install -d -o 1000 -g 1000 -m 0700 "$ROOT/home/user/.local/state/yami/pam"
printf '# yami lock: password check only\nauth required pam_unix.so\n' > "$ROOT/home/user/.local/state/yami/pam/yami-lock"
chown 1000:1000 "$ROOT/home/user/.local/state/yami/pam/yami-lock"
chmod 600 "$ROOT/home/user/.local/state/yami/pam/yami-lock"
install -d -o 1000 -g 1000 -m 0700 "$ROOT/tmp/yami-runtime"
runuser_chroot() { chroot --userspec=1000:1000 --groups=27,100,1000 "$ROOT" env -i HOME=/home/user USER=user LOGNAME=user PATH=/home/user/.local/bin:/usr/local/bin:/usr/bin:/bin XDG_RUNTIME_DIR=/tmp/yami-runtime "$@"; }
echo "=== PAM yami-lock confdir, correct password ==="
runuser_chroot /usr/bin/python3 /tmp/test_pam.py yami-lock "$PASS" /home/user/.local/state/yami/pam || true
echo "=== PAM yami-lock confdir, wrong password ==="
runuser_chroot /usr/bin/python3 /tmp/test_pam.py yami-lock "definitely-wrong" /home/user/.local/state/yami/pam || true
echo "=== PAM login, correct password ==="
runuser_chroot /usr/bin/python3 /tmp/test_pam.py login "$PASS" || true
echo "=== PAM sudo, correct password ==="
runuser_chroot /usr/bin/python3 /tmp/test_pam.py sudo "$PASS" || true
cat > "$ROOT/tmp/yami-runtime/ask.sh" <<'EOS'
#!/bin/sh
{
echo "called: ruid=$(id -ru) euid=$(id -u) ppid=$PPID"
ppid=$PPID
i=1
while [ "$i" -le 8 ]; do
  [ -r "/proc/$ppid/comm" ] || break
  comm=$(cat "/proc/$ppid/comm" 2>/dev/null || true)
  exe=$(readlink "/proc/$ppid/exe" 2>/dev/null || true)
  echo "anc$i pid=$ppid comm=$comm exe=$exe"
  [ "$ppid" -gt 1 ] 2>/dev/null || break
  ppid=$(awk '{print $4}' "/proc/$ppid/stat" 2>/dev/null) || break
  i=$((i+1))
done
} >>/tmp/yami-runtime/askpass.log 2>&1
printf '%s\n' 'Moth Test 123!@#'
EOS
chown 1000:1000 "$ROOT/tmp/yami-runtime/ask.sh"
chmod 0700 "$ROOT/tmp/yami-runtime/ask.sh"
echo "=== sudo -k -A true with askpass helper ==="
runuser_chroot bash -c 'SUDO_ASKPASS=/tmp/yami-runtime/ask.sh sudo -k -A true; echo "sudo -A rc=$?"; sudo -k -n true; echo "sudo -n rc=$?"' || true
echo "=== askpass log ==="
cat "$ROOT/tmp/yami-runtime/askpass.log" || true
echo "=== sudo -A with wrong password ==="
cat > "$ROOT/tmp/yami-runtime/wrong.sh" <<'EOS'
#!/bin/sh
echo definitely-wrong
EOS
chmod 0755 "$ROOT/tmp/yami-runtime/wrong.sh"
runuser_chroot bash -c 'SUDO_ASKPASS=/tmp/yami-runtime/wrong.sh sudo -k -A true; echo "sudo wrong rc=$?"' || true


echo "=== Yami askpass same_user replica ==="
runuser_chroot /usr/bin/python3 /tmp/test_yami_askpass.py || true

