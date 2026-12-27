#!/usr/bin/env python3
"""MOTH OS 13 Yami login/layout repro on the published v13.0.0 amd64 ISO.

Phase A: en_US/us, autologin=1, Yami. Drive the first-run wizard and verify the
         sudo/askpass gate rejects a wrong password and accepts the right one.
Phase B: ru_RU/ru, autologin=0, Yami. Verify the installed tty1 console login
         layout and what layout sway/Yami actually uses, then exercise runtime
         sway input layout changes.
"""
import base64
import json
import os
import pexpect
import shutil
import socket
import subprocess
import sys
import time

PASSWORD = "MothPass123"
WRONG = "WrongPass1"


def sh(cmd, check=True):
    print("+", cmd, flush=True)
    return subprocess.run(cmd, shell=True, check=check)


class QMP:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(path)
        self.f = self.s.makefile("rwb")
        self.cmd("qmp_capabilities")
        mice = self.cmd("query-mice").get("return", [])
        # query-mice also lists QEMU's vmmouse for the VMware backdoor, which
        # Linux guests normally do not drive. Pick the USB/HID tablet that
        # sway/libinput actually uses; mouse_set makes it the first handler
        # so both absolute motion and button events go to the same device.
        abs_mice = [m for m in mice if m.get("absolute")]
        preferred = [
            m for m in abs_mice
            if "tablet" in m.get("name", "").lower()
            and "vmmouse" not in m.get("name", "").lower()
        ] or [
            m for m in abs_mice
            if "vmmouse" not in m.get("name", "").lower()
        ]
        print("mice before select:", mice, "preferred:", preferred, flush=True)
        if not preferred:
            raise RuntimeError("no absolute tablet pointer device in QEMU")
        idx = preferred[0]["index"]
        r = self.cmd("human-monitor-command", {"command-line": f"mouse_set {idx}"})
        print("mouse_set", idx, preferred[0]["name"], "->", r, flush=True)
        after = self.cmd("query-mice").get("return", [])
        print("mice after select:", after, flush=True)
        if not any(m.get("current") and m.get("index") == idx for m in after):
            raise RuntimeError(f"mouse_set {idx} did not become current")

    def cmd(self, execute, arguments=None):
        msg = {"execute": execute}
        if arguments is not None:
            msg["arguments"] = arguments
        self.f.write((json.dumps(msg) + "\n").encode())
        self.f.flush()
        while True:
            line = self.f.readline()
            if not line:
                raise EOFError("qmp closed")
            obj = json.loads(line)
            if "return" in obj or "error" in obj:
                if "error" in obj:
                    print("QMP error", execute, obj["error"], flush=True)
                return obj

    def move(self, x, y, sw=1280, sh=800):
        self.cmd("input-send-event", {"events": [
            {"type": "abs", "data": {"axis": "x", "value": int(x / sw * 32767)}},
            {"type": "abs", "data": {"axis": "y", "value": int(y / sh * 32767)}},
        ]})

    def click(self, x, y, sw=1280, sh=800, settle=1.0):
        print(f"click {x},{y}", flush=True)
        self.move(x - 2, y - 2, sw, sh)
        time.sleep(settle)
        self.cmd("input-send-event", {"events": [
            {"type": "btn", "data": {"down": True, "button": "left"}},
        ]})
        time.sleep(0.15)
        self.cmd("input-send-event", {"events": [
            {"type": "btn", "data": {"down": False, "button": "left"}},
        ]})
        time.sleep(0.3)

    def key(self, code, shift=False, wait=0.08):
        ev = []
        if shift:
            ev.append({"type": "key", "data": {"down": True, "key": {"type": "qcode", "data": "shift"}}})
        ev.append({"type": "key", "data": {"down": True, "key": {"type": "qcode", "data": code}}})
        ev.append({"type": "key", "data": {"down": False, "key": {"type": "qcode", "data": code}}})
        if shift:
            ev.append({"type": "key", "data": {"down": False, "key": {"type": "qcode", "data": "shift"}}})
        self.cmd("input-send-event", {"events": ev})
        time.sleep(wait)

    def type_text(self, text):
        for ch in text:
            if ch.isalpha():
                self.key(ch.lower(), shift=ch.isupper())
            elif ch.isdigit():
                self.key(ch)
            elif ch == " ":
                self.key("spc")
            else:
                raise RuntimeError(f"unmapped char {ch!r}")

    def shot(self, name):
        r = self.cmd("screendump", {"filename": f"/tmp/{name}.ppm"})
        print("shot", name, r, flush=True)
        time.sleep(0.15)
        from PIL import Image
        Image.open(f"/tmp/{name}.ppm").save(f"{name}.png")


def serial_connect(filename, timeout=60):
    logf = open(filename, "w", encoding="utf-8", errors="replace")
    child = pexpect.spawn("socat", ["UNIX-CONNECT:serial.sock", "STDIO"],
                          encoding="utf-8", codec_errors="replace",
                          timeout=timeout, echo=False)
    child.logfile_read = logf
    return child, logf


def serial_login(child, user="user", password=PASSWORD, timeout=40):
    child.sendline("")
    child.expect([r"moth login:", r"login:"], timeout=timeout)
    child.sendline(user)
    # The PAM password prompt is localised (e.g. Russian after a ru install);
    # wait briefly for it instead of matching the English word.
    time.sleep(1.5)
    child.sendline(password)
    child.expect([r"user@[^\r\n]*\$ ", r"# "], timeout=30)


def serial_script(child, script, tag, timeout=40, done=r"__END_\d+__"):
    """Upload a small shell script over the serial console and run it."""
    b64 = base64.b64encode(script.encode()).decode()
    child.sendline(f"echo {b64} | base64 -d > /tmp/diag.sh")
    child.expect([r"user@[^\r\n]*\$ "], timeout=20)
    print(f"serial diag {tag}", flush=True)
    child.sendline(f"bash /tmp/diag.sh; echo __END_$?__")
    child.expect(done, timeout=timeout)


def start_vm(extra, tag):
    for f in ["qmp.sock", "serial.sock"]:
        try:
            os.remove(f)
        except FileNotFoundError:
            pass
    cmd = [
        "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "4096",
        "-display", "none", "-device", "virtio-vga", "-usb", "-device", "usb-tablet",
        "-serial", "unix:serial.sock,server=on,wait=off",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ] + extra
    print(f"starting installed VM ({tag})", flush=True)
    err = open(f"qemu-{tag}.log", "w")
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=err, stderr=subprocess.STDOUT)
    return p, err


def stop_vm(p, qerr):
    try:
        p.wait(timeout=10)
    except Exception:
        p.terminate()
        try:
            p.wait(timeout=5)
        except Exception:
            p.kill()
    qerr.close()


def install_from_iso(prefix, answers):
    sh("rm -f disk.qcow2 *.ppm *.sock")
    sh("qemu-img create -f qcow2 disk.qcow2 24G >/dev/null")
    log = open(f"{prefix}-install-serial.log", "w", encoding="utf-8", errors="replace")
    cmd = [
        "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "4096",
        "-display", "none", "-serial", "stdio", "-monitor", "none",
        "-cdrom", "moth.iso",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ]
    print(f"starting ISO install ({prefix})", flush=True)
    child = pexpect.spawn(cmd[0], cmd[1:], encoding="utf-8", codec_errors="replace", timeout=240)
    child.logfile_read = log
    try:
        child.expect([r"moth login:", r"login:"], timeout=180)
        child.sendline("user")
        child.expect([r"Password:", r"password:"], timeout=20)
        child.sendline("live")
        child.expect([r"\$ ", r"# "], timeout=40)
        print("live logged in", flush=True)
        child.sendline(answers)
        child.expect(r"\$ ", timeout=20)
        child.sendline("sudo install-to-disk --answers /tmp/answers --progress /tmp/progress >/tmp/install.out 2>&1; echo INSTALL_RC=$?")
        deadline = time.time() + 2400
        while time.time() < deadline:
            try:
                child.expect(r"INSTALL_RC=(\d+)", timeout=60)
                print("install rc:", child.match.group(1), flush=True)
                break
            except pexpect.TIMEOUT:
                print("...still installing", time.strftime("%H:%M:%S"), flush=True)
        else:
            raise RuntimeError("install timeout")
        child.expect(r"\$ ", timeout=20)
        child.sendline("cat /tmp/progress | tail -n 12; echo ---OUT---; tail -n 8 /tmp/install.out")
        time.sleep(3)
        child.sendline("sudo poweroff -f")
        time.sleep(4)
    except Exception as e:
        print("INSTALL EXC", repr(e), flush=True)
    finally:
        try:
            child.close(force=True)
        except Exception:
            pass
        log.close()
    print("install phase done", flush=True)


def answers_text(**kw):
    order = ["TARGET", "HOSTNAME", "PASSWORD", "AUTOLOGIN", "LOCALE", "LAYOUT",
             "DESKTOP", "ENABLE_SSH", "ENCRYPT", "LUKS_PASS"]
    vals = {
        "TARGET": "/dev/vda", "HOSTNAME": "moth", "PASSWORD": PASSWORD,
        "AUTOLOGIN": "1", "LOCALE": "en_US.UTF-8", "LAYOUT": "us",
        "DESKTOP": "yami", "ENABLE_SSH": "0", "ENCRYPT": "0", "LUKS_PASS": "",
    }
    vals.update(kw)
    body = "\n".join(f"{k}={vals[k]}" for k in order)
    return "cat > /tmp/answers <<'EOF'\n" + body + "\nEOF\n"


# =====================================================================
# Phase A: US layout, autologin on, Yami wizard password gate
# =====================================================================
def phase_a():
    print("\n================ PHASE A: US Yami wizard ================", flush=True)
    install_from_iso("a", answers_text())

    # first boot: inject VM-only software renderer env for sway
    p, qerr = start_vm([], "a1")
    try:
        time.sleep(3)
        child, logf = serial_connect("a-serial1.log")
        serial_login(child)
        setup = (
            "printf '%s\\n' 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' > /tmp/99-vmtest.sh\n"
            "ls -l /tmp/99-vmtest.sh\n"
            "cat /tmp/99-vmtest.sh\n"
        )
        b64 = base64.b64encode(setup.encode()).decode()
        child.sendline(f"echo {b64} | base64 -d | bash")
        child.expect([r"user@[^\r\n]*\$ "], timeout=15)
        child.sendline("sudo install -m 0644 /tmp/99-vmtest.sh /etc/profile.d/99-vmtest.sh")
        child.expect([r"\[sudo\] password for user:"], timeout=15)
        child.sendline(PASSWORD)
        child.expect([r"user@[^\r\n]*\$ "], timeout=15)
        diag = (
            "ls -l /etc/profile.d/99-vmtest.sh\n"
            "cat /etc/profile.d/99-vmtest.sh\n"
            "grep -n '^user:' /etc/passwd\n"
        )
        serial_script(child, diag, "a1")
        child.sendline("sudo -k poweroff -f; echo BYE")
        child.expect([r"\[sudo\] password for user:"], timeout=15)
        child.sendline(PASSWORD)
        time.sleep(4)
        try:
            child.close(force=True)
        except Exception:
            pass
        logf.close()
    finally:
        stop_vm(p, qerr)
    print("phase A first boot done", flush=True)

    p, qerr = start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "a2")
    qmp = None
    serial = None
    slog = None
    try:
        time.sleep(3)
        print("waiting for Yami + wizard...", flush=True)
        time.sleep(42)
        qmp = QMP("qmp.sock")
        qmp.shot("a00_hello")
        for i in range(1, 12):
            qmp.key("ret", wait=0.85)
            if i in (1, 10, 11):
                time.sleep(0.7)
                qmp.shot(f"a{i:02d}_step{i}")
        time.sleep(1.0)
        qmp.shot("a12_modules")

        # Drive clicks through sway IPC from the serial shell. QMP button
        # events were routed to the fullscreen dim layer surface even though
        # hover motion hit the settings surface, so use sway 1.8's
        # "seat <name> cursor set/press/release" commands instead.
        serial, slog = serial_connect("a-serial2.log")
        serial_login(serial)
        serial.sendline(
            "export XDG_RUNTIME_DIR=/run/user/1000 "
            "SWAYSOCK=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1); "
            "echo SWAYSOCK=$SWAYSOCK; swaymsg -t get_version"
        )
        serial.expect([r"user@[^\r\n]*\$ "], timeout=20)
        print("sway IPC ready", flush=True)

        def sway(cmd, wait=0.6):
            print("swaymsg:", cmd, flush=True)
            serial.sendline(f"swaymsg '{cmd}'")
            serial.expect([r"user@[^\r\n]*\$ "], timeout=15)
            time.sleep(wait)

        def sway_click(x, y):
            print(f"sway click {x},{y}", flush=True)
            sway(f"seat seat0 cursor set {x} {y}", 0.6)
            sway("seat seat0 cursor press button1", 0.2)
            sway("seat seat0 cursor release button1", 0.6)

        # hover, then click directly on the yami-greet row (col 1, row 2)
        sway("seat seat0 cursor set 655 376", 1.2)
        time.sleep(0.5)
        qmp.shot("a13_modules_hover")
        sway_click(657, 378)
        time.sleep(1.2)
        qmp.shot("a14_modules_toggled")
        # click the sudo password field that appears under the module rows
        sway_click(455, 481)
        time.sleep(0.4)
        qmp.shot("a15_field_focus")
        qmp.type_text(WRONG)
        time.sleep(0.6)
        qmp.shot("a16_wrong_typed")
        qmp.key("ret", wait=0.5)
        time.sleep(3.0)
        qmp.shot("a17_wrong_result")
        qmp.type_text(PASSWORD)
        time.sleep(0.6)
        qmp.shot("a18_correct_typed")
        qmp.key("ret", wait=0.5)
        time.sleep(2.0)
        qmp.shot("a19_correct_2s")
        time.sleep(10)
        qmp.shot("a20_correct_12s")
        time.sleep(20)
        qmp.shot("a21_correct_32s")
        time.sleep(20)
        qmp.shot("a22_correct_52s")

        # serial diagnostics (same shell)
        diag = r"""echo __DIAG__
id
echo ---PS---
ps -eo pid,ppid,user,comm,args | grep -E 'yami|sudo|install|git|askpass' | grep -v grep
echo ---RUNTIME---
ls -la /run/user/1000 /run/user/1000/yami-askpass* 2>&1
echo ---CACHE---
ls -la /home/user/.cache/yami 2>&1
echo ---INSTALLLOG---
tail -n 25 /home/user/.cache/yami/install.log 2>&1
echo ---SHELLJSON---
head -c 900 /home/user/.config/yami/shell.json 2>&1
echo
echo ---SWAYCFG---
grep -n -E 'xkb|keyboard|yami' /home/user/.config/sway/config 2>&1 | head -n 20
echo ---SYS---
cat /etc/default/keyboard
echo __DONE__
"""
        serial_script(serial, diag, "a2", timeout=30)
        time.sleep(1)
    except Exception:
        import traceback
        traceback.print_exc()
        print("PHASE A EXC", flush=True)
    finally:
        if qmp:
            try:
                qmp.shot("a99_final")
            except Exception:
                pass
        try:
            if serial:
                serial.close(force=True)
        except Exception:
            pass
        try:
            if slog:
                slog.close()
        except Exception:
            pass
        stop_vm(p, qerr)
    print("phase A done", flush=True)


# =====================================================================
# Phase B: ru layout, autologin off, console login + Yami/sway layout
# =====================================================================
def phase_b():
    print("\n================ PHASE B: ru layout, no autologin ================", flush=True)
    install_from_iso("b", answers_text(AUTOLOGIN="0", LOCALE="ru_RU.UTF-8", LAYOUT="ru"))

    # boot 1: installed system with tty1 login prompt
    p, qerr = start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "b1")
    qmp = None
    try:
        time.sleep(3)
        print("waiting for tty1 login prompt...", flush=True)
        time.sleep(35)
        qmp = QMP("qmp.sock")
        qmp.shot("b00_tty1_login")
        # type user / MothPass123 using US physical key positions
        qmp.type_text("user")
        qmp.key("ret", wait=0.8)
        time.sleep(1.0)
        qmp.shot("b01_tty1_after_user")
        qmp.type_text(PASSWORD)
        qmp.key("ret", wait=0.8)
        time.sleep(3.0)
        qmp.shot("b02_tty1_after_password")

        serial, slog = serial_connect("b-serial1.log")
        serial_login(serial, user="user", password=PASSWORD)
        diag = r"""echo __DIAG__
id
echo ---KEYBOARD---
cat /etc/default/keyboard
echo ---LOCALE---
cat /etc/default/locale
echo ---INSTALLED---
ls -l /etc/moth /etc/systemd/system/getty@tty1.service.d 2>&1
echo ---LOCALECTL---
localectl status 2>&1
echo ---CONSOLE---
ls -la /etc/console-setup 2>&1 | head -n 12
echo __DONE__
"""
        serial_script(serial, diag, "b1", timeout=25)

        # prepare the next boot: VM renderer env, marker + autologin for Yami
        setup = """#!/bin/bash
echo 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' > /etc/profile.d/99-vmtest.sh
touch /etc/moth/installed
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<'EOF'
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin user --noclear %I $TERM
EOF
"""
        b64 = base64.b64encode(setup.encode()).decode()
        serial.sendline(f"echo {b64} | base64 -d > /tmp/setup.sh")
        serial.expect([r"user@[^\r\n]*\$ "], timeout=10)
        serial.sendline("sudo -S bash /tmp/setup.sh")
        try:
            serial.expect(r"\[sudo\] password for user:", timeout=10)
            serial.sendline(PASSWORD)
        except Exception:
            pass
        serial.expect([r"user@[^\r\n]*\$ "], timeout=20)
        serial.sendline("cat /etc/systemd/system/getty@tty1.service.d/autologin.conf; cat /etc/profile.d/99-vmtest.sh; sudo -k poweroff -f; echo BYE")
        time.sleep(4)
        try:
            serial.close(force=True)
        except Exception:
            pass
        if slog:
            slog.close()
    except Exception:
        import traceback
        traceback.print_exc()
        print("PHASE B boot1 EXC", flush=True)
    finally:
        if qmp:
            try:
                qmp.shot("b99_boot1_final")
            except Exception:
                pass
        stop_vm(p, qerr)
    print("phase B first boot done", flush=True)

    # boot 2: Yami autostart with /etc/default/keyboard=ru
    p, qerr = start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "b2")
    qmp = None
    serial = None
    slog = None
    try:
        time.sleep(3)
        print("waiting for Yami on tty1...", flush=True)
        time.sleep(42)
        qmp = QMP("qmp.sock")
        qmp.shot("b10_yami_ru_config")
        serial, slog = serial_connect("b-serial2.log")
        serial_login(serial, user="user", password=PASSWORD)
        diag = r"""echo __DIAG__
id
echo ---KEYBOARD---
cat /etc/default/keyboard
echo ---XKB_ENV---
pid=$(pgrep -u user -x sway | head -n1)
echo sway_pid=$pid
tr '\0' '\n' < /proc/$pid/environ | grep -E '^(XKB_|XDG_SESSION|WAYLAND|DISPLAY)'
echo ---SWAY_INPUTS---
export XDG_RUNTIME_DIR=/run/user/1000
s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1)
echo SWAYSOCK=$s
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | head -c 3000
echo
echo ---YAMI_CFG---
head -c 600 /home/user/.config/yami/shell.json 2>&1
echo
echo ---SWITCH_TEST_RU---
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_layout "ru"' 2>&1
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout' | head -n 6
echo ---SWITCH_TEST_US_VARIANT---
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_layout "us"' 2>&1
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_variant ""' 2>&1
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_options ""' 2>&1
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout' | head -n 6
echo __DONE__
"""
        serial_script(serial, diag, "b2", timeout=40)
        time.sleep(1)
        qmp.shot("b11_yami_after_switch")
    except Exception:
        import traceback
        traceback.print_exc()
        print("PHASE B boot2 EXC", flush=True)
    finally:
        if qmp:
            try:
                qmp.shot("b99_final")
            except Exception:
                pass
        try:
            if serial:
                serial.close(force=True)
        except Exception:
            pass
        try:
            if slog:
                slog.close()
        except Exception:
            pass
        stop_vm(p, qerr)
    print("phase B done", flush=True)


if __name__ == "__main__":
    phase_a()
    if "--phase-a-only" not in sys.argv:
        phase_b()
    print("ALL REPRO DONE", flush=True)
