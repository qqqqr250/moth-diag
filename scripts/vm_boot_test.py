#!/usr/bin/env python3
import pexpect, sys, time, os

logf = open("boot.log", "wb")
cmd = [
    "qemu-system-x86_64", "-enable-kvm", "-cpu", "host", "-smp", "2", "-m", "4096",
    "-display", "none", "-serial", "stdio", "-monitor", "none",
    "-cdrom", "moth.iso",
    "-drive", "file=disk.qcow2,if=virtio,format=qcow2",
    "-netdev", "user,id=n0", "-device", "virtio-net-pci,netdev=n0",
    "-no-reboot",
]
# create disk
os.system("qemu-img create -f qcow2 disk.qcow2 24G >/dev/null")
print("starting", " ".join(cmd), flush=True)
child = pexpect.spawn(cmd[0], cmd[1:], encoding=None, timeout=180, codec_errors="replace")
child.logfile = logf
try:
    idx = child.expect([rb"login:", rb"moth login:", rb"~ #", rb"# ", pexpect.TIMEOUT, pexpect.EOF], timeout=180)
    print("expect idx", idx, flush=True)
    if idx in (0, 1):
        child.sendline("user")
        child.expect([rb"Password:", rb"password:"], timeout=20)
        child.sendline("live")
        child.expect([rb"\$ ", rb"# ", rb"login:"], timeout=30)
        print("logged in", flush=True)
        child.sendline("id; cat /proc/cmdline; tty; ls /etc/moth; systemctl is-active getty@tty1 serial-getty@ttyS0")
        time.sleep(3)
        child.sendline("sudo poweroff -f")
        time.sleep(5)
    elif idx == pexpect.TIMEOUT:
        print("timeout", flush=True)
    elif idx == pexpect.EOF:
        print("eof", flush=True)
    else:
        child.sendline("id")
        time.sleep(3)
except Exception as e:
    print("EXC", repr(e), flush=True)
try:
    child.close(force=True)
except Exception:
    pass
logf.close()
print("done", flush=True)
