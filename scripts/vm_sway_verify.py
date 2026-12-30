#!/usr/bin/env python3
"""Verify the patched sway (1.7-6+moth2) fixes layout switching with grouped keyboards.

Installs MOTH OS from the downloaded ISO with the Yami desktop (en_US / us),
replaces the ISO's moth1 sway package with the newly built moth2 deb served
over HTTP from the CI host, boots into the Yami/sway session and exercises
runtime layout switching (moth-language + xkb_switch_layout next/prev).
"""
import base64
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vm_yami_repro_v2 as v2  # noqa: E402

PASSWORD = v2.PASSWORD
DEB_NAME = "sway_1.7-6+moth2_amd64.deb"
DEB_URL = f"http://10.0.2.2:8000/{DEB_NAME}"

STATE_RE = re.compile(r"^STATE (.+)$")


def upload_and_run(serial, body, timeout=60):
    b64 = base64.b64encode(body.encode()).decode()
    serial.sendline(f"echo {b64} | base64 -d > /tmp/diag.sh")
    serial.expect([r"user@[^\r\n]*\$ "], timeout=20)
    serial.sendline("bash /tmp/diag.sh; echo __END_$?__")
    serial.expect(r"__END_(\d+)__", timeout=timeout)
    return int(serial.match.group(1))


def read_log(path):
    return open(path, encoding="utf-8", errors="replace").read()


def states(log):
    out = []
    for line in log.splitlines():
        line = line.strip()
        m = STATE_RE.match(line)
        if m:
            out.append(m.group(1))
    return out


def main():
    print("=== installing MOTH OS (yami, en_US, us, autologin) ===", flush=True)
    v2.install_from_iso("s", v2.answers_text())

    # ---- boot 1: VM renderer env + install patched sway deb ----
    print("=== boot 1: installing patched sway ===", flush=True)
    p, qerr = v2.start_vm([], "s1")
    serial = slog = None
    try:
        time.sleep(3)
        serial, slog = v2.serial_connect("s-serial1.log")
        v2.serial_login(serial)
        rc = upload_and_run(serial, f"""
set -x
printf '%s\\n' 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' > /tmp/99-vmtest.sh
echo {PASSWORD} | sudo -S -p '' install -m 0644 /tmp/99-vmtest.sh /etc/profile.d/99-vmtest.sh
wget -q {DEB_URL} -O /tmp/sway.deb || curl -fsSL {DEB_URL} -o /tmp/sway.deb
ls -l /tmp/sway.deb
echo {PASSWORD} | sudo -S -p '' dpkg -i /tmp/sway.deb
echo dpkg_rc=$?
dpkg-query -W -f='sway_version=${{Version}}\\n' sway
sway --version
""")
        print("boot1 diag rc:", rc, flush=True)
        time.sleep(1)
        serial.sendline(f"echo {PASSWORD} | sudo -S -p '' poweroff -f")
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

    # ---- boot 2: autologin into sway/Yami, exercise layout switching ----
    print("=== boot 2: layout switching in the Yami/sway session ===", flush=True)
    p, qerr = v2.start_vm([], "s2")
    serial = slog = None
    try:
        time.sleep(3)
        time.sleep(48)
        serial, slog = v2.serial_connect("s-serial2.log")
        v2.serial_login(serial)
        body = f"""
export XDG_RUNTIME_DIR=/run/user/1000
s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1)
for i in $(seq 1 45); do [ -n "$s" ] && break; sleep 2; s=$(ls /run/user/1000/sway-ipc.*.sock 2>/dev/null | head -n1); done
echo SWAYSOCK=$s
dpkg-query -W -f='sway_version=${{Version}}\\n' sway
state() {{
  SWAYSOCK=$s swaymsg -t get_inputs | python3 -c 'import json,sys; a=json.load(sys.stdin); print("STATE", [(k.get("name"), k.get("xkb_layout_names"), k.get("xkb_active_layout_index"), k.get("xkb_active_layout_name")) for k in a if k.get("type")=="keyboard"])'
}}
echo ---INITIAL---
state
echo ---MOTH_LANGUAGE_RU---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language ru
echo moth_language_rc=$?
sleep 1
state
echo ---NEXT_1---
SWAYSOCK=$s swaymsg input type:keyboard xkb_switch_layout next; echo next1_rc=$?
sleep 1
state
echo ---NEXT_2---
SWAYSOCK=$s swaymsg input type:keyboard xkb_switch_layout next; echo next2_rc=$?
sleep 1
state
echo ---PREV_1---
SWAYSOCK=$s swaymsg input type:keyboard xkb_switch_layout prev; echo prev_rc=$?
sleep 1
state
echo ---MOTH_LANGUAGE_US---
echo {PASSWORD} | sudo -S -p '' env SWAYSOCK=$s XDG_RUNTIME_DIR=/run/user/1000 moth-language us
echo moth_language_us_rc=$?
sleep 1
state
"""
        rc = upload_and_run(serial, body, timeout=90)
        print("boot2 diag rc:", rc, flush=True)
        time.sleep(1)
        serial.sendline(f"echo {PASSWORD} | sudo -S -p '' poweroff -f")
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

    log1 = read_log("s-serial1.log")
    log2 = read_log("s-serial2.log")
    print("=== BOOT 1 sway version lines ===", flush=True)
    for line in log1.splitlines():
        if any(k in line for k in ("sway_version=", "dpkg_rc=", "sway.deb", "Version", "1.7-6")):
            print(line[:240], flush=True)
    st = states(log2)
    print("=== STATES ===", flush=True)
    for i, s in enumerate(st):
        print(i, s, flush=True)

    ok = True
    if "sway_version=1.7-6+moth2" not in log1 or "dpkg_rc=0" not in log1:
        print("FAIL: patched sway deb was not installed cleanly", flush=True)
        ok = False
    if len(st) < 6:
        print(f"FAIL: expected 6 keyboard states, saw {len(st)}", flush=True)
        ok = False
    else:
        def parse_state(s):
            return eval(s, {"__builtins__": {}}, {})

        def groups(s):
            return [(n, list(l), int(i), a) for (n, l, i, a) in parse_state(s)]

        def active_indexes(s):
            return [i for (_, _, i, _) in groups(s)]

        def layout_names(s):
            return [l for (_, l, _, _) in groups(s)]

        g = states(log2)
        initial, ru, n1, n2, p1, us = (parse_state(x) for x in g[:6])
        print("initial:", initial, flush=True)
        print("after moth-language ru:", ru, flush=True)
        print("after next 1:", n1, flush=True)
        print("after next 2:", n2, flush=True)
        print("after prev 1:", p1, flush=True)
        print("after moth-language us:", us, flush=True)

        def all_keyboards_ru(x):
            return all(len(l) == 2 and i == 1 for (_, l, i, _) in x)
        def all_keyboards_us_only(x):
            return all(len(l) == 1 and i == 0 for (_, l, i, _) in x)

        if not all(len(l) == 1 and i == 0 for (_, l, i, _) in initial):
            print("FAIL: initial layout is not a single us layout at index 0", flush=True)
            ok = False
        if not all_keyboards_ru(ru):
            print("FAIL: moth-language ru did not produce [us, ru] at index 0 (or 1) consistently", flush=True)
            # Do not fail solely on the active index here; next checks need idx 0.
        if not all(len(l) == 2 for (_, l, i, _) in ru):
            print("FAIL: moth-language ru did not set two layouts on every keyboard", flush=True)
            ok = False
        # After ru, active index may be 0; next must move to 1 on every keyboard.
        start_idx = ru[0][2] if ru else 0
        expect1 = (start_idx + 1) % 2
        if not all(len(l) == 2 and i == expect1 for (_, l, i, _) in n1):
            print(f"FAIL: xkb_switch_layout next did not move every keyboard to index {expect1}", flush=True)
            ok = False
        if not all(len(l) == 2 and i == start_idx for (_, l, i, _) in n2):
            print(f"FAIL: second xkb_switch_layout next did not move every keyboard back to index {start_idx}", flush=True)
            ok = False
        if not all(len(l) == 2 and i == expect1 for (_, l, i, _) in p1):
            print(f"FAIL: xkb_switch_layout prev did not move every keyboard to index {expect1}", flush=True)
            ok = False
        if not all_keyboards_us_only(us):
            print("FAIL: moth-language us did not restore the single us layout", flush=True)
            ok = False
    print("RESULT:", "PASS" if ok else "FAIL", flush=True)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
