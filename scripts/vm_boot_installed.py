#!/usr/bin/env python3
import os, sys, time, socket, subprocess, shutil
from pexpect.fdpexpect import fdspawn

PASSWORD = "MothPass123"

def sh(cmd, check=True):
    print("+", cmd, flush=True)
    return subprocess.run(cmd, shell=True, check=check)

def mon_cmd(mon, cmd):
    mon.sendall((cmd + "\n").encode())
    time.sleep(0.8)
    data = b""
    mon.setblocking(False)
    try:
        while True:
            b = mon.recv(65536)
            if not b: break
            data += b
    except BlockingIOError:
        pass
    mon.setblocking(True)
    return data.decode(errors="replace")

def start_vm():
    for f in ["boot-serial.log", "monitor.sock", "serial.sock"]:
        try: os.remove(f)
        except FileNotFoundError: pass
    cmd = [
        "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "4", "-m", "4096",
        "-display", "none", "-device", "virtio-vga", "-usb", "-device", "usb-tablet",
        "-monitor", "unix:monitor.sock,server=on,wait=off",
        "-serial", "unix:serial.sock,server=on,wait=off",
        "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
        "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
        "-no-reboot",
    ]
    print("starting installed VM", flush=True)
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    return p

def connect_serial(path="serial.sock", timeout=60):
    deadline = time.time() + timeout
    while True:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(path)
            return s
        except OSError:
            s.close()
            if time.time() > deadline: raise
            time.sleep(0.2)

def snapshot(p, mon, name):
    out = mon_cmd(mon, f"screendump /tmp/{name}.ppm")
    print(f"screendump {name}:", out.strip(), flush=True)
    time.sleep(0.5)
    shutil.copy(f"/tmp/{name}.ppm", f"{name}.ppm")
    subprocess.run(["python3", "-c", f"from PIL import Image; im=Image.open('{name}.ppm'); print('{name}', im.size); im.save('{name}.png')"], check=False)

# ---------- first boot: inspect and configure VM-only renderer env ----------
p = start_vm()
try:
    logf = open("serial1.log", "wb")
    time.sleep(2)
    s = connect_serial()
    child = fdspawn(s, encoding="utf-8", codec_errors="replace", timeout=120)
    child.logfile_read = logf
    child.expect([r"moth login:", r"login:"], timeout=90)
    child.sendline("user")
    child.expect([r"Password:", r"password:"], timeout=20)
    child.sendline(PASSWORD)
    child.expect([r"\$ ", r"# "], timeout=30)
    print("serial login (ttyS0) OK", flush=True)
    child.sendline("id; echo ---; cat /etc/default/keyboard; echo ---; cat /etc/moth/desktop; ls -la /etc/moth; echo ---; grep '^user:' /etc/passwd; sudo -k true; echo SUDO_RC=$?")
    try:
        child.expect([r"\[sudo\] password for user:", r"Password:"], timeout=15)
        child.sendline(PASSWORD)
        child.expect(r"SUDO_RC=(\d+)", timeout=20)
        print("serial sudo rc:", child.match.group(1), flush=True)
    except Exception as e:
        print("sudo step exc", repr(e), flush=True)
    child.expect([r"\$ ", r"# "], timeout=15)
    child.sendline("echo 'export WLR_RENDERER=pixman WLR_NO_HARDWARE_CURSORS=1' | sudo tee /etc/profile.d/99-vmtest.sh")
    try:
        child.expect([r"\[sudo\] password for user:", r"Password:"], timeout=15)
        child.sendline(PASSWORD)
    except Exception:
        pass
    child.expect([r"\$ ", r"# "], timeout=20)
    child.sendline("cat /etc/profile.d/99-vmtest.sh; ls -l /home/user/.local/bin/yami-shell /home/user/.config/sway/config; sudo -k poweroff -f; echo BYE")
    time.sleep(3)
    try: child.close(force=True)
    except Exception: pass
    logf.close()
finally:
    try:
        p.wait(timeout=20)
    except Exception:
        p.terminate()
        try: p.wait(timeout=5)
        except Exception: p.kill()
print("first boot done", flush=True)

# ---------- second boot: screenshot Yami ----------
p = start_vm()
try:
    time.sleep(2)
    s = connect_serial()
    logf = open("boot-serial.log", "wb")
    child = fdspawn(s, encoding="utf-8", codec_errors="replace", timeout=120)
    child.logfile_read = logf
    # wait for ttyS0 login prompt, meaning boot finished
    try:
        child.expect([r"moth login:", r"login:"], timeout=90)
    except Exception as e:
        print("no serial login prompt:", repr(e), flush=True)
    print("waiting for Yami startup", flush=True)
    time.sleep(35)
    mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mon.connect("monitor.sock")
    time.sleep(0.5)
    try: mon.recv(65536)
    except Exception: pass
    snapshot(p, mon, "shot1")
    time.sleep(12)
    snapshot(p, mon, "shot2")
    print("status:", mon_cmd(mon, "info status").strip(), flush=True)
    mon.close()
    child.close(force=True)
    logf.close()
finally:
    p.terminate()
    try: p.wait(timeout=5)
    except Exception: p.kill()
print("boot phase done", flush=True)
