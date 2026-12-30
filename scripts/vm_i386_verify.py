#!/usr/bin/env python3
"""MOTH OS 13.0.4 i386 verification (BIOS, 32-bit live + installed + desktop).

1. Boot the published i386 desktop ISO under BIOS (qemu-system-i386, KVM).
2. Log in on the serial console and check the live system: i386 userland,
   MOTH OS 13 identity, Firefox ESR browser, no Helium/Kodi/TV leftovers,
   trimmed Openbox menu, signed 13.0.4 repository usable on i386 and the
   amd64-only moth-tv package not offered.
3. Verify install-to-disk rejects DESKTOP=tv and DESKTOP=yami on i386.
4. Install to disk with the included Openbox + deshell desktop, boot the
   installed disk, verify the system and that tty1 auto-started Xorg, Openbox
   and deshell; capture a screenshot.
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
        os.environ.get("QEMU_BIN", "qemu-system-x86_64"),
        "-enable-kvm", "-cpu", "host", "-smp", "2", "-m", "2048",
        "-display", "none", "-vga", "std",
        "-serial", "unix:serial.sock,server=on,wait=off",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ] + extra
    print(f"starting VM ({tag}): {' '.join(cmd[:6])} ...", flush=True)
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
    child.expect([r"moth login:", r"login:"], timeout=timeout)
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


def run_user_script(child, body, timeout=120):
    upload(child, body)
    child.sendline("bash /tmp/diag.sh; echo __END_$?__")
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
    f.readline()  # greeting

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


def parse_kv(text):
    kv = {}
    pkgs = {}
    for raw in text.splitlines():
        line = raw.strip().replace("\r", "")
        m = re.match(r"^PKG (\S+) (.*)$", line)
        if m:
            pkgs[m.group(1)] = m.group(2)
            continue
        m = re.match(r"^([A-Z][A-Z0-9_]+)=(.*)$", line)
        if m:
            kv[m.group(1)] = m.group(2)
    return kv, pkgs


LIVE_CHECKS = r"""
set +e
echo "LIVE_ARCH=$(dpkg --print-architecture)"
echo "LIVE_UNAME_M=$(uname -m)"
echo "LIVE_UNAME_R=$(uname -r)"
echo "LIVE_OS_RELEASE=$(grep '^PRETTY_NAME=' /etc/os-release)"
echo "LIVE_ISSUE=$(head -n1 /etc/issue)"
echo "LIVE_LIVE_TV=$(test -e /etc/moth/live-tv && echo present || echo absent)"
echo "LIVE_DESKTOP_FILE=$(test -e /etc/moth/desktop && tr '\n' '|' < /etc/moth/desktop || echo absent)"
echo "LIVE_KODI=$(command -v kodi || echo none)"
echo "LIVE_MOTH_TV_KODI=$(command -v moth-tv-kodi || echo none)"
echo "LIVE_TV_DESKTOP=$(test -e /usr/share/applications/moth-tv-kodi.desktop && echo present || echo absent)"
echo "LIVE_HELIUM=$(command -v helium || echo none)"
echo "LIVE_FIREFOX=$(command -v firefox-esr || echo none)"
echo "LIVE_MENU_TV_ITEMS=$(grep -c 'MOTH TV' /etc/xdg/moth/openbox/menu.xml 2>/dev/null)"
echo "LIVE_MOTH_DEBS=$(ls -A /var/cache/moth-debs 2>/dev/null | tr '\n' ' ')"
for p in moth-base moth-desktop moth-browser moth-repo moth-keyring moth-desk moth-lamp moth-tv olddeb-base olddeb-repo; do
  printf 'PKG %s %s\n' "$p" "$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>&1 | head -n1)"
done
echo "SVC_EARLYOOM=$(systemctl is-active earlyoom 2>&1)"
echo "SVC_ZRAM=$(systemctl is-active zramswap 2>&1)"
echo "APT_SOURCES=$(ls /etc/apt/sources.list.d/ 2>/dev/null | tr '\n' ' ')"
echo "MOTH_LIST=$(cat /etc/apt/sources.list.d/moth.list 2>/dev/null)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -o Acquire::Retries=3 >/tmp/apt-update.log 2>&1
echo "LIVE_APT_UPDATE_RC=$?"
echo "LIVE_APT_UPDATE_TAIL=$(tail -n 4 /tmp/apt-update.log | tr '\n' '|')"
echo "LIVE_POLICY_MOTH_BASE=$(apt-cache policy moth-base 2>&1 | tr '\n' '|')"
echo "LIVE_POLICY_MOTH_TV=$(apt-cache policy moth-tv 2>&1 | tr '\n' '|')"
echo "LIVE_SIM_TV=$(apt-get -s install moth-tv 2>&1 | tail -n 3 | tr '\n' '|')"
echo "LIVE_KEYRING_FP=$(gpg --show-keys --with-fingerprint /usr/share/keyrings/moth-archive-keyring.gpg 2>/dev/null | tr '\n' '|')"
exit 0
"""

NEG_TESTS = r"""
set +e
cat > /tmp/answers-tv <<'EOF'
TARGET=/dev/vda
HOSTNAME=moth-neg
PASSWORD=MothPass123
AUTOLOGIN=1
LOCALE=en_US.UTF-8
LAYOUT=us
DESKTOP=tv
ENABLE_SSH=0
ENCRYPT=0
LUKS_PASS=
EOF
sed 's/^DESKTOP=tv$/DESKTOP=yami/' /tmp/answers-tv > /tmp/answers-yami
install-to-disk --answers /tmp/answers-tv --progress /tmp/p-tv >/tmp/o-tv 2>&1
echo "NEG_TV_RC=$?"
echo "NEG_TV_PROGRESS=$(tail -n1 /tmp/p-tv)"
install-to-disk --answers /tmp/answers-yami --progress /tmp/p-yami >/tmp/o-yami 2>&1
echo "NEG_YAMI_RC=$?"
echo "NEG_YAMI_PROGRESS=$(tail -n1 /tmp/p-yami)"
echo "NEG_PARTITIONS=$(ls -d /dev/vda?* 2>/dev/null | tr '\n' ' ')"
exit 0
"""

INSTALL_SUMMARY = r"""
set +e
echo "---PROGRESS---"
tail -n 30 /tmp/progress
echo "---INSTALL_OUT---"
tail -n 15 /tmp/install.out
echo "---END_SUMMARY---"
exit 0
"""

INSTALLED_WAIT_AND_INFO = r"""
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
echo "INST_OS_RELEASE=$(grep '^PRETTY_NAME=' /etc/os-release)"
echo "INST_ARCH=$(dpkg --print-architecture)"
echo "INST_UNAME_M=$(uname -m)"
echo "INST_UNAME_R=$(uname -r)"
for p in moth-base moth-desktop moth-browser moth-repo moth-keyring moth-desk moth-tv olddeb-base olddeb-repo; do
  printf 'PKG %s %s\n' "$p" "$(dpkg-query -W -f='${Status} ${Version}' "$p" 2>&1 | head -n1)"
done
echo "INST_HELIUM=$(command -v helium || echo none)"
echo "INST_FIREFOX=$(command -v firefox-esr || echo none)"
echo "INST_KODI=$(command -v kodi || echo none)"
echo "INST_DESKTOP=$(cat /etc/moth/desktop 2>/dev/null | tr '\n' '|')"
echo "INST_INSTALLED_MARKER=$(test -e /etc/moth/installed && echo present || echo absent)"
echo "INST_LIVE_TV=$(test -e /etc/moth/live-tv && echo present || echo absent)"
echo "INST_OLDEB=$(test -e /etc/olddeb && echo present || echo absent)"
echo "INST_MENU_TV_ITEMS=$(grep -c 'MOTH TV' /etc/xdg/moth/openbox/menu.xml 2>/dev/null)"
echo "INST_MOTH_LIST=$(cat /etc/apt/sources.list.d/moth.list 2>/dev/null)"
echo "INST_OLDEB_LIST=$(test -e /etc/apt/sources.list.d/olddeb.list && echo present || echo absent)"
echo "INST_MOTD=$(grep -E 'MOTH OS|Desktop:|Session:|Browser:' /etc/motd | tr '\n' '|')"
exit 0
"""


def check(cond, msg, failures):
    if cond:
        print("PASS:", msg, flush=True)
    else:
        print("FAIL:", msg, flush=True)
        failures.append(msg)


def main():
    failures = []
    subprocess.run(["rm", "-f", "disk.qcow2", "qmp.sock", "serial.sock",
                    "i386_live_desktop.png", "i386_installed_desktop.png"], check=False)
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "disk.qcow2", "20G"], check=True,
                   stdout=subprocess.DEVNULL)

    print("=== i386 live ISO (BIOS) ===", flush=True)
    p, qerr = start_vm(["-cdrom", "moth.iso", "-boot", "order=d",
                        "-qmp", "unix:qmp.sock,server=on,wait=off"], "i386-live")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = serial_connect("i386-serial-live.log", timeout=240)
        login(serial, LIVE_PASSWORD)
        print("live serial login ok", flush=True)
        rc = run_root_script(serial, LIVE_CHECKS, timeout=300)
        print("live checks rc:", rc, flush=True)
        rc = run_root_script(serial, NEG_TESTS, timeout=180)
        print("negative tests rc:", rc, flush=True)

        answers = f"""cat > /tmp/answers <<'EOF'
TARGET=/dev/vda
HOSTNAME=moth-i386
PASSWORD={PASSWORD}
AUTOLOGIN=1
LOCALE=en_US.UTF-8
LAYOUT=us
DESKTOP=deshell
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
                print("install rc:", irc, flush=True)
                break
            except pexpect.TIMEOUT:
                print("...still installing", time.strftime("%H:%M:%S"), flush=True)
        else:
            raise RuntimeError("i386 install timed out")
        serial.expect(USER_PROMPT, timeout=30)
        run_root_script(serial, INSTALL_SUMMARY, timeout=60)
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

    log1 = open("i386-serial-live.log", encoding="utf-8", errors="replace").read()
    live, pkgs = parse_kv(log1)
    print("=== LIVE CHECKS ===", flush=True)
    for k in sorted(k for k in live if k.startswith("LIVE_") or k.startswith("NEG_") or k.startswith("SVC_") or k == "MOTH_LIST"):
        print(f"{k}={live[k][:300]}", flush=True)
    for k in sorted(pkgs):
        print(f"PKG {k}: {pkgs[k]}", flush=True)

    check(live.get("LIVE_ARCH") == "i386", "live userland is i386", failures)
    check(live.get("LIVE_UNAME_R", "").find("686") >= 0, "live kernel is 686", failures)
    check('PRETTY_NAME="MOTH OS 13 (bookworm)"' in live.get("LIVE_OS_RELEASE", ""), "live os-release is MOTH OS 13", failures)
    check("MOTH OS 13" in live.get("LIVE_ISSUE", ""), "live /etc/issue is MOTH OS 13", failures)
    check(live.get("LIVE_LIVE_TV") == "absent", "no /etc/moth/live-tv on normal i386 ISO", failures)
    check(live.get("LIVE_KODI") == "none" and live.get("LIVE_MOTH_TV_KODI") == "none" and live.get("LIVE_TV_DESKTOP") == "absent",
          "no Kodi / moth-tv-kodi launcher on normal i386 ISO", failures)
    check(live.get("LIVE_HELIUM") == "none" and live.get("LIVE_FIREFOX", "").endswith("firefox-esr"),
          "i386 browser is Firefox ESR (no Helium)", failures)
    check(live.get("LIVE_MENU_TV_ITEMS") == "0", "Openbox menu has no MOTH TV entry on non-TV images", failures)
    check(live.get("LIVE_MOTH_DEBS", "").strip() == "", "staged /var/cache/moth-debs was cleaned", failures)
    check("install ok installed 13.0.4" in pkgs.get("moth-base", ""), "moth-base 13.0.4 installed on live ISO", failures)
    check("install ok installed 13.0.4" in pkgs.get("moth-desktop", ""), "moth-desktop 13.0.4 installed on live ISO", failures)
    check("install ok installed 13.0.4" in pkgs.get("moth-browser", ""), "moth-browser 13.0.4 installed on live ISO", failures)
    check("install ok installed 13.0.4" in pkgs.get("moth-repo", ""), "moth-repo 13.0.4 installed on live ISO", failures)
    check("install ok installed" in pkgs.get("moth-desk", ""), "moth-desk scenario installed on live ISO", failures)
    for pkg in ("moth-tv", "moth-lamp"):
        check("install ok installed" not in pkgs.get(pkg, ""),
              f"{pkg} is not installed on i386 ISO", failures)
    check(live.get("LIVE_APT_UPDATE_RC") == "0", "signed MOTH apt repository refreshes on i386", failures)
    check("Candidate: 13.0.4" in live.get("LIVE_POLICY_MOTH_BASE", "") and "moth-os/repo" in live.get("LIVE_POLICY_MOTH_BASE", ""),
          "i386 sees moth-base 13.0.4 from the signed MOTH repository", failures)
    check("Candidate:" not in live.get("LIVE_POLICY_MOTH_TV", ""),
          "moth-tv has no install candidate on i386", failures)
    check("Unable to locate package moth-tv" in live.get("LIVE_SIM_TV", ""),
          "simulated apt install of moth-tv fails on i386", failures)
    fp = re.sub(r"\s+", "", live.get("LIVE_KEYRING_FP", ""))
    check("DC181961AEEFC176D809917A54A958D0051A5060" in fp,
          "archive keyring fingerprint matches the long-standing key", failures)
    check(live.get("NEG_TV_RC", "0") != "0" and "MOTH OS TV and Yami need an amd64 system" in live.get("NEG_TV_PROGRESS", ""),
          "install-to-disk rejects DESKTOP=tv on i386", failures)
    check(live.get("NEG_YAMI_RC", "0") != "0" and "MOTH OS TV and Yami need an amd64 system" in live.get("NEG_YAMI_PROGRESS", ""),
          "install-to-disk rejects DESKTOP=yami on i386", failures)
    check(live.get("NEG_PARTITIONS", "x").strip() == "", "rejected desktop choices did not touch the target disk", failures)
    check("INSTALL_RC=0" in log1, "i386 install-to-disk finished with rc 0", failures)
    prog = log1.rsplit("---PROGRESS---", 1)[-1].split("---INSTALL_OUT---", 1)[0] if "---PROGRESS---" in log1 else ""
    check("Openbox + deshell" in prog, "installer used the included Openbox + deshell desktop", failures)
    check("ERROR|" not in prog, "installer progress has no ERROR", failures)
    print("install progress tail:", prog.strip()[-600:], flush=True)

    print("=== i386 installed disk ===", flush=True)
    p, qerr = start_vm(["-boot", "order=c", "-qmp", "unix:qmp.sock,server=on,wait=off"], "i386-installed")
    serial = slog = None
    shot_info = None
    try:
        time.sleep(3)
        serial, slog = serial_connect("i386-serial-installed.log", timeout=240)
        login(serial, PASSWORD)
        print("installed serial login ok", flush=True)
        rc = run_root_script(serial, INSTALLED_WAIT_AND_INFO, timeout=260)
        print("installed checks rc:", rc, flush=True)
        try:
            shot_info = qmp_shot("i386_installed_desktop")
            print("installed screenshot:", shot_info, flush=True)
        except Exception:
            import traceback
            traceback.print_exc()
        time.sleep(1)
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

    try:
        log2 = open("i386-serial-installed.log", encoding="utf-8", errors="replace").read()
    except FileNotFoundError:
        log2 = ""
    inst, ipkgs = parse_kv(log2)
    print("=== INSTALLED CHECKS ===", flush=True)
    for k in sorted(k for k in inst if k.startswith("INST_")):
        print(f"{k}={inst[k][:300]}", flush=True)
    for k in sorted(ipkgs):
        print(f"PKG {k}: {ipkgs[k]}", flush=True)
    procs = log2.rsplit("---PROCS---", 1)[-1].split("---END_PROCS---", 1)[0] if "---PROCS---" in log2 else ""
    print("installed process list:\n" + procs.strip(), flush=True)

    check(inst.get("INST_ARCH") == "i386", "installed userland is i386", failures)
    check("686" in inst.get("INST_UNAME_R", ""), "installed kernel is 686", failures)
    check('PRETTY_NAME="MOTH OS 13 (bookworm)"' in inst.get("INST_OS_RELEASE", ""), "installed os-release is MOTH OS 13", failures)
    check("install ok installed 13.0.4" in ipkgs.get("moth-base", ""), "installed moth-base 13.0.4", failures)
    check("install ok installed 13.0.4" in ipkgs.get("moth-desktop", ""), "installed moth-desktop 13.0.4", failures)
    check("install ok installed 13.0.4" in ipkgs.get("moth-browser", ""), "installed moth-browser 13.0.4", failures)
    check("install ok installed 13.0.4" in ipkgs.get("moth-repo", ""), "installed moth-repo 13.0.4", failures)
    check(inst.get("INST_HELIUM") == "none" and inst.get("INST_FIREFOX", "").endswith("firefox-esr"),
          "installed i386 browser is Firefox ESR", failures)
    check(inst.get("INST_KODI") == "none" and "install ok installed" not in ipkgs.get("moth-tv", ""),
          "no Kodi/moth-tv on installed i386 system", failures)
    check(inst.get("INST_DESKTOP") == "DESKTOP=deshell|", "installed DESKTOP=deshell", failures)
    check(inst.get("INST_INSTALLED_MARKER") == "present", "installed /etc/moth/installed marker", failures)
    check(inst.get("INST_LIVE_TV") == "absent", "installed system has no /etc/moth/live-tv", failures)
    check(inst.get("INST_OLDEB") == "absent", "installed system has no /etc/olddeb", failures)
    check(inst.get("INST_MENU_TV_ITEMS") == "0", "installed Openbox menu has no MOTH TV entry", failures)
    check("moth-os/repo" in inst.get("INST_MOTH_LIST", "") and inst.get("INST_OLDEB_LIST") == "absent",
          "installed apt uses the signed moth.list, no olddeb.list", failures)
    check("MOTH OS // 13" in inst.get("INST_MOTD", "") and "Openbox + deshell" in inst.get("INST_MOTD", ""),
          "installed MOTD is MOTH OS 13 with Openbox + deshell", failures)
    has = lambda pat: any(pat in l for l in procs.splitlines())
    check(has("Xorg") and has("openbox") and has("deshell"),
          "installed i386 tty1 auto-started Xorg + Openbox + deshell", failures)
    check(bool(shot_info) and shot_info[0][0] >= 800 and shot_info[1] > 16,
          "installed desktop screenshot has a rendered desktop", failures)

    print("RESULT:", "PASS" if not failures else "FAIL", flush=True)
    for f in failures:
        print("  -", f, flush=True)
    sys.exit(0 if not failures else 1)


if __name__ == "__main__":
    main()
