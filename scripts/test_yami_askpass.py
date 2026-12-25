#!/usr/bin/env python3
# Mimic Yami Askpass.same_user and askpass client on a real sudo invocation.
import os, socket, struct, sys, threading, subprocess, pathlib, time

RUNTIME = pathlib.Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp/yami-runtime"))
ASK_DIR = RUNTIME / "yami-askpass-test"
PASS = "Moth Test 123!@#"
HELPER_SRC = r'''#!/usr/bin/env python3
import os, socket, sys
# argv[0] must end in yami-askpass
p = os.path.join(os.path.dirname(sys.argv[0]), "askpass")
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect(p)
data = b""
while True:
    b = s.recv(4096)
    if not b: break
    data += b
sys.stdout.write(data.decode())
'''

def self_exe():
    p = os.readlink("/proc/self/exe")
    if p.endswith(" (deleted)"):
        p = p[:-len(" (deleted)")]
    return p

def proc_stat_ppid(pid):
    t = pathlib.Path(f"/proc/{pid}/stat").read_text()
    after = t.rsplit(")", 1)[1]
    f = after.split()
    # after starts with state (field 3), ppid is field 4 -> index 1 in fields after state?
    return int(f[1])

def same_user(conn):
    creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, gid = struct.unpack("3i", creds)
    print(f"peer pid={pid} uid={uid} gid={gid} myuid={os.getuid()}", flush=True)
    if uid != os.getuid() or pid <= 0:
        print("FAIL uid", flush=True); return False
    me = pathlib.Path(self_exe()).resolve()
    try:
        peer = pathlib.Path(f"/proc/{pid}/exe").resolve()
    except Exception as e:
        print(f"FAIL readlink/resolve peer /proc/{pid}/exe: {e!r}", flush=True)
        return False
    print(f"me={me} peer={peer} equal={me == peer}", flush=True)
    if me != peer:
        return False
    cur = pid
    for i in range(8):
        try:
            ppid = proc_stat_ppid(cur)
        except Exception as e:
            print(f"FAIL stat {cur}: {e}", flush=True); break
        if ppid <= 1: break
        try:
            comm = pathlib.Path(f"/proc/{ppid}/comm").read_text().strip()
        except Exception as e:
            comm = f"<err {e}>"
        print(f"anc{i+1} pid={ppid} comm={comm}", flush=True)
        if comm == "sudo":
            return True
        cur = ppid
    return False

def main():
    # clean
    if ASK_DIR.exists():
        import shutil; shutil.rmtree(ASK_DIR)
    ASK_DIR.mkdir(mode=0o700)
    helper = ASK_DIR / "yami-askpass"
    helper.write_text(HELPER_SRC)
    helper.chmod(0o700)
    sock_path = ASK_DIR / "askpass"
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path)); os.chmod(sock_path, 0o600); srv.listen(5)
    result = {}
    def serve():
        conn, _ = srv.accept()
        with conn:
            ok = same_user(conn)
            result["ok"] = ok
            if ok:
                conn.sendall((PASS + "\n").encode())
            else:
                print("not sending password", flush=True)
    th = threading.Thread(target=serve); th.start()
    env = dict(os.environ)
    env["SUDO_ASKPASS"] = str(helper)
    p = subprocess.run(["sudo", "-k", "-A", "true"], env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    print(f"sudo rc={p.returncode} out={p.stdout!r} err={p.stderr!r}", flush=True)
    th.join(timeout=3)
    print(f"same_user ok={result.get('ok')}", flush=True)
    return 0 if p.returncode == 0 and result.get("ok") else 1

if __name__ == "__main__":
    sys.exit(main())
