#!/usr/bin/env python3
"""OldDeb 12.5.0 -> MOTH OS 13.0.8 in-place apt upgrade verification.

1. Boot the published v12.5.0 amd64 desktop ISO, install it to disk (BIOS),
   boot the installed OldDeb system and record its 12.x state.
2. Enable the legacy 12.x apt source (if not already present), seed the 12.x
   state markers (firewall ruleset, allowed list, desktop, installed), then run
   the documented `sudo apt update && sudo apt full-upgrade`.
3. Verify the upgrade reached 13.0.8, all transitional olddeb-* packages are
   present, state migrated to /etc/moth, old apt/keyring/profile/xinit files
   were cleaned up, the signed repository key still verifies, and the
   amd64-only moth-tv package is available.
4. Reboot the upgraded disk and verify MOTH OS 13 boots and auto-starts the
   Openbox + deshell desktop; capture screenshots.
"""
import base64
import json
import os
import re
import socket
import subprocess
import sys
import time

import pexpect
from PIL import Image

PASSWORD = "MothPass123"
LIVE_PASSWORD = "live"
USER_PROMPT = r"user@[^\r\n]*\$ "


def start_vm(extra, tag):
    for f in ["qmp.sock", "serial.sock"]:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
    cmd = [
        "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "4096",
        "-display", "none", "-vga", "std",
        "-serial", "unix:serial.sock,server=on,wait=off",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ] + extra
    print(f"starting VM ({tag})", flush=True)
    err = open(f"qemu-{tag}.log", "w")
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=err, stderr=subprocess.STDOUT)
    return p, err


def stop_vm(p, err):
    try:
        p.wait(timeout=10)
    except Exception:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    err.close()


def serial_connect(filename, timeout=240):
    logf = open(filename, "w", encoding="utf-8", errors="replace")
    child = pexpect.spawn(
        "socat", ["UNIX-CONNECT:serial.sock", "STDIO"],
        encoding="utf-8", codec_errors="replace", timeout=timeout, echo=False,
    )
    child.logfile_read = logf
    return child, logf


def login(child, password, timeout=300):
    child.sendline("")
    child.expect([r"login:"], timeout=timeout)
    child.sendline("user")
    child.expect([r"[Pp]assword:"], timeout=30)
    child.sendline(password)
    child.expect([USER_PROMPT, r"# "], timeout=60)


def upload(child, body):
    b64 = base64.b64encode(body.encode()).decode()
    child.sendline("rm -f /tmp/diag.b64")
    child.expect([USER_PROMPT, r"# "], timeout=20)
    for i in range(0, len(b64), 480):
        chunk = b64[i:i + 480]
        child.sendline(f"echo {chunk} >> /tmp/diag.b64")
        child.expect([USER_PROMPT, r"# "], timeout=30)
    child.sendline("base64 -d /tmp/diag.b64 > /tmp/diag.sh && echo UPLOADED")
    child.expect("UPLOADED", timeout=30)
    child.expect([USER_PROMPT, r"# "], timeout=20)


def run_root_script(child, body, timeout=240):
    upload(child, body)
    child.sendline(f"echo {PASSWORD} | sudo -S -p '' bash /tmp/diag.sh; echo __END_$?__")
    child.expect(r"__END_(\d+)__", timeout=timeout)
    rc = int(child.match.group(1))
    child.expect([USER_PROMPT, r"# "], timeout=30)
    print("script rc:", rc, flush=True)
    return rc


def qmp_shot(name):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(15)
    s.connect("qmp.sock")
    f = s.makefile("rwb")
    f.readline()

    def cmd(execute, arguments=None):
        msg = {"execute": execute}
        if arguments is not None:
            msg["arguments"] = arguments
        f.write((json.dumps(msg) + "\n").encode())
        f.flush()
        while True:
            line = f.readline()
            if not line:
                raise EOFError("qmp closed")
            obj = json.loads(line)
            if "return" in obj or "error" in obj:
                return obj

    cmd("qmp_capabilities")
    r = cmd("screendump", {"filename": f"/tmp/{name}.ppm"})
    s.close()
    time.sleep(0.4)
    img = Image.open(f"/tmp/{name}.ppm").convert("RGB")
    img.save(f"{name}.png")
    colors = img.getcolors(maxcolors=2_000_000)
    return img.size, len(colors) if colors else -1, r


def parse_kv(text, pkg_prefix=None):
    kv = {}
    pkgs = {}
    for raw in text.split("\n"):
        line = raw.strip().replace("\r", "")
        m = re.match(r"^(?:(OLD_|NEW_|REBOOT_))?PKG (\S+) (.*)$", line)
        if m:
            if pkg_prefix is None or (m.group(1) or "") == pkg_prefix:
                pkgs[m.group(2)] = m.group(3)
            continue
        m = re.match(r"^([A-Z][A-Z0-9_]+)=(.*)$", line)
        if m:
            kv[m.group(1)] = m.group(2)
    return kv, pkgs


OLD_CHECKS = r"""
set +e
echo "OLD_OS_RELEASE=$(grep '^PRETTY_NAME=' /etc/os-release)"
echo "OLD_ARCH=$(dpkg --print-architecture)"
for p in olddeb-base olddeb-desktop olddeb-browser olddeb-repo olddeb-fetch moth-base; do
  printf 'OLD_PKG %s %s\n' "$p" "$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>&1 | head -n1)"
done
echo "OLD_OLDEB_DIR=$(test -d /etc/olddeb && echo present || echo absent)"
echo "OLD_DESKTOP_FILE=$(test -e /etc/olddeb/desktop && echo present || echo absent)"
echo "OLD_INSTALLED=$(test -e /etc/olddeb/installed && echo present || echo absent)"
echo "OLD_NFT_FIRST=$(head -n 1 /etc/olddeb/firewall.nft 2>/dev/null)"
echo "OLD_OLDEB_LIST=$(cat /etc/apt/sources.list.d/olddeb.list 2>/dev/null)"
echo "OLD_MOTH_LIST=$(test -e /etc/apt/sources.list.d/moth.list && echo present || echo absent)"
echo "OLD_XINIT_OLDEB=$(grep -c 'OldDeb\\|olddeb' /etc/X11/xinit/xinitrc 2>/dev/null)"
echo "OLD_XINIT_MOTH=$(grep -c 'MOTH OS\\|moth' /etc/X11/xinit/xinitrc 2>/dev/null)"
echo "OLD_MOTD=$(grep -E 'OldDeb|Desktop:|Browser:' /etc/motd | tr '\n' '|')"
if [ ! -e /etc/apt/sources.list.d/olddeb.list ]; then
  printf 'deb [trusted=yes] https://qqqqr250.github.io/olddeb/repo ./\n' > /etc/apt/sources.list.d/olddeb.list
  echo "OLD_OLDEB_LIST_CREATED=yes"
fi
# Seed 12.x state to exercise moth-base's migration on upgrade.
printf '\n# 12x-custom-firewall-marker\n' >> /etc/olddeb/firewall.nft
printf 'ssh\n# 12x-custom-allowed-marker\n' > /etc/olddeb/firewall.allowed
printf 'DESKTOP=deshell\n# 12x-custom-desktop-marker\n' > /etc/olddeb/desktop
chmod 0644 /etc/olddeb/firewall.nft /etc/olddeb/firewall.allowed /etc/olddeb/desktop
echo "OLD_SEED_NFT=$(grep -c 12x-custom-firewall-marker /etc/olddeb/firewall.nft)"
echo "OLD_SEED_ALLOWED=$(grep -c 12x-custom-allowed-marker /etc/olddeb/firewall.allowed)"
echo "OLD_SEED_DESKTOP=$(grep -c 12x-custom-desktop-marker /etc/olddeb/desktop)"
exit 0
"""

UPGRADE_SCRIPT = r"""
set +e
export DEBIAN_FRONTEND=noninteractive
apt-get update -o Acquire::Retries=3 > /tmp/update.log 2>&1
echo "UPDATE_RC=$?"
apt -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold full-upgrade > /tmp/upgrade.log 2>&1
echo "UPGRADE_RC=$?"
echo "UPDATE_TAIL=$(tail -n 8 /tmp/update.log | tr '\n' '|')"
echo "UPGRADE_TAIL=$(tail -n 30 /tmp/upgrade.log | tr '\n' '|')"
exit 0
"""

POST_UPGRADE = r"""
set +e
echo "NEW_OS_RELEASE=$(grep '^PRETTY_NAME=' /etc/os-release)"
for p in moth-base moth-desktop moth-browser moth-repo moth-keyring moth-desk moth-lamp moth-tv olddeb-base olddeb-desktop olddeb-browser olddeb-repo olddeb-fetch; do
  printf 'NEW_PKG %s %s\n' "$p" "$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>&1 | head -n1)"
done
echo "NEW_OLDEB_DIR=$(test -e /etc/olddeb && echo present || echo absent)"
echo "NEW_MOTH_DESKTOP=$(cat /etc/moth/desktop 2>/dev/null | tr '\n' '|')"
echo "NEW_MOTH_ALLOWED=$(cat /etc/moth/firewall.allowed 2>/dev/null | tr '\n' '|')"
echo "NEW_MOTH_NFT_MARKER=$(grep -c 12x-custom-firewall-marker /etc/moth/firewall.nft 2>/dev/null)"
echo "NEW_MOTH_INSTALLED=$(test -e /etc/moth/installed && echo present || echo absent)"
echo "NEW_MOTH_LIST=$(cat /etc/apt/sources.list.d/moth.list 2>/dev/null)"
echo "NEW_OLDEB_LIST=$(test -e /etc/apt/sources.list.d/olddeb.list && echo present || echo absent)"
echo "NEW_OLDEB_KEYRING=$(test -e /usr/share/keyrings/olddeb-archive-keyring.gpg && echo present || echo absent)"
echo "NEW_OLDEB_ENABLE=$(test -e /usr/bin/olddeb-enable-repo && echo present || echo absent)"
echo "NEW_OLDEB_BIN=$(test -e /usr/bin/olddeb && echo present || echo absent)"
echo "NEW_OLDEB_PROFILE=$(ls /etc/profile.d/olddeb-* 2>/dev/null | tr '\n' ' ')"
echo "NEW_MOTH_PROFILE=$(ls /etc/profile.d/moth-* 2>/dev/null | tr '\n' ' ')"
echo "NEW_OLDEB_DIRS=$(ls -d /usr/share/olddeb /usr/lib/olddeb /usr/share/doc/olddeb 2>/dev/null | tr '\n' ' ')"
echo "NEW_MOTH_FILES=$(ls -d /usr/bin/mothctl /usr/bin/moth-enable-repo /usr/bin/fetch /etc/profile.d/moth-desktop-autostart.sh /etc/X11/xinit/xinitrc /usr/share/doc/moth/README.md 2>/dev/null | tr '\n' ' ')"
echo "NEW_XINIT_TV=$(grep -c 'moth-tv-kodi' /etc/X11/xinit/xinitrc 2>/dev/null)"
echo "NEW_XINIT_MOTH=$(grep -c '/etc/moth/desktop' /etc/X11/xinit/xinitrc 2>/dev/null)"
echo "NEW_SYSTEMD_OLD=$(ls /etc/systemd/system/sysinit.target.wants/olddeb-* /etc/systemd/system/multi-user.target.wants/olddeb-* 2>/dev/null | tr '\n' ' ')"
echo "NEW_SYSTEMD_MOTH=$(ls -l /etc/systemd/system/sysinit.target.wants/ 2>/dev/null | grep moth | awk '{print $9,$10,$11}' | tr '\n' '|')"
echo "NEW_MOTD=$(grep -E 'MOTH OS|Desktop:|Session:|Browser:|Control center:' /etc/motd | tr '\n' '|')"
echo "NEW_BROWSER_PROFILE=$(cat /etc/profile.d/moth-browser.sh 2>/dev/null | tr '\n' '|')"
echo "NEW_BROWSER_ENV=$(grep '^BROWSER=' /etc/environment 2>/dev/null | tr '\n' '|')"
echo "NEW_BROWSER_USER=$(su -s /bin/sh user -c '. /etc/profile.d/moth-browser.sh 2>/dev/null; echo "$BROWSER"' 2>/dev/null)"
echo "NEW_HELIUM=$(/opt/helium/helium --version 2>/dev/null | head -n1)"
apt-get update -o Acquire::Retries=3 > /tmp/post-update.log 2>&1
echo "NEW_APT_UPDATE_RC=$?"
echo "NEW_APT_UPDATE_TAIL=$(tail -n 5 /tmp/post-update.log | tr '\n' '|')"
echo "NEW_POLICY_TV=$(apt-cache policy moth-tv 2>&1 | tr '\n' '|')"
echo "NEW_POLICY_BASE=$(apt-cache policy moth-base 2>&1 | tr '\n' '|')"
apt-get check > /tmp/apt-check.log 2>&1
echo "NEW_APT_CHECK_RC=$?"
echo "NEW_APT_CHECK_TAIL=$(tail -n 3 /tmp/apt-check.log | tr '\n' '|')"
echo "NEW_DPKG_AUDIT=$(dpkg --audit 2>&1 | tr '\n' '|')"
echo "NEW_DPKG_C=$(dpkg -C 2>&1 | head -n 5 | tr '\n' '|')"
echo "NEW_CONFFILE_OLD=$(dpkg-query -W -f='${Conffiles}\n' olddeb-base olddeb-repo olddeb-desktop olddeb-browser 2>/dev/null | grep olddeb | tr '\n' '|')"
echo "NEW_KEYRING_FP=$(gpg --show-keys --with-fingerprint /usr/share/keyrings/moth-archive-keyring.gpg 2>/dev/null | tr '\n' '|')"
exit 0
"""

REBOOT_SCRIPT = r"""
set +e
for i in $(seq 1 90); do
  if pgrep -x Xorg >/dev/null 2>&1 && pgrep -x openbox >/dev/null 2>&1 && pgrep -f 'deshell' >/dev/null 2>&1; then
    break
  fi
  sleep 2
done
sleep 5
echo "---PROCS---"
ps -eo pid,user,comm,args | grep -E '[X]org|[o]penbox|[d]eshell|[m]oth-desktop-autostart' || true
echo "---END_PROCS---"
echo "REBOOT_OS_RELEASE=$(grep '^PRETTY_NAME=' /etc/os-release)"
echo "REBOOT_DESKTOP=$(cat /etc/moth/desktop 2>/dev/null | tr '\n' '|')"
echo "REBOOT_INSTALLED=$(test -e /etc/moth/installed && echo present || echo absent)"
echo "REBOOT_OLDEB=$(test -e /etc/olddeb && echo present || echo absent)"
echo "REBOOT_NFT_MARKER=$(grep -c 12x-custom-firewall-marker /etc/moth/firewall.nft 2>/dev/null)"
echo "REBOOT_ALLOWED_MARKER=$(grep -c 12x-custom-allowed-marker /etc/moth/firewall.allowed 2>/dev/null)"
echo "REBOOT_BASE=$(dpkg-query -W -f='${Status} ${Version}' moth-base 2>&1)"
echo "REBOOT_TV_CAND=$(apt-cache policy moth-tv 2>&1 | tr '\n' '|')"
exit 0
"""


def check(cond, msg, failures):
    if cond:
        print("PASS:", msg, flush=True)
    else:
        print("FAIL:", msg, flush=True)
        failures.append(msg)


def boot_and_phone(child, cmd):
    child.sendline(cmd)
    time.sleep(5)


def main():
    failures = []
    subprocess.run(["rm", "-f", "disk.qcow2", "qmp.sock", "serial.sock",
                    "upgrade_desktop.png", "upgrade_olddesk.png"], check=False)
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "disk.qcow2", "24G"], check=True,
                   stdout=subprocess.DEVNULL)

    # ---------------- Phase 1: install OldDeb 12.5.0 ----------------
    print("=== Phase 1: install OldDeb 12.5.0 ISO ===", flush=True)
    p, qerr = start_vm(["-cdrom", "old.iso", "-boot", "order=d"], "up-install")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = serial_connect("up-install-serial.log", timeout=300)
        login(serial, LIVE_PASSWORD)
        print("old live serial login ok", flush=True)
        answers = f"""cat > /tmp/answers <<'EOF'
TARGET=/dev/vda
HOSTNAME=moth-up
PASSWORD={PASSWORD}
AUTOLOGIN=1
LOCALE=en_US.UTF-8
LAYOUT=us
ENABLE_SSH=0
ENCRYPT=0
LUKS_PASS=
EOF
"""
        serial.sendline(answers.rstrip("\n"))
        serial.expect(USER_PROMPT, timeout=20)
        serial.sendline("sudo install-to-disk --answers /tmp/answers --progress /tmp/progress >/tmp/install.out 2>&1; echo INSTALL_RC=$?")
        deadline = time.time() + 1800
        while time.time() < deadline:
            try:
                serial.expect(r"INSTALL_RC=(\d+)", timeout=60)
                irc = int(serial.match.group(1))
                print("old install rc:", irc, flush=True)
                break
            except pexpect.TIMEOUT:
                print("...still installing 12.5.0", time.strftime("%H:%M:%S"), flush=True)
        else:
            raise RuntimeError("OldDeb install timed out")
        serial.expect(USER_PROMPT, timeout=30)
        serial.sendline("tail -n 8 /tmp/progress; echo ---; tail -n 5 /tmp/install.out")
        time.sleep(2)
        serial.sendline("sudo poweroff -f")
        time.sleep(5)
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        try:
            stop_vm(p, qerr)
        except Exception:
            pass
    log1 = open("up-install-serial.log", encoding="utf-8", errors="replace").read()
    check("INSTALL_RC=0" in log1, "OldDeb 12.5.0 install-to-disk finished with rc 0", failures)

    # ---------------- Phase 2: boot 12.5.0, seed state, upgrade ----------------
    print("=== Phase 2: OldDeb 12.5.0 installed boot + apt upgrade ===", flush=True)
    p, qerr = start_vm(["-boot", "order=c", "-qmp", "unix:qmp.sock,server=on,wait=off"], "up-12")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = serial_connect("up-serial-12.log", timeout=300)
        login(serial, PASSWORD)
        print("installed 12.5 serial login ok", flush=True)
        run_root_script(serial, OLD_CHECKS, timeout=120)
        print("running apt update && apt full-upgrade ...", flush=True)
        run_root_script(serial, UPGRADE_SCRIPT, timeout=2400)
        print("upgrade command finished", flush=True)
        run_root_script(serial, POST_UPGRADE, timeout=300)
        time.sleep(1)
        try:
            shot = qmp_shot("upgrade_olddesk")
            print("post-upgrade screenshot (old session still running):", shot, flush=True)
        except Exception:
            import traceback
            traceback.print_exc()
        serial.sendline(f"echo {PASSWORD} | sudo -S -p '' poweroff -f")
        time.sleep(5)
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        try:
            vserr = None
            stop_vm(p, qerr)
        except Exception:
            pass

    log2 = open("up-serial-12.log", encoding="utf-8", errors="replace").read() if os.path.exists("up-serial-12.log") else ""
    old, opkgs = parse_kv(log2, "OLD_")
    post, npkgs = parse_kv(log2, "NEW_")
    print("=== OLD SYSTEM CHECKS ===", flush=True)
    for k in sorted(k for k in old if k.startswith("OLD_")):
        print(f"{k}={old[k][:300]}", flush=True)
    for k in sorted(opkgs):
        print(f"OLD_PKG {k}: {opkgs[k]}", flush=True)

    check('PRETTY_NAME="OldDeb 12' in old.get("OLD_OS_RELEASE", ""), "installed base is OldDeb 12", failures)
    check(old.get("OLD_ARCH") == "amd64", "OldDeb 12.5.0 install is amd64", failures)
    check("install ok installed 12." in opkgs.get("olddeb-base", ""), "olddeb-base 12.x installed before upgrade", failures)
    check("install ok installed 12." in opkgs.get("olddeb-desktop", ""), "olddeb-desktop 12.x installed before upgrade", failures)
    check("install ok installed 12." in opkgs.get("olddeb-browser", ""), "olddeb-browser 12.x installed before upgrade", failures)
    check("install ok installed 12." in opkgs.get("olddeb-repo", ""), "olddeb-repo 12.x installed before upgrade", failures)
    check(old.get("OLD_OLDEB_DIR") == "present", "/etc/olddeb exists before upgrade", failures)
    check(old.get("OLD_INSTALLED") == "present", "/etc/olddeb/installed exists before upgrade", failures)
    check("olddeb/repo" in old.get("OLD_OLDEB_LIST", ""), "12.x apt source olddeb.list points at legacy olddeb/repo URL", failures)
    check(old.get("OLD_MOTH_LIST") == "absent", "no /etc/moth or moth.list before upgrade", failures)
    check(old.get("OLD_SEED_NFT") == "1" and old.get("OLD_SEED_ALLOWED") == "1" and old.get("OLD_SEED_DESKTOP") == "1",
          "12.x state markers seeded in /etc/olddeb", failures)

    print("=== UPGRADE OUTPUT ===", flush=True)
    for k in ("UPDATE_RC", "UPGRADE_RC", "UPDATE_TAIL", "UPGRADE_TAIL"):
        print(f"{k}={post.get(k, '')[:2500]}", flush=True)
    check(post.get("UPDATE_RC") == "0", "apt-get update on 12.x (legacy repo) succeeded", failures)
    check(post.get("UPGRADE_RC") == "0", "apt full-upgrade from 12.5.0 to MOTH OS 13.0.8 succeeded", failures)

    print("=== POST-UPGRADE CHECKS ===", flush=True)
    for k in sorted(k for k in post if k.startswith("NEW_")):
        print(f"{k}={post[k][:500]}", flush=True)
    for k in sorted(npkgs):
        print(f"NEW_PKG {k}: {npkgs[k]}", flush=True)

    check('PRETTY_NAME="MOTH OS 13 (bookworm)"' in post.get("NEW_OS_RELEASE", ""), "os-release migrated to MOTH OS 13", failures)
    for pkg in ("moth-base", "moth-desktop", "moth-browser", "moth-repo", "moth-keyring"):
        check("install ok installed 13.0.8" in npkgs.get(pkg, ""), f"{pkg} 13.0.8 installed after upgrade", failures)
    for pkg in ("olddeb-base", "olddeb-desktop", "olddeb-browser", "olddeb-repo"):
        check("install ok installed 13.0.8" in npkgs.get(pkg, ""), f"transitional {pkg} 13.0.8 installed after upgrade", failures)
    check("install ok installed" not in npkgs.get("moth-tv", ""), "moth-tv is available but not installed by the base upgrade", failures)
    check(post.get("NEW_OLDEB_DIR") == "absent", "/etc/olddeb removed after migration", failures)
    check("DESKTOP=deshell" in post.get("NEW_MOTH_DESKTOP", "") and "12x-custom-desktop-marker" in post.get("NEW_MOTH_DESKTOP", ""),
          "12.x desktop state migrated to /etc/moth/desktop", failures)
    check("ssh" in post.get("NEW_MOTH_ALLOWED", "") and "12x-custom-allowed-marker" in post.get("NEW_MOTH_ALLOWED", ""),
          "12.x firewall.allowed migrated to /etc/moth/firewall.allowed", failures)
    check(post.get("NEW_MOTH_NFT_MARKER") == "1", "customised 12.x firewall.nft migrated to /etc/moth/firewall.nft", failures)
    check(post.get("NEW_MOTH_INSTALLED") == "present", "/etc/olddeb/installed migrated to /etc/moth/installed", failures)
    check("moth.nl0.net/repo" in post.get("NEW_MOTH_LIST", "") and "moth-archive-keyring.gpg" in post.get("NEW_MOTH_LIST", ""),
          "signed /etc/apt/sources.list.d/moth.list installed", failures)
    check(post.get("NEW_OLDEB_LIST") == "absent", "old /etc/apt/sources.list.d/olddeb.list removed", failures)
    check(post.get("NEW_OLDEB_KEYRING") == "absent", "old olddeb archive keyring removed", failures)
    check(post.get("NEW_OLDEB_ENABLE") == "absent" and post.get("NEW_OLDEB_BIN") == "absent",
          "old olddeb-enable-repo / olddeb commands removed", failures)
    check(post.get("NEW_OLDEB_PROFILE", "").strip() == "", "old /etc/profile.d/olddeb-* scripts removed", failures)
    check("moth-desktop-autostart.sh" in post.get("NEW_MOTH_PROFILE", "") and "moth-browser.sh" in post.get("NEW_MOTH_PROFILE", ""),
          "new /etc/profile.d/moth-* scripts installed", failures)
    check(post.get("NEW_OLDEB_DIRS", "").strip() == "", "old /usr/share|lib/olddeb directories removed", failures)
    for f in ("/usr/bin/mothctl", "/usr/bin/moth-enable-repo", "/usr/bin/fetch",
              "/etc/profile.d/moth-desktop-autostart.sh", "/etc/X11/xinit/xinitrc",
              "/usr/share/doc/moth/README.md"):
        check(f in post.get("NEW_MOTH_FILES", ""), f"new file present: {f}", failures)
    check(post.get("NEW_XINIT_TV") == "1" or int(post.get("NEW_XINIT_TV") or "0") >= 1,
          "xinitrc upgraded to the MOTH OS version with TV support", failures)
    check(int(post.get("NEW_XINIT_MOTH") or "0") >= 1, "xinitrc reads /etc/moth/desktop", failures)
    check(post.get("NEW_SYSTEMD_OLD", "").strip() == "", "old olddeb systemd enablement symlinks removed", failures)
    check("moth-firewall.service" in post.get("NEW_SYSTEMD_MOTH", "") and "moth-resolv.service" in post.get("NEW_SYSTEMD_MOTH", ""),
          "moth firewall/resolv services enabled", failures)
    check("MOTH OS // 13" in post.get("NEW_MOTD", "") and "Openbox + deshell" in post.get("NEW_MOTD", "")
          and "starts automatically on tty1" in post.get("NEW_MOTD", ""),
          "MOTD regenerated for MOTH OS 13 with the migrated autologin desktop", failures)
    check('export BROWSER="helium"' in post.get("NEW_BROWSER_PROFILE", "") and "BROWSER=helium" in post.get("NEW_BROWSER_ENV", "")
          and post.get("NEW_BROWSER_USER") == "helium",
          "browser defaults switched from olddeb-browser.sh to moth-browser.sh / helium", failures)
    check("Helium" in post.get("NEW_HELIUM", ""), "Helium browser still installed after upgrade", failures)
    check(post.get("NEW_APT_UPDATE_RC") == "0" and "moth.nl0.net/repo" in post.get("NEW_APT_UPDATE_TAIL", ""),
          "signed moth.nl0.net/repo apt update succeeds after migration", failures)
    check("Candidate: 13.0.8" in post.get("NEW_POLICY_TV", ""),
          "moth-tv 13.0.8 is offered by the repository after the upgrade", failures)
    check(post.get("NEW_APT_CHECK_RC") == "0", "apt-get check is clean after upgrade", failures)
    check(post.get("NEW_DPKG_AUDIT", "").strip() == "" and post.get("NEW_DPKG_C", "").strip() == "",
          "dpkg audit/consistency checks are clean after upgrade", failures)
    check(post.get("NEW_CONFFILE_OLD", "").strip() == "", "no olddeb conffiles remain registered", failures)
    fp = re.sub(r"\s+", "", post.get("NEW_KEYRING_FP", ""))
    check("DC181961AEEFC176D809917A54A958D0051A5060" in fp,
          "moth-keyring carries the same archive fingerprint", failures)

    # ---------------- Phase 3: reboot upgraded disk ----------------
    print("=== Phase 3: reboot upgraded disk ===", flush=True)
    p, qerr = start_vm(["-boot", "order=c", "-qmp", "unix:qmp.sock,server=on,wait=off"], "up-13")
    serial = slog = None
    shot = None
    try:
        time.sleep(3)
        serial, slog = serial_connect("up-serial-13.log", timeout=300)
        login(serial, PASSWORD)
        print("upgraded serial login ok", flush=True)
        run_root_script(serial, REBOOT_SCRIPT, timeout=260)
        time.sleep(1)
        try:
            shot = qmp_shot("upgrade_desktop")
            print("upgraded desktop screenshot:", shot, flush=True)
        except Exception:
            import traceback
            traceback.print_exc()
        serial.sendline(f"echo {PASSWORD} | sudo -S -p '' poweroff -f")
        time.sleep(5)
    except Exception:
        import traceback
        traceback.print_exc()
    finally:
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        try:
            stop_vm(p, qerr)
        except Exception:
            pass

    log3 = open("up-serial-13.log", encoding="utf-8", errors="replace").read() if os.path.exists("up-serial-13.log") else ""
    reboot, _ = parse_kv(log3)
    print("=== REBOOTED (UPGRADED) CHECKS ===", flush=True)
    for k in sorted(k for k in reboot if k.startswith("REBOOT_")):
        print(f"{k}={reboot[k][:400]}", flush=True)
    procs = log3.rsplit("---PROCS---", 1)[-1].split("---END_PROCS---", 1)[0] if "---PROCS---" in log3 else ""
    print("upgraded desktop process list:\n" + procs.strip(), flush=True)
    check("MOTH OS // 13 (bookworm)" in log3, "booted upgraded system shows the MOTH OS 13 MOTD", failures)
    check('PRETTY_NAME="MOTH OS 13 (bookworm)"' in reboot.get("REBOOT_OS_RELEASE", ""), "upgraded system boots with MOTH OS 13 os-release", failures)
    check("DESKTOP=deshell" in reboot.get("REBOOT_DESKTOP", "") and "12x-custom-desktop-marker" in reboot.get("REBOOT_DESKTOP", ""),
          "migrated /etc/moth/desktop persists across reboot", failures)
    check(reboot.get("REBOOT_INSTALLED") == "present" and reboot.get("REBOOT_OLDEB") == "absent",
          "installed marker persists and /etc/olddeb is gone after reboot", failures)
    check(reboot.get("REBOOT_NFT_MARKER") == "1" and reboot.get("REBOOT_ALLOWED_MARKER") == "1",
          "migrated firewall rules persist after reboot", failures)
    check("install ok installed 13.0.8" in reboot.get("REBOOT_BASE", ""), "moth-base remains 13.0.8 after reboot", failures)
    check("Candidate: 13.0.8" in reboot.get("REBOOT_TV_CAND", ""), "moth-tv candidate still 13.0.8 after reboot", failures)
    has = lambda pat: any(pat in l for l in procs.splitlines())
    check(has("Xorg") and has("openbox") and has("deshell"),
          "upgraded system tty1 auto-starts Xorg + Openbox + deshell after reboot", failures)
    check(bool(shot) and shot[0][0] >= 800 and shot[1] > 16,
          "upgraded desktop screenshot has a rendered desktop", failures)

    print("RESULT:", "PASS" if not failures else "FAIL", flush=True)
    for f in failures:
        print("  -", f, flush=True)
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
