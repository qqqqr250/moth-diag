#!/usr/bin/env python3
import os, sys, time, socket, json, subprocess, shutil, pexpect

PASSWORD = "MothPass123"
WRONG = "WrongPass1"

def sh(cmd, check=True):
    print("+", cmd, flush=True)
    return subprocess.run(cmd, shell=True, check=check)

def convert(name):
    subprocess.run(["python3", "-c", f"from PIL import Image; im=Image.open('/tmp/{name}.ppm'); im.save('{name}.png')"], check=False)

class QMP:
    def __init__(self, path):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(path)
        self.f = self.s.makefile("rwb")
        self.cmd("qmp_capabilities")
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
    def click(self, x, y, sw=1280, sh=800):
        print(f"click {x},{y}", flush=True)
        self.move(x, y, sw, sh)
        time.sleep(0.25)
        self.cmd("input-send-event", {"events": [
            {"type": "btn", "data": {"down": True, "button": "left"}},
        ]})
        time.sleep(0.12)
        self.cmd("input-send-event", {"events": [
            {"type": "btn", "data": {"down": False, "button": "left"}},
        ]})
        time.sleep(0.2)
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
        time.sleep(0.1)
        shutil.copy(f"/tmp/{name}.ppm", f"{name}.ppm")
        convert(name)

# ---------- phase 1: install from ISO ----------
sh("rm -f disk.qcow2 install-serial.log qmp.sock serial.sock *.ppm *.png *.log")
sh("qemu-img create -f qcow2 disk.qcow2 24G >/dev/null")
LOG = open("install-serial.log", "w", encoding="utf-8", errors="replace")
cmd = [
    "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "4096",
    "-display", "none", "-serial", "stdio", "-monitor", "none",
    "-cdrom", "moth.iso",
    "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
    "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
    "-no-reboot",
]
print("starting ISO", flush=True)
child = pexpect.spawn(cmd[0], cmd[1:], encoding="utf-8", codec_errors="replace", timeout=240)
child.logfile_read = LOG
try:
    child.expect([r"moth login:", r"login:"], timeout=180)
    child.sendline("user")
    child.expect([r"Password:", r"password:"], timeout=20)
    child.sendline("live")
    child.expect([r"\$ ", r"# "], timeout=40)
    print("live logged in", flush=True)
    answers = f"""cat > /tmp/answers <<'EOF'
TARGET=/dev/vda
HOSTNAME=moth
PASSWORD={PASSWORD}
AUTOLOGIN=1
LOCALE=en_US.UTF-8
LAYOUT=us
DESKTOP=yami
ENABLE_SSH=0
ENCRYPT=0
LUKS_PASS=
EOF
"""
    child.sendline(answers)
    child.expect(r"\$ ", timeout=15)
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
    child.sendline("cat /tmp/progress; echo ---INSTALL-OUT---; tail -n 20 /tmp/install.out")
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
    LOG.close()
print("install phase done", flush=True)

def start_vm(extra, tag):
    for f in ["qmp.sock", "serial.sock"]:
        try: os.remove(f)
        except FileNotFoundError: pass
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

# ---------- phase 2: first boot, configure VM-only renderer env ----------
p, qerr = start_vm([], "1")
try:
    time.sleep(3)
    logf = open("serial1.log", "w", encoding="utf-8", errors="replace")
    child = pexpect.spawn("socat", ["UNIX-CONNECT:serial.sock", "STDIO"], encoding="utf-8", codec_errors="replace", timeout=90, echo=False)
    child.logfile_read = logf
    child.expect([r"moth login:", r"login:"], timeout=120)
    print("first boot: got serial login prompt", flush=True)
    child.sendline("user")
    child.expect([r"Password:", r"password:"], timeout=20)
    child.sendline(PASSWORD)
    child.expect([r"\$ ", r"# "], timeout=30)
    print("first boot: serial login OK", flush=True)
    child.sendline("echo 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' | sudo tee /etc/profile.d/99-vmtest.sh")
    try:
        child.expect([r"\[sudo\] password for user:", r"Password:"], timeout=15)
        child.sendline(PASSWORD)
    except Exception:
        pass
    child.expect([r"\$ ", r"# "], timeout=20)
    child.sendline("cat /etc/profile.d/99-vmtest.sh; sudo -k poweroff -f; echo BYE")
    time.sleep(3)
    try: child.close(force=True)
    except Exception: pass
    logf.close()
finally:
    qerr.close()
    try:
        p.wait(timeout=25)
    except Exception:
        p.terminate()
        try: p.wait(timeout=5)
        except Exception: p.kill()
print("first boot done", flush=True)

# ---------- phase 3: second boot, drive Yami wizard via QMP ----------
p, qerr = start_vm(["-qmp", "unix:qmp.sock,server=on,wait=off"], "2")
qmp = None
serial = None
slog = None
try:
    time.sleep(3)
    print("waiting for Yami + wizard...", flush=True)
    time.sleep(42)
    qmp = QMP("qmp.sock")
    qmp.shot("w00_hello")
    # advance through welcome steps to modules: 11 Enter presses
    for i in range(1, 12):
        qmp.key("ret", wait=0.85)
        if i in (1, 10, 11):
            time.sleep(0.7)
            qmp.shot(f"w{i:02d}_step{i}")
    time.sleep(1.0)
    qmp.shot("w12_modules")
    # click yami-greet module (col 1, row 2): needs root
    qmp.click(800, 380)
    time.sleep(1.2)
    qmp.shot("w13_modules_toggled")
    # click password field (y=460..490) and type wrong password
    qmp.click(450, 475)
    time.sleep(0.4)
    qmp.type_text(WRONG)
    time.sleep(0.5)
    qmp.shot("w14_typed_wrong")
    qmp.key("ret", wait=0.5)
    time.sleep(2.5)
    qmp.shot("w15_after_wrong")
    # field should be empty and focused; type correct password
    qmp.type_text(PASSWORD)
    time.sleep(0.5)
    qmp.shot("w16_typed_correct")
    qmp.key("ret", wait=0.5)
    time.sleep(2.0)
    qmp.shot("w17_after_correct_2s")
    time.sleep(8)
    qmp.shot("w18_after_correct_10s")
    # inspect via serial login on ttyS0
    logf = open("serial2.log", "w", encoding="utf-8", errors="replace")
    serial = pexpect.spawn("socat", ["UNIX-CONNECT:serial.sock", "STDIO"], encoding="utf-8", codec_errors="replace", timeout=60, echo=False)
    serial.logfile_read = logf
    serial.expect([r"moth login:", r"login:"], timeout=30)
    serial.sendline("user")
    serial.expect([r"Password:", r"password:"], timeout=15)
    serial.sendline(PASSWORD)
    serial.expect([r"\$ ", r"# "], timeout=20)
    serial.sendline("id; echo ---PS---; ps -eo pid,ppid,user,comm,args | grep -E 'yami|sudo|install|git' | grep -v grep; echo ---RUNTIME---; ls -la /run/user/1000 /run/user/1000/yami-askpass* 2>&1; echo ---CACHE---; ls -la /home/user/.cache/yami 2>&1; echo ---INSTALLLOG---; tail -n 20 /home/user/.cache/yami/install.log 2>&1; echo ===DONE===")
    try:
        serial.expect(r"===DONE===", timeout=15)
    except Exception as e:
        print("serial inspect wait failed", repr(e), flush=True)
    time.sleep(1)
    slog = logf
except Exception as e:
    import traceback; traceback.print_exc()
    print("YAMI TEST EXC", repr(e), flush=True)
finally:
    if qmp:
        try: qmp.shot("w99_final")
        except Exception: pass
    try:
        if serial: serial.close(force=True)
    except Exception: pass
    try:
        if slog: slog.close()
    except Exception: pass
    qerr.close()
    p.terminate()
    try: p.wait(timeout=5)
    except Exception: p.kill()
print("yami test done", flush=True)
