#!/usr/bin/env python3
"""Debug why `moth-language` does not update sway's keyboard layout at runtime."""
import base64
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vm_yami_repro_v2 as v2  # noqa: E402

PASSWORD = v2.PASSWORD


def main():
    print("=== install en_US / us / yami (autologin) ===", flush=True)
    v2.install_from_iso("d", v2.answers_text())

    # ---- boot 1: VM-only pixman renderer ----
    p, qerr = v2.start_vm([], "d1")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = v2.serial_connect("d-serial1.log")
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
        serial.sendline("sudo -k poweroff -f; echo BYE")
        time.sleep(4)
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
        v2.stop_vm(p, qerr)

    # ---- boot 2: autologin into sway/Yami, debug layout updates ----
    p, qerr = v2.start_vm([], "d2")
    serial = slog = None
    try:
        time.sleep(3)
        time.sleep(46)
        serial, slog = v2.serial_connect("d-serial2.log")
        v2.serial_login(serial)
        diag = "echo __DIAG__\n" + r"""export XDG_RUNTIME_DIR=/run/user/1000
s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1)
echo SWAYSOCK=$s
echo ---SCRIPT---
ls -l /usr/bin/moth-language
grep -n -B2 -A6 'swaymsg -s' /usr/bin/moth-language
echo ---INPUTS0---
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---DIRECT_USER_PLAIN---
SWAYSOCK=$s swaymsg input type:keyboard xkb_layout us,ru 2>&1; echo rc=$?
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---DIRECT_USER_QUOTED---
SWAYSOCK=$s swaymsg input type:keyboard xkb_layout '"us,ru"' 2>&1; echo rc=$?
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---DIRECT_USER_OPTIONS---
SWAYSOCK=$s swaymsg input type:keyboard xkb_options '"grp:alt_shift_toggle"' 2>&1; echo rc=$?
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---DIRECT_ROOT---
echo PASSWORD | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 swaymsg -s "$s" input type:keyboard xkb_layout '"de"' 2>&1; echo rc=$?
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---MOTH_TRACE---
echo PASSWORD | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 bash -x /usr/bin/moth-language en_US.UTF-8 ru 2>&1 | grep -E 'swaymsg|SWAYSOCK|socks|sock=|apply_runtime|setxkb|setupcon|^\+ local|^\+.*input' | head -n 60
echo ---AFTER_MOTH---
cat /etc/default/keyboard
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---DIRECT_USER_ANYID---
SWAYSOCK=$s swaymsg input type:keyboard xkb_layout '"us,ru"' 2>&1; echo rc=$?
echo ---DIRECT_USER_TYPE---
SWAYSOCK=$s swaymsg input '*' xkb_layout '"us,ru"' 2>&1; echo rc=$?
sleep 1
SWAYSOCK=$s swaymsg -t get_inputs 2>&1 | grep -E 'xkb_layout_names|xkb_active_layout_name|xkb_options' | head -n 8
echo ---SWAY_LOG---
journalctl --user -n 20 --no-pager 2>&1 | tail -n 10
echo __DONE__
""".replace("PASSWORD", PASSWORD)
        v2.serial_script(serial, diag, "d2", timeout=60)
        time.sleep(1)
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
        v2.stop_vm(p, qerr)
    print("LAYOUT DEBUG DONE", flush=True)


if __name__ == "__main__":
    main()
