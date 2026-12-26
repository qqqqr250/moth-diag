#!/usr/bin/env python3
import os, sys, time, socket, subprocess, shutil

def sh(cmd, check=True):
    print("+", cmd, flush=True)
    return subprocess.run(cmd, shell=True, check=check)

def monitor_cmd(mon, cmd):
    mon.sendall((cmd + "\n").encode())
    time.sleep(0.7)
    data = b""
    mon.setblocking(False)
    try:
        while True:
            b = mon.recv(65536)
            if not b:
                break
            data += b
    except BlockingIOError:
        pass
    mon.setblocking(True)
    return data.decode(errors="replace")

def start_vm():
    for f in ["boot-serial.log", "monitor.sock", "serial.sock"]:
        try: os.remove(f)
        except FileNotFoundError: pass
    # serial goes to unix socket so we can both log and interact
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
    time.sleep(2)
    return p

def read_serial(sock_path, seconds):
    # connect to existing server socket; QEMU's unix serial server allows one client
    deadline = time.time() + seconds
    data = b""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    while True:
        try:
            s.connect(sock_path); break
        except OSError:
            if time.time() > deadline: raise
            time.sleep(0.5)
    s.settimeout(1.0)
    while time.time() < deadline:
        try:
            b = s.recv(65536)
            if not b: break
            data += b
        except socket.timeout:
            pass
    return s, data

p = start_vm()
try:
    s, data = read_serial("serial.sock", 55)
    open("boot-serial.log", "wb").write(data)
    print("serial bytes:", len(data), flush=True)
    mon = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    mon.connect("monitor.sock")
    time.sleep(0.5)
    try: print(mon.recv(65536).decode(errors="replace"))
    except Exception: pass
    out = monitor_cmd(mon, "screendump /tmp/shot1.ppm")
    print("screendump1:", out, flush=True)
    time.sleep(1)
    out = monitor_cmd(mon, "info status")
    print("status:", out, flush=True)
    mon.close()
    s.close()
    shutil.copy("/tmp/shot1.ppm", "shot1.ppm")
    sh("python3 -c \"from PIL import Image; im=Image.open('shot1.ppm'); print(im.size); im.save('shot1.png')\"", check=False)
    # keep vm running a bit for logs? shutdown
    time.sleep(2)
finally:
    p.terminate()
    try: p.wait(timeout=5)
    except Exception: p.kill()
print("boot phase done", flush=True)

