#!/usr/bin/env python3
import os, sys, time, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vm_yami_repro_v2 as v2

subprocess.run(["rm", "-f", "serial.sock"], check=False)
if not os.path.exists("disk.qcow2"):
    subprocess.run(["qemu-img", "create", "-f", "qcow2", "disk.qcow2", "4G"], check=True, stdout=subprocess.DEVNULL)
cmd = [
    "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "2", "-m", "3072",
    "-display", "none", "-vga", "std", "-usb", "-device", "usb-tablet",
    "-serial", "unix:serial.sock,server=on,wait=off",
    "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
    "-netdev", "user,id=n0,restrict=on", "-device", "virtio-net-pci,netdev=n0",
    "-no-reboot", "-cdrom", "moth.iso", "-boot", "order=d",
]
p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=open("qemu.log","w"), stderr=subprocess.STDOUT)
child = slog = None
try:
    time.sleep(3)
    child, slog = v2.serial_connect("live-serial.log", timeout=240)
    child.sendline("")
    child.expect([r"moth login:", r"login:"], timeout=180)
    child.sendline("user")
    time.sleep(1.0)
    child.sendline("live")
    child.expect([r"user@[^\r\n]*[$#] "], timeout=40)
    body = r"""
id
mount | grep -E ' on / |/home' || true
stat -f -c 'fstype=%T' /home/user /home/user/.kodi 2>&1 || true
ls -lad /home/user /home/user/.kodi /home/user/.kodi/media 2>&1
mkdir -p /home/user/.kodi/qc1 /home/user/.kodi/qc2; echo "mkdir_rc=$?"
ls -la /home/user/.kodi 2>&1
install -d /home/user/.kodi/id1 /home/user/.kodi/id2; echo "install_rc=$?"
ls -la /home/user/.kodi 2>&1
touch /home/user/.kodi/qc1/x; echo "touch_rc=$?"
cp /usr/share/moth/tv/kodi/media/splash.jpg /home/user/.kodi/qc1/splash.jpg; echo "cp_rc=$?"
"""
    b64 = __import__("base64").b64encode(body.encode()).decode()
    child.sendline(f"echo {b64} | base64 -d > /tmp/diag.sh")
    child.expect([r"[$#] "], timeout=20)
    child.sendline("bash /tmp/diag.sh; echo __END_$?__")
    child.expect(r"__END_(\d+)__", timeout=120)
    print("done rc", child.match.group(1), flush=True)
finally:
    for c in (child, slog):
        if c:
            try: c.close(force=True)
            except Exception: pass
    p.terminate()
    try: p.wait(timeout=10)
    except Exception: p.kill()
