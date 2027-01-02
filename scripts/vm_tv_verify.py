#!/usr/bin/env python3
"""End-to-end MOTH OS TV edition verification on moth-13-amd64-tv.iso.

1. Boot the TV live ISO with the network restricted (offline), wait for the
   tty1 session to auto-start Kodi inside Openbox + deshell.
2. Check the Kodi/remote stack is installed, the browser/Helium are absent,
   the MOTH splash was seeded and Kodi is running; take a QEMU screenshot.
3. Stop Kodi and check Openbox + deshell stay up (exit-to-desktop), then
   relaunch moth-tv-kodi and check Kodi returns.
4. Install to disk with DESKTOP=tv while offline; the installer must use the
   included TV stack (no apt). Boot the installed disk and verify tty1
   auto-starts Kodi and the live-tv marker is gone.
"""
import base64
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vm_yami_repro_v2 as v2  # noqa: E402

PASSWORD = "MothPass123"
LIVE_PASSWORD = "live"


def start_vm(extra, tag):
    for f in ["qmp.sock", "serial.sock"]:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
    cmd = [
        "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "3072",
        "-display", "none", "-vga", "std", "-usb", "-device", "usb-tablet",
        "-serial", "unix:serial.sock,server=on,wait=off",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0,restrict=on", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ] + extra
    print(f"starting VM ({tag})", flush=True)
    err = open(f"qemu-{tag}.log", "w")
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=err, stderr=subprocess.STDOUT)
    return p, err


def live_login(child, timeout=180):
    child.sendline("")
    child.expect([r"moth login:", r"login:"], timeout=timeout)
    child.sendline("user")
    time.sleep(1.0)
    child.sendline(LIVE_PASSWORD)
    child.expect([r"user@[^\r\n]*[$#] ", r"[$#] "], timeout=40)


def run_script(child, body, timeout=120):
    b64 = base64.b64encode(body.encode()).decode()
    child.sendline(f"echo {b64} | base64 -d > /tmp/diag.sh")
    child.expect([r"[$#] "], timeout=20)
    child.sendline("bash /tmp/diag.sh; echo __END_$?__")
    child.expect(r"__END_(\d+)__", timeout=timeout)
    return int(child.match.group(1))


WAIT_KODI = r"""
for i in $(seq 1 90); do
  if pgrep -f 'kodi-x11|kodi.bin|/kodi/kodi' >/dev/null 2>&1; then break; fi
  sleep 2
done
sleep 8
echo "---PROCS---"
ps -eo pid,user,comm,args | grep -E '[X]org|[o]penbox|[d]eshell|[k]odi|moth-tv-kodi' || true
echo "---END_PROCS---"
"""


def procs_ok(log):
    block = log.rsplit("---PROCS---", 1)[-1]
    lines = [l for l in block.splitlines()]
    have = lambda pat: any(pat in l for l in lines)
    return {
        "Xorg": have("Xorg"),
        "openbox": have("openbox"),
        "deshell": have("deshell"),
        "kodi": have("kodi-x11") or have("kodi.bin") or have("/kodi/kodi"),
    }


def load_log(path):
    return open(path, encoding="utf-8", errors="replace").read()


def main():
    ok = True
    print("=== TV live ISO: boot, auto-start, exit, relaunch, offline install ===", flush=True)
    subprocess.run(["rm", "-f", "disk.qcow2", "qmp.sock", "serial.sock"], check=False)
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "disk.qcow2", "24G"], check=True,
                   stdout=subprocess.DEVNULL)

    p, qerr = start_vm(["-cdrom", "moth.iso", "-boot", "order=d",
                        "-qmp", "unix:qmp.sock,server=on,wait=off"], "tv1")
    serial = slog = qmp = None
    try:
        time.sleep(3)
        serial, slog = v2.serial_connect("tv-serial1.log", timeout=240)
        live_login(serial)
        print("live logged in", flush=True)
        rc = run_script(serial, WAIT_KODI, timeout=300)
        print("live Kodi wait rc:", rc, flush=True)
        info = r"""
echo "LIVE_DESKTOP=$(sed -n 's/^DESKTOP=//p' /etc/moth/desktop 2>/dev/null)"
echo "LIVE_MARKER=$(test -e /etc/moth/live-tv && echo yes || echo no)"
echo "LIVE_TV_CONFIG=$(test -e /etc/moth/live-tv && cat /etc/moth/live-tv 2>/dev/null || true)"
dpkg-query -W -f='PKG ${Package} ${Version} ${Status}\n' \
  moth-tv kodi kodi-pvr-iptvsimple kodi-inputstream-adaptive kodi-inputstream-rtmp \
  kodi-inputstream-ffmpegdirect libcec6 cec-utils ir-keytable lirc lirc-x evtest \
  joystick kodi-peripheral-joystick kodi-visualization-spectrum xdg-utils 2>&1
echo "HELIUM=$(command -v helium || echo none)"
echo "MOTH_BROWSER=$(dpkg-query -W -f='${Status}' moth-browser 2>&1)"
echo "SPLASH=$(test -f /home/user/.kodi/media/splash.jpg && echo yes || echo no)"
echo "KODI_LOG=$(grep -i -m1 'Starting Kodi' /home/user/.kodi/temp/kodi.log 2>/dev/null || echo no-log)"
echo "HELIUM_DESKTOP=$(test -e /usr/share/applications/helium.desktop && echo yes || echo no)"
"""
        rc = run_script(serial, info, timeout=60)
        print("live info rc:", rc, flush=True)
        time.sleep(1)
        try:
            qmp = v2.QMP("qmp.sock")
            qmp.shot("tv_live_kodi")
        except Exception:
            import traceback
            traceback.print_exc()
            print("QMP screenshot failed", flush=True)

        # Exit Kodi -> desktop must stay up.
        rc = run_script(serial, r"""
for p in $(pgrep -f 'kodi-x11|kodi.bin|/kodi/kodi' 2>/dev/null); do kill -TERM "$p" 2>/dev/null || true; done
for i in $(seq 1 20); do
  pgrep -f 'kodi-x11|kodi.bin|/kodi/kodi' >/dev/null 2>&1 || break
  sleep 1
done
sleep 3
echo "---AFTER_KILL---"
ps -eo pid,user,comm,args | grep -E '[X]org|[o]penbox|[d]eshell|[k]odi|moth-tv-kodi' || true
echo "---END_AFTER_KILL---"
""", timeout=60)
        print("live kill rc:", rc, flush=True)
        time.sleep(1)
        if qmp:
            try:
                qmp.shot("tv_live_desktop")
            except Exception:
                import traceback
                traceback.print_exc()

        # Relaunch Kodi from the desktop session.
        rc = run_script(serial, r"""
export DISPLAY=:0 XAUTHORITY=/home/user/.Xauthority
nohup moth-tv-kodi >/tmp/moth-tv-relaunch.log 2>&1 &
for i in $(seq 1 45); do
  pgrep -f 'kodi-x11|kodi.bin|/kodi/kodi' >/dev/null 2>&1 && break
  sleep 2
done
sleep 6
echo "---AFTER_RELAUNCH---"
ps -eo pid,user,comm,args | grep -E '[X]org|[o]penbox|[d]eshell|[k]odi|moth-tv-kodi' || true
echo "---END_AFTER_RELAUNCH---"
cat /tmp/moth-tv-relaunch.log 2>/dev/null | tail -n 10
""", timeout=140)
        print("live relaunch rc:", rc, flush=True)
        time.sleep(1)
        if qmp:
            try:
                qmp.shot("tv_live_relaunch")
            except Exception:
                import traceback
                traceback.print_exc()

        # Offline install with the TV choice preselected.
        answers = f"""cat > /tmp/answers <<'EOF'
TARGET=/dev/vda
HOSTNAME=moth-tv
PASSWORD={PASSWORD}
AUTOLOGIN=1
LOCALE=en_US.UTF-8
LAYOUT=us
DESKTOP=tv
ENABLE_SSH=0
ENCRYPT=0
LUKS_PASS=
EOF
"""
        rc = run_script(serial, answers, timeout=30)
        print("answers rc:", rc, flush=True)
        serial.sendline("sudo install-to-disk --answers /tmp/answers --progress /tmp/progress >/tmp/install.out 2>&1; echo INSTALL_RC=$?")
        serial.expect(r"INSTALL_RC=(\d+)", timeout=1200)
        irc = int(serial.match.group(1))
        print("TV install rc:", irc, flush=True)
        time.sleep(1)
        run_script(serial, r"""
echo "---INSTALL_OUT---"
tail -n 12 /tmp/install.out
echo "---PROGRESS---"
cat /tmp/progress | tail -n 20
echo "---END_INSTALL---"
""", timeout=40)
        time.sleep(1)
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
            v2.stop_vm(p, qerr)
        except Exception:
            pass

    log1 = load_log("tv-serial1.log")
    print("=== LIVE CHECKS ===", flush=True)
    live = {}
    for line in log1.splitlines():
        s = line.strip()
        for key in ("LIVE_DESKTOP=", "LIVE_MARKER=", "HELIUM=", "MOTH_BROWSER=", "SPLASH=", "KODI_LOG=",
                    "HELIUM_DESKTOP=", "PKG "):
            if key in s:
                print(s[:200], flush=True)
                if key != "PKG ":
                    live[key] = s
    pkgs = {}
    for line in log1.splitlines():
        s = line.strip()
        if s.startswith("PKG "):
            parts = s.split()
            if len(parts) >= 5:
                pkgs[parts[1]] = parts[2] + " " + " ".join(parts[3:])
    print("live packages:", sorted(pkgs), flush=True)
    for pkg in ("moth-tv", "kodi", "kodi-pvr-iptvsimple", "kodi-inputstream-adaptive",
                "kodi-inputstream-rtmp", "kodi-inputstream-ffmpegdirect", "libcec6", "cec-utils",
                "ir-keytable", "lirc", "lirc-x", "evtest", "joystick", "kodi-peripheral-joystick",
                "kodi-visualization-spectrum", "xdg-utils"):
        if pkg not in pkgs or "install ok installed" not in pkgs[pkg]:
            print(f"FAIL: live ISO package missing/uninstalled: {pkg}", flush=True)
            ok = False
    if live.get("LIVE_DESKTOP=") != "LIVE_DESKTOP=tv":
        print("FAIL: live DESKTOP is not tv", flush=True)
        ok = False
    if live.get("LIVE_MARKER=") != "LIVE_MARKER=yes":
        print("FAIL: live /etc/moth/live-tv marker missing", flush=True)
        ok = False
    if live.get("HELIUM=") != "HELIUM=none":
        print("FAIL: Helium binary present on TV ISO", flush=True)
        ok = False
    if "not-installed" not in live.get("MOTH_BROWSER=", "") and "no packages found" not in live.get("MOTH_BROWSER=", ""):
        print("FAIL: moth-browser package present on TV ISO", flush=True)
        ok = False
    if live.get("SPLASH=") != "SPLASH=yes":
        print("FAIL: MOTH Kodi splash was not seeded in ~/.kodi/media", flush=True)
        ok = False
    if "Starting Kodi" not in live.get("KODI_LOG=", ""):
        print("FAIL: Kodi log does not show a startup", flush=True)
        ok = False
    pr = procs_ok(log1)
    print("live procs:", pr, flush=True)
    if not all(pr.values()):
        print("FAIL: live session does not have Xorg+openbox+deshell+kodi", flush=True)
        ok = False
    after_kill = log1.rsplit("---AFTER_KILL---", 1)[-1].split("---END_AFTER_KILL---")[0]
    ak = {"Xorg": "Xorg" in after_kill, "openbox": "openbox" in after_kill, "deshell": "deshell" in after_kill,
          "kodi": ("kodi-x11" in after_kill or "kodi.bin" in after_kill or "/kodi/kodi" in after_kill)}
    print("after killing Kodi:", ak, flush=True)
    if not (ak["Xorg"] and ak["openbox"] and ak["deshell"]) or ak["kodi"]:
        print("FAIL: exit Kodi did not land on the Openbox + deshell desktop", flush=True)
        ok = False
    after_rel = log1.rsplit("---AFTER_RELAUNCH---", 1)[-1].split("---END_AFTER_RELAUNCH---")[0]
    ar = {"Xorg": "Xorg" in after_rel, "openbox": "openbox" in after_rel, "deshell": "deshell" in after_rel,
          "kodi": ("kodi-x11" in after_rel or "kodi.bin" in after_rel or "/kodi/kodi" in after_rel)}
    print("after relaunching moth-tv-kodi:", ar, flush=True)
    if not all(ar.values()):
        print("FAIL: moth-tv-kodi did not relaunch Kodi on top of the desktop", flush=True)
        ok = False
    if "INSTALL_RC=0" not in log1:
        print("FAIL: TV install-to-disk did not finish with rc 0", flush=True)
        ok = False
    if "included on this TV medium" not in log1:
        print("FAIL: TV install did not take the included/offline path", flush=True)
        ok = False
    for shot in ("tv_live_kodi.png", "tv_live_desktop.png", "tv_live_relaunch.png"):
        if not (os.path.exists(shot) and os.path.getsize(shot) > 5000):
            print(f"FAIL: screenshot missing/empty: {shot}", flush=True)
            ok = False
        else:
            print(f"screenshot {shot}: {os.path.getsize(shot)} bytes", flush=True)

    # ---- boot 2: installed disk auto-starts Kodi ----
    print("=== Installed TV system: boot and auto-start ===", flush=True)
    p, qerr = start_vm(["-boot", "order=c", "-qmp", "unix:qmp.sock,server=on,wait=off"], "tv2")
    serial = slog = qmp = None
    try:
        time.sleep(3)
        serial, slog = v2.serial_connect("tv-serial2.log", timeout=240)
        v2.serial_login(serial, password=PASSWORD, timeout=180)
        print("installed logged in", flush=True)
        rc = run_script(serial, WAIT_KODI, timeout=300)
        print("installed Kodi wait rc:", rc, flush=True)
        rc = run_script(serial, r"""
echo "INSTALLED_DESKTOP=$(sed -n 's/^DESKTOP=//p' /etc/moth/desktop 2>/dev/null)"
echo "INSTALLED_LIVE_MARKER=$(test -e /etc/moth/live-tv && echo present || echo absent)"
echo "INSTALLED_INSTALLED_MARKER=$(test -e /etc/moth/installed && echo present || echo absent)"
dpkg-query -W -f='PKG ${Package} ${Version} ${Status}\n' moth-tv moth-base moth-desktop kodi 2>&1
echo "SPLASH=$(test -f /home/user/.kodi/media/splash.jpg && echo yes || echo no)"
echo "INSTALLED_KODI_LOG=$(grep -i -m1 'Starting Kodi' /home/user/.kodi/temp/kodi.log 2>/dev/null || echo no-log)"
""", timeout=60)
        print("installed info rc:", rc, flush=True)
        rc = run_script(serial, r"""
echo "===INSTALLED_KODI_LOG_TAIL==="
tail -n 140 /home/user/.kodi/temp/kodi.log 2>/dev/null || true
echo "===INSTALLED_KODI_FILES==="
ls -la /home/user/.kodi /home/user/.kodi/temp 2>/dev/null || true
echo "===INSTALLED_CRASH_LOGS==="
for f in /home/user/.kodi/temp/kodi_crashlog*.log; do [ -f "$f" ] && tail -n 120 "$f"; done 2>/dev/null || true
echo "===INSTALLED_XORG_TAIL==="
tail -n 60 /home/user/.local/share/xorg/Xorg.0.log 2>/dev/null || true
""", timeout=60)
        print("installed log capture rc:", rc, flush=True)
        time.sleep(1)
        try:
            qmp = v2.QMP("qmp.sock")
            qmp.shot("tv_installed_kodi")
        except Exception:
            import traceback
            traceback.print_exc()
        # Try a manual launch from the serial login to see whether the session
        # or the installed Kodi profile is what makes autostart exit.
        rc = run_script(serial, r"""
export DISPLAY=:0 XAUTHORITY=/home/user/.Xauthority
nohup moth-tv-kodi >/tmp/manual-kodi.log 2>&1 &
sleep 15
echo "===MANUAL_KODI_PROCS==="
ps -eo pid,user,comm,args | grep -E '[X]org|[o]penbox|[d]eshell|[k]odi|moth-tv-kodi' || true
echo "===MANUAL_KODI_LOG==="
tail -n 60 /tmp/manual-kodi.log 2>/dev/null || true
echo "===INSTALLED_KODI_LOG_TAIL2==="
tail -n 80 /home/user/.kodi/temp/kodi.log 2>/dev/null || true
""", timeout=60)
        print("installed manual launch rc:", rc, flush=True)
        time.sleep(1)
        try:
            if qmp is None:
                qmp = v2.QMP("qmp.sock")
            qmp.shot("tv_installed_manual")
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
            v2.stop_vm(p, qerr)
        except Exception:
            pass

    log2 = load_log("tv-serial2.log")
    print("=== INSTALLED CHECKS ===", flush=True)
    inst = {}
    for line in log2.splitlines():
        s = line.strip()
        for key in ("INSTALLED_DESKTOP=", "INSTALLED_LIVE_MARKER=", "INSTALLED_INSTALLED_MARKER=", "SPLASH=", "INSTALLED_KODI_LOG="):
            if s.startswith(key):
                print(s[:200], flush=True)
                inst[key] = s
        if s.startswith("PKG "):
            print(s[:200], flush=True)
    ipr = procs_ok(log2)
    print("installed procs:", ipr, flush=True)
    if inst.get("INSTALLED_DESKTOP=") != "INSTALLED_DESKTOP=tv":
        print("FAIL: installed DESKTOP is not tv", flush=True)
        ok = False
    if inst.get("INSTALLED_LIVE_MARKER=") != "INSTALLED_LIVE_MARKER=absent":
        print("FAIL: installed system still carries /etc/moth/live-tv", flush=True)
        ok = False
    if inst.get("INSTALLED_INSTALLED_MARKER=") != "INSTALLED_INSTALLED_MARKER=present":
        print("FAIL: installed system lacks /etc/moth/installed", flush=True)
        ok = False
    if inst.get("SPLASH=") != "SPLASH=yes":
        print("FAIL: installed system did not seed the Kodi splash", flush=True)
        ok = False
    if "Starting Kodi" not in inst.get("INSTALLED_KODI_LOG=", ""):
        print("FAIL: installed system Kodi log does not show a startup", flush=True)
        ok = False
    for pkg in ("moth-tv", "moth-base", "moth-desktop", "kodi"):
        if not any(l.strip().startswith(f"PKG {pkg} ") and "install ok installed" in l for l in log2.splitlines()):
            print(f"FAIL: installed package missing: {pkg}", flush=True)
            ok = False
    if not all(ipr.values()):
        print("FAIL: installed TV system did not auto-start Kodi inside the desktop", flush=True)
        ok = False
    if not (os.path.exists("tv_installed_kodi.png") and os.path.getsize("tv_installed_kodi.png") > 5000):
        print("FAIL: installed screenshot missing/empty", flush=True)
        ok = False

    print("RESULT:", "PASS" if ok else "FAIL", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
