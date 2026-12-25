import ctypes, sys, os

lib = ctypes.CDLL("libpam.so.0", use_errno=True)
libc = ctypes.CDLL(None, use_errno=True)
libc.strdup.restype = ctypes.c_void_p
libc.strdup.argtypes = [ctypes.c_char_p]
libc.free.argtypes = [ctypes.c_void_p]

class PamMessage(ctypes.Structure):
    _fields_ = [("msg_style", ctypes.c_int), ("msg", ctypes.c_char_p)]

class PamResponse(ctypes.Structure):
    _fields_ = [("resp", ctypes.c_void_p), ("resp_retcode", ctypes.c_int)]

CONV = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.POINTER(PamMessage)), ctypes.POINTER(ctypes.POINTER(PamResponse)), ctypes.c_void_p)

class PamConv(ctypes.Structure):
    _fields_ = [("conv", CONV), ("appdata_ptr", ctypes.c_void_p)]

PASSWORD = b""
@CONV
def conv(n, msgs, resp, appdata):
    if n <= 0 or not msgs or not resp:
        return 5
    arr = (ctypes.POINTER(PamResponse) * n)()
    for i in range(n):
        m = msgs[i]
        if m:
            print("prompt style", m.contents.msg_style, "msg", m.contents.msg, file=sys.stderr)
            if m.contents.msg_style in (1, 2):
                arr[i] = ctypes.cast(ctypes.pointer(PamResponse(libc.strdup(PASSWORD), 0)), ctypes.POINTER(PamResponse))
                # keep allocation alive by reading the inner struct through the pointer; pointer target lives on Python heap
    resp[0] = ctypes.cast(arr, ctypes.POINTER(PamResponse))
    # Python GC would free the inner structures; leak them intentionally
    global KEEP
    KEEP = (arr, resp)
    return 0

# Simpler allocation: use libc.calloc for the response array so it stays valid
@CONV
def conv(n, msgs, resp, appdata):
    if n <= 0 or not msgs or not resp:
        return 5
    libc.calloc.restype = ctypes.c_void_p
    libc.calloc.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    arr = libc.calloc(n, ctypes.sizeof(PamResponse))
    base = arr
    for i in range(n):
        m = msgs[i]
        if m:
            print("prompt style", m.contents.msg_style, "msg", (m.contents.msg or b"").decode("utf-8", "replace"), file=sys.stderr)
            if m.contents.msg_style in (1, 2):
                pr = ctypes.cast(base + i * ctypes.sizeof(PamResponse), ctypes.POINTER(PamResponse))
                pr.contents.resp = libc.strdup(PASSWORD)
                pr.contents.resp_retcode = 0
    resp[0] = ctypes.cast(base, ctypes.POINTER(PamResponse))
    return 0

lib.pam_start.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(PamConv), ctypes.POINTER(ctypes.c_void_p)]
lib.pam_start.restype = ctypes.c_int
lib.pam_start_confdir.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.POINTER(PamConv), ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
lib.pam_start_confdir.restype = ctypes.c_int
lib.pam_authenticate.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.pam_authenticate.restype = ctypes.c_int
lib.pam_acct_mgmt.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.pam_acct_mgmt.restype = ctypes.c_int
lib.pam_end.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.pam_end.restype = ctypes.c_int
lib.pam_strerror.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.pam_strerror.restype = ctypes.c_char_p

service = sys.argv[1].encode()
password = sys.argv[2]
PASSWORD = password.encode("utf-8") + b"\0"
confdir = sys.argv[3].encode() if len(sys.argv) > 3 and sys.argv[3] else None
user = b"user"
c = PamConv(conv, None)
h = ctypes.c_void_p()
if confdir:
    st = lib.pam_start_confdir(service, user, ctypes.byref(c), confdir, ctypes.byref(h))
else:
    st = lib.pam_start(service, user, ctypes.byref(c), ctypes.byref(h))
print(f"service={service.decode()} confdir={confdir.decode() if confdir else None} start={st}", flush=True)
r = -1
if st == 0:
    r = lib.pam_authenticate(h, 0)
    print("authenticate=", r, (lib.pam_strerror(h, r) or b"").decode("utf-8", "replace"), flush=True)
    a = lib.pam_acct_mgmt(h, 0)
    print("acct_mgmt=", a, (lib.pam_strerror(h, a) or b"").decode("utf-8", "replace"), flush=True)
    lib.pam_end(h, r if r != 0 else a)
sys.exit(0 if r == 0 else 1)
