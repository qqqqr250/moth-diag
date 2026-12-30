#!/usr/bin/env python3
"""MOTH OS 13 diagnostic: Yami v4 + unified keyboard layout end-to-end.

Phase A: en_US / us, autologin=1, Yami. Fresh install pulls upstream Yami
         main (now v4.0.0) through install-to-disk; check install artifacts,
         wizard keyboard flow, sway input layout, sudo askpass password gate
         and runtime layout changes via moth-language.
Phase B: ru_RU / ru (normalized to us,ru + Alt+Shift), autologin=0, Yami.
         Check tty1 console login with Latin password, /etc/default/keyboard,
         console keymap, then autologin into sway/Yami and verify XKB env,
         sway input layouts and layout switching.
"""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vm_yami_repro_v2 as v2  # noqa: E402

PASSWORD = v2.PASSWORD


def diag_script(body):
    return "echo __DIAG__\n" + body + "\necho __DONE__\n"


def phase_a():
    print("\n================ PHASE A: US + Yami (v4) wizard ================", flush=True)
    v2.install_from_iso("a", v2.answers_text())

    # ---- boot 1: serial setup (pixman renderer for QEMU, collect state) ----
    p, qerr = v2.start_vm([], "a1")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = v2.serial_connect("a-serial1.log")
        v2.serial_login(serial)
        setup = (
            "printf '%s\\n' 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' > /tmp/99-vmtest.sh\n"
            "sudo -S -p '' install -m 0644 /tmp/99-vmtest.sh /etc/profile.d/99-vmtest.sh\n"
        )
        b64 = base64.b64encode(setup.encode()).decode()
        serial.sendline(f"echo {b64} | base64 -d > /tmp/setup.sh")
        serial.expect([r"user@[^\r\n]*\$ "], timeout=15)
        serial.sendline("sudo -S -p '' bash /tmp/setup.sh")
        time.sleep(1.0)
        serial.sendline(PASSWORD)
        serial.expect([r"user@[^\r\n]*\$ "], timeout=20)
        print("setup done", flush=True)
        diag = diag_script(r"""id
echo ---KEYBOARD---
cat /etc/default/keyboard
echo /etc/default/locale
cat /etc/default/locale
echo ---INSTALLED---
ls -l /etc/moth /etc/systemd/system/getty@tty1.service.d 2>&1
echo ---YAMI_VERSION---
cat /home/user/.local/share/yami/src/VERSION 2>&1
git -C /home/user/.local/share/yami/src describe --tags --always 2>&1
ls -l /home/user/.local/bin/ 2>&1 | head -n 25
echo ---PORTALS---
ls -l /home/user/.local/share/xdg-desktop-portal/portals /home/user/.local/share/dbus-1/services /home/user/.config/xdg-desktop-portal 2>&1
cat /home/user/.config/xdg-desktop-portal/sway-portals.conf 2>&1
echo ---INSTALL_LOG---
tail -n 30 /home/user/.cache/yami/install.log 2>&1
echo ---STATE---
ls -la /home/user/.local/state/yami 2>&1
cat /home/user/.local/state/yami/install.json 2>&1
echo
echo ---SHELLJSON---
head -c 400 /home/user/.config/yami/shell.json 2>&1
echo
echo ---SWAYCFG---
sed -n '1,30p' /home/user/.config/sway/config 2>&1
""")
        v2.serial_script(serial, diag, "a1", timeout=40)
        serial.sendline("sudo -k poweroff -f; echo BYE")
        time.sleep(4)
    except Exception:
        import traceback
        traceback.print_exc()
        print("PHASE A boot1 EXC", flush=True)
    finally:
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        v2.stop_vm(p, qerr)
    print("phase A first boot done", flush=True)

    # ---- boot 2: autologin into sway/Yami; advance wizard by keyboard ----
    p, qerr = v2.start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "a2")
    qmp = serial = slog = None
    try:
        time.sleep(3)
        print("waiting for Yami + wizard...", flush=True)
        time.sleep(46)
        qmp = v2.QMP("qmp.sock")
        qmp.shot("a00_desktop_before_wizard")
        for i in range(1, 9):
            qmp.key("ret", wait=1.0)
            qmp.shot(f"a{i:02d}_after_enter")
        time.sleep(1.0)
        qmp.shot("a09_desktop_after_wizard")

        serial, slog = v2.serial_connect("a-serial2.log")
        v2.serial_login(serial)
        diag = diag_script(f"""echo ---PS---
ps -eo pid,ppid,user,comm,args | grep -E 'sway|yami|xdg-desktop-portal-gtk|xdg-desktop-portal-wlr' | grep -v grep | head -n 20
export XDG_RUNTIME_DIR=/run/user/1000
s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1)
echo SWAYSOCK=$s
echo ---SWAY_VERSION---
SWAYSOCK=$s swaymsg -t get_version 2>&1 | head -c 500
echo
echo ---SWAY_INPUTS---
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | head -c 3500
echo
echo ---XKB_ENV---
pid=$(pgrep -u user -x sway | head -n1)
echo sway_pid=$pid
tr '\\0' '\\n' < /proc/$pid/environ | grep -E '^(XKB_|XDG_SESSION|WAYLAND|DISPLAY|SWAYSOCK)'
echo ---YAMI_CFG---
grep -n -E 'kbLayout|kbVariant|kbSwitch|"lang"' /home/user/.config/yami/shell.json 2>&1 | head -n 10
echo ---SUDO_ASKPASS---
printf '#!/bin/sh\\necho {PASSWORD}\\n' > /tmp/ask.sh
chmod 700 /tmp/ask.sh
SUDO_ASKPASS=/tmp/ask.sh sudo -k -A true </dev/null; echo "sudo_askpass_correct_rc=$?"
printf '#!/bin/sh\\necho WrongPass1\\n' > /tmp/askw.sh
chmod 700 /tmp/askw.sh
SUDO_ASKPASS=/tmp/askw.sh sudo -k -A true </dev/null 2>/dev/null; echo "sudo_askpass_wrong_rc=$?"
echo ---RUNTIME_LAYOUT_RU---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language en_US.UTF-8 ru
echo "moth_language_ru_rc=$?"
cat /etc/default/keyboard
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
echo ---RUNTIME_LAYOUT_US---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language en_US.UTF-8 us
echo "moth_language_us_rc=$?"
cat /etc/default/keyboard
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
""")
        v2.serial_script(serial, diag, "a2", timeout=50)
        time.sleep(1)
    except Exception:
        import traceback
        traceback.print_exc()
        print("PHASE A boot2 EXC", flush=True)
    finally:
        if qmp:
            try:
                qmp.shot("a99_final")
            except Exception:
                pass
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        v2.stop_vm(p, qerr)
    print("phase A done", flush=True)


def phase_b():
    print("\n================ PHASE B: ru layout, no autologin ================", flush=True)
    v2.install_from_iso("b", v2.answers_text(AUTOLOGIN="0", LOCALE="ru_RU.UTF-8", LAYOUT="ru"))

    # ---- boot 1: tty1 console login with Latin password ----
    p, qerr = v2.start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "b1")
    qmp = serial = slog = None
    try:
        time.sleep(3)
        print("waiting for tty1 login prompt...", flush=True)
        time.sleep(38)
        qmp = v2.QMP("qmp.sock")
        qmp.shot("b00_tty1_login")
        qmp.type_text("user")
        qmp.key("ret", wait=0.8)
        time.sleep(1.0)
        qmp.shot("b01_tty1_after_user")
        qmp.type_text(PASSWORD)
        qmp.key("ret", wait=0.8)
        time.sleep(3.5)
        qmp.shot("b02_tty1_after_password")

        serial, slog = v2.serial_connect("b-serial1.log")
        v2.serial_login(serial, user="user", password=PASSWORD)
        setup = """#!/bin/bash
printf 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1\\n' > /etc/profile.d/99-vmtest.sh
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
        serial.sendline("sudo -S -p '' bash /tmp/setup.sh")
        # -S with an empty prompt (-p '') prints nothing, and the system locale
        # is Russian here, so never wait for an English sudo prompt: feed the
        # password to stdin after a short pause, then wait for the shell.
        time.sleep(1.0)
        serial.sendline(PASSWORD)
        serial.expect([r"user@[^\r\n]*\$ "], timeout=20)
        print("setup done", flush=True)
        diag = diag_script(r"""echo ---KEYBOARD---
cat /etc/default/keyboard
echo ---LOCALE---
cat /etc/default/locale
echo ---WHO---
who
echo ---LOCALECTL---
localectl status 2>&1
echo ---CONSOLE---
ls -la /etc/console-setup/ 2>&1 | head -n 20
cat /etc/vconsole.conf 2>&1
echo ---YAMI_VERSION---
cat /home/user/.local/share/yami/src/VERSION 2>&1
git -C /home/user/.local/share/yami/src describe --tags --always 2>&1
echo ---MOTH_INSTALLED---
ls -l /etc/moth /etc/systemd/system/getty@tty1.service.d 2>&1
""")
        v2.serial_script(serial, diag, "b1", timeout=30)
        serial.sendline("sudo -k poweroff -f; echo BYE")
        time.sleep(4)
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
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        v2.stop_vm(p, qerr)
    print("phase B first boot done", flush=True)

    # ---- boot 2: autologin into sway/Yami with us,ru ----
    p, qerr = v2.start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "b2")
    qmp = serial = slog = None
    try:
        time.sleep(3)
        print("waiting for Yami on tty1...", flush=True)
        time.sleep(46)
        qmp = v2.QMP("qmp.sock")
        qmp.shot("b10_yami_ru_config")
        serial, slog = v2.serial_connect("b-serial2.log")
        v2.serial_login(serial, user="user", password=PASSWORD)
        diag = diag_script(f"""echo ---KEYBOARD---
cat /etc/default/keyboard
echo ---WHO---
who
echo ---PS---
ps -eo pid,user,comm,args | grep -E 'sway|yami' | grep -v grep | head -n 15
export XDG_RUNTIME_DIR=/run/user/1000
s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1)
echo SWAYSOCK=$s
echo ---XKB_ENV---
pid=$(pgrep -u user -x sway | head -n1)
echo sway_pid=$pid
tr '\\0' '\\n' < /proc/$pid/environ | grep -E '^(XKB_|XDG_SESSION|WAYLAND|DISPLAY|SWAYSOCK)'
echo ---SWAY_INPUTS---
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | head -c 3500
echo
echo ---SWITCH_NEXT---
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_switch_layout next' 2>&1
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
echo ---SWITCH_PREV---
SWAYSOCK=$s swaymsg 'input type:keyboard xkb_switch_layout prev' 2>&1
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
echo ---RUNTIME_LAYOUT_DE---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language ru_RU.UTF-8 de
echo "moth_language_de_rc=$?"
cat /etc/default/keyboard
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
echo ---RUNTIME_LAYOUT_RU---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language ru_RU.UTF-8 ru
echo "moth_language_ru_rc=$?"
cat /etc/default/keyboard
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | python3 -c 'import json,sys; a=json.load(sys.stdin); [print("KB", k.get("name"), "layouts=", k.get("xkb_layout_names"), "idx=", k.get("xkb_active_layout_index"), "active=", k.get("xkb_active_layout_name"), "variant=", repr(k.get("xkb_variant")), "options=", repr(k.get("xkb_options"))) for k in a if k.get("type")=="keyboard"]'
echo ---YAMI_CFG---
grep -n -E 'kbLayout|kbVariant|kbSwitch' /home/user/.config/yami/shell.json 2>&1 | head -n 10
""")
        v2.serial_script(serial, diag, "b2", timeout=50)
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
        for c in (serial, slog):
            if c:
                try:
                    c.close(force=True)
                except Exception:
                    pass
        v2.stop_vm(p, qerr)
    print("phase B done", flush=True)


if __name__ == "__main__":
    phase_a()
    if "--phase-a-only" not in sys.argv:
        phase_b()
    print("ALL DIAG DONE", flush=True)
