#!/usr/bin/env python3
import os, sys, time, pexpect, socket, subprocess, shutil

PASSWORD = "MothPass123"
LOG = open("install-serial.log", "w", encoding="utf-8", errors="replace")

def sh(cmd):
    print("+", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)

sh("rm -f disk.qcow2 install-serial.log && qemu-img create -f qcow2 disk.qcow2 24G >/dev/null")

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
    # wait for completion marker, streaming dots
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
    child.sendline("cat /tmp/progress; echo ---; tail -n 30 /tmp/install.out; echo ---; ls -l /var/log 2>/dev/null | head")
    time.sleep(2)
    child.sendline("sudo poweroff -f")
    time.sleep(4)
except Exception as e:
    print("INSTALL EXC", repr(e), flush=True)
    try:
        child.sendline("cat /tmp/progress; echo ---; tail -n 60 /tmp/install.out")
        time.sleep(3)
    except Exception:
        pass
finally:
    try:
        child.close(force=True)
    except Exception:
        pass
    LOG.close()
print("install phase done", flush=True)

