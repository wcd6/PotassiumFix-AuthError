# By xwejn


import ctypes
import ctypes.wintypes as wt
import hashlib
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

VERSION = '1.1.0'
REPO = 'wcd6/PotassiumFix-AuthError'

LISTEN_ADDR = ('::1', 8224)
TARGET_ADDR = ('127.0.0.1', 8224)

WE1_NEEDLE = b'-----BEGIN CERTIFICATE-----\nMIICnzCCAiWgAwIBAgIQ'
GTS_NEEDLE = b'MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUj'
BUFSIZE = 968

GTS_PEM = (b'-----BEGIN CERTIFICATE-----\n'
           b'MIICCTCCAY6gAwIBAgINAgPlwGjvYxqccpBQUjAKBggqhkjOPQQDAzBHMQswCQYD\n'
           b'VQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2VzIExMQzEUMBIG\n'
           b'A1UEAxMLR1RTIFJvb3QgUjQwHhcNMTYwNjIyMDAwMDAwWhcNMzYwNjIyMDAwMDAw\n'
           b'WjBHMQswCQYDVQQGEwJVUzEiMCAGA1UEChMZR29vZ2xlIFRydXN0IFNlcnZpY2Vz\n'
           b'IExMQzEUMBIGA1UEAxMLR1RTIFJvb3QgUjQwdjAQBgcqhkjOPQIBBgUrgQQAIgNi\n'
           b'AATzdHOnaItgrkO4NcWBMHtLSZ37wWHO5t5GvWvVYRg1rkDdc/eJkTBa6zzuhXyi\n'
           b'QHY7qca4R9gq55KRanPpsXI5nymfopjTX15YhmUPoYRlBtHci8nHc8iMai/lxKvR\n'
           b'HYqjQjBAMA4GA1UdDwEB/wQEAwIBhjAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQW\n'
           b'BBSATNbrdP9JNqPV2Py1PsVq8JQdjDAKBggqhkjOPQQDAwNpADBmAjEA6ED/g94D\n'
           b'9J+uHXqnLrmvT/aDHQ4thQEd0dlq7A/Cr8deVl5c1RxYIigL9zC2L7F8AjEA8GE8\n'
           b'p/SgguMh1YQdc4acLa/KNJvxn7kjNuK8YAOdgLOaVsjh4rsUecrNIdSUtUlD\n'
           b'-----END CERTIFICATE-----\n')
PATCH_BLOCK = (GTS_PEM + b'\n' + b'\x00' * (BUFSIZE - len(GTS_PEM) - 1))[:BUFSIZE]

kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
user32 = ctypes.WinDLL('user32', use_last_error=True)

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
PROCESS_VM_WRITE = 0x0020
PROCESS_VM_OPERATION = 0x0008
MEM_COMMIT = 0x1000
PAGE_GUARD = 0x100


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('BaseAddress', ctypes.c_void_p),
        ('AllocationBase', ctypes.c_void_p),
        ('AllocationProtect', wt.DWORD),
        ('PartitionId', wt.WORD),
        ('RegionSize', ctypes.c_size_t),
        ('State', wt.DWORD),
        ('Protect', wt.DWORD),
        ('Type', wt.DWORD),
    ]


kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_void_p,
                                    ctypes.POINTER(MEMORY_BASIC_INFORMATION), ctypes.c_size_t]
kernel32.VirtualQueryEx.restype = ctypes.c_size_t
kernel32.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.ReadProcessMemory.restype = wt.BOOL
kernel32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
kernel32.WriteProcessMemory.restype = wt.BOOL
kernel32.CloseHandle.argtypes = [wt.HANDLE]

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
user32.EnumWindows.restype = wt.BOOL
user32.EnumChildWindows.argtypes = [wt.HWND, WNDENUMPROC, wt.LPARAM]
user32.EnumChildWindows.restype = wt.BOOL
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int

STATE = {'token_at': 0.0, 'reported': False, 'authed': False}
STATE_LOCK = threading.Lock()


def log(msg):
    print('%s %s' % (time.strftime('%H:%M:%S'), msg), flush=True)


def roblox_pids():
    try:
        out = subprocess.check_output(
            ['tasklist', '/FI', 'IMAGENAME eq RobloxPlayerBeta.exe', '/FO', 'CSV', '/NH'],
            stderr=subprocess.DEVNULL).decode('latin1', 'ignore')
    except Exception:
        return []
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 2 and parts[0].lower() == 'robloxplayerbeta.exe':
            try:
                pids.append(int(parts[1]))
            except ValueError:
                pass
    return pids


def _text(hwnd, n=512):
    buf = ctypes.create_unicode_buffer(n)
    user32.GetWindowTextW(hwnd, buf, n)
    return buf.value


def _class(hwnd, n=64):
    buf = ctypes.create_unicode_buffer(n)
    user32.GetClassNameW(hwnd, buf, n)
    return buf.value


def find_auth_dialogs():
    found = []

    def top(hwnd, lp):
        try:
            if _class(hwnd) == '#32770':
                title = _text(hwnd, 256)
                if 'Authentication' in title:
                    parts = []

                    def child(ch, lp2):
                        t = _text(ch, 512).strip()
                        if t:
                            parts.append(t)
                        return True

                    user32.EnumChildWindows(hwnd, WNDENUMPROC(child), 0)
                    found.append(' | '.join(parts) if parts else title)
        except Exception:
            pass
        return True

    user32.EnumWindows(WNDENUMPROC(top), 0)
    return found


def read_mem(h, addr, size):
    buf = ctypes.create_string_buffer(size)
    got = ctypes.c_size_t(0)
    if not kernel32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(got)):
        return None
    return buf.raw[:got.value]


def write_mem(h, addr, data):
    buf = ctypes.create_string_buffer(data, len(data))
    got = ctypes.c_size_t(0)
    ok = kernel32.WriteProcessMemory(h, ctypes.c_void_p(addr), buf, len(data), ctypes.byref(got))
    return bool(ok) and got.value == len(data)


def patch_pid(pid):
    h = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | PROCESS_VM_WRITE |
                             PROCESS_VM_OPERATION, False, pid)
    if not h:
        return None
    try:
        mbi = MEMORY_BASIC_INFORMATION()
        addr = 0
        patched = 0
        already = 0
        while addr < 0x7FFFFFFFFFFF:
            r = kernel32.VirtualQueryEx(h, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi))
            if not r:
                break
            base = int(mbi.BaseAddress or 0)
            size = int(mbi.RegionSize)
            prot = int(mbi.Protect)
            mtype = int(mbi.Type)
            if mbi.State == MEM_COMMIT and (prot & 0xFF) == 0x04 and mtype == 0x20000 \
                    and 0 < size < 16 * 1024 * 1024 and not (prot & PAGE_GUARD):
                data = read_mem(h, base, size)
                if data:
                    st = 0
                    while True:
                        i = data.find(WE1_NEEDLE, st)
                        if i < 0:
                            break
                        if b'-----END CERTIFICATE-----' in data[i:i + 1000]:
                            if write_mem(h, base + i, PATCH_BLOCK):
                                patched += 1
                                log('patched pid %d @ 0x%X' % (pid, base + i))
                        st = i + 1
                    if GTS_NEEDLE in data:
                        already += 1
            addr = base + size
        if patched:
            return 'patched'
        if already:
            return 'already'
        return None
    finally:
        kernel32.CloseHandle(h)


def fix_memory(deadline=25.0):
    t0 = time.time()
    while time.time() - t0 < deadline:
        for pid in roblox_pids():
            try:
                res = patch_pid(pid)
            except Exception:
                res = None
            if res in ('patched', 'already'):
                return True
        time.sleep(0.4)
    return False


def monitor_loop():
    while True:
        time.sleep(0.5)
        with STATE_LOCK:
            token_at = STATE['token_at']
            reported = STATE['reported']
            authed = STATE['authed']
        if authed or not token_at or reported:
            continue
        if time.time() - token_at > 30:
            continue
        try:
            ds = find_auth_dialogs()
        except Exception:
            ds = []
        if ds:
            log('auth error: ' + ' ; '.join(ds))
            with STATE_LOCK:
                STATE['reported'] = True
            continue
        if not roblox_pids():
            log('roblox exited before authed')
            with STATE_LOCK:
                STATE['reported'] = True


def ws_frames(buf):
    payloads = []
    i = 0
    while i + 2 <= len(buf):
        b0 = buf[i]
        b1 = buf[i + 1]
        op = b0 & 0x0f
        if (b0 & 0x80) == 0 or op not in (0, 1, 2, 8, 9, 10):
            i += 1
            continue
        masked = b1 & 0x80
        ln = b1 & 0x7f
        j = i + 2
        if ln == 126:
            if j + 2 > len(buf):
                break
            ln = int.from_bytes(buf[j:j + 2], 'big')
            j += 2
        elif ln == 127:
            if j + 8 > len(buf):
                break
            ln = int.from_bytes(buf[j:j + 8], 'big')
            j += 8
        if masked:
            if j + 4 > len(buf):
                break
            mask = buf[j:j + 4]
            j += 4
        if j + ln > len(buf):
            break
        payload = buf[j:j + ln]
        if masked:
            payload = bytes(c ^ mask[k % 4] for k, c in enumerate(payload))
        payloads.append(payload)
        i = j + ln
    return payloads, buf[i:]


def pipe(src, dst, hold_token):
    frame_buf = b''
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            if hold_token and b'"type":"token"' in data:
                with STATE_LOCK:
                    STATE['token_at'] = time.time()
                    STATE['reported'] = False
                    STATE['authed'] = False
                log('token seen, patching')
                ok = False
                if not os.environ.get('POTASSIUM_FIX_NOPATCH'):
                    ok = fix_memory()
                log('patched' if ok else 'no patch target')
            if not hold_token:
                frame_buf += data
                payloads, frame_buf = ws_frames(frame_buf)
                for pl in payloads:
                    if b'"type":"authed"' in pl:
                        with STATE_LOCK:
                            if not STATE['authed']:
                                STATE['authed'] = True
                                log('attached ok')
            dst.sendall(data)
    except Exception:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except Exception:
            pass


def handle(client):
    log('client connected')
    try:
        upstream = socket.create_connection(TARGET_ADDR, timeout=5)
        upstream.settimeout(None)
    except Exception:
        log('ui not reachable on 127.0.0.1:8224')
        client.close()
        return
    t = threading.Thread(target=pipe, args=(client, upstream, False), daemon=True)
    t.start()
    pipe(upstream, client, True)
    t.join(timeout=5)
    try:
        client.close()
        upstream.close()
    except Exception:
        pass


def clean_hosts():
    hosts = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'System32', 'drivers', 'etc', 'hosts')
    try:
        with open(hosts, 'r', encoding='latin1') as f:
            lines = f.readlines()
        keep = [l for l in lines if not re.search(r'\bauth-[0-9a-f]+\.potassium\.pro\b', l, re.I)]
        if len(keep) != len(lines):
            with open(hosts, 'w', encoding='latin1') as f:
                f.writelines(keep)
            subprocess.call('ipconfig /flushdns', shell=True, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
            log('hosts cleaned')
    except Exception:
        pass


def port_owner_pids():
    pids = set()
    try:
        out = subprocess.run(['netstat', '-ano'], capture_output=True, text=True, timeout=30).stdout
    except Exception:
        return pids
    for line in out.splitlines():
        if '[::1]:8224' in line and 'LISTENING' in line:
            tok = line.split()[-1]
            if tok.isdigit():
                pids.add(int(tok))
    return pids


def make_socket():
    srv = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    except Exception:
        pass
    try:
        srv.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    except Exception:
        pass
    try:
        srv.bind(LISTEN_ADDR)
    except OSError:
        srv.close()
        return None
    srv.listen(32)
    return srv


def serve():
    while True:
        try:
            srv = make_socket()
        except OSError:
            log('no ipv6 loopback on this pc')
            return
        if srv:
            break
        for pid in port_owner_pids():
            if pid != os.getpid():
                subprocess.call(['taskkill', '/F', '/PID', str(pid)], stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        time.sleep(1.0)
    threading.Thread(target=monitor_loop, daemon=True).start()
    log('relay up')
    while True:
        try:
            c, _ = srv.accept()
        except Exception:
            continue
        threading.Thread(target=handle, args=(c,), daemon=True).start()


def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _ipv6_probe():
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as srv:
            srv.settimeout(1.5)
            srv.bind(('::1', 0))
            srv.listen(1)
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as cli:
                cli.settimeout(1.5)
                cli.connect(srv.getsockname())
                srv.accept()[0].close()
    except OSError:
        return False
    try:
        ips = [e[4][0] for e in socket.getaddrinfo('localhost', 8224, socket.AF_UNSPEC, socket.SOCK_STREAM)]
    except OSError:
        return False
    if '::1' not in ips:
        return False
    return '127.0.0.1' not in ips or ips.index('::1') < ips.index('127.0.0.1')


def ipv6_ok(timeout=3.0, real=False):
    if not real and os.environ.get('POTASSIUM_FIX_IPV6_TEST_OFF'):
        return False
    res = [False]

    def probe():
        res[0] = _ipv6_probe()

    t = threading.Thread(target=probe, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return False
    return bool(res[0])


def reg_disabled_components():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters') as k:
            try:
                v, _ = winreg.QueryValueEx(k, 'DisabledComponents')
                return int(v)
            except FileNotFoundError:
                return 0
    except Exception:
        return 0


def set_disabled_components_zero():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SYSTEM\CurrentControlSet\Services\Tcpip6\Parameters', 0,
                            winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, 'DisabledComponents', 0, winreg.REG_DWORD, 0)
        return True
    except Exception:
        return False


def run_quiet(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except Exception:
        return None


def enable_ipv6():
    if reg_disabled_components() != 0:
        if set_disabled_components_zero():
            log('ipv6 registry fixed (reboot may be required)')
    r = run_quiet(['netsh', 'interface', 'ipv6', 'set', 'prefixpolicy', 'prefix=::1/128', 'precedence=50',
                   'label=0', 'store=persistent'])
    if r is not None and r.returncode != 0:
        run_quiet(['netsh', 'interface', 'ipv6', 'add', 'prefixpolicy', 'prefix=::1/128', 'precedence=50',
                   'label=0', 'store=persistent'])
    r = run_quiet(['netsh', 'interface', 'ipv6', 'show', 'prefixpolicies'])
    if r is not None and r.returncode == 0:
        for line in r.stdout.splitlines():
            m = re.match(r'^\s*(\d+)\s+(\d+)\s+(\S+)\s*$', line)
            if m and m.group(3) == '::ffff:0:0/96' and int(m.group(1)) >= 50:
                run_quiet(['netsh', 'interface', 'ipv6', 'set', 'prefixpolicy', 'prefix=::ffff:0:0/96',
                           'precedence=35', 'label=4', 'store=persistent'])
    ps = ("Get-NetAdapterBinding -ComponentID ms_tcpip6 -ErrorAction SilentlyContinue | "
          "Where-Object { -not $_.Enabled } | ForEach-Object { Enable-NetAdapterBinding -Name $_.Name "
          "-ComponentID ms_tcpip6 -ErrorAction SilentlyContinue }")
    run_quiet(['powershell', '-NoProfile', '-Command', ps])


def spawn_elevated():
    try:
        shell = ctypes.windll.shell32
        shell.ShellExecuteW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_int]
        shell.ShellExecuteW.restype = ctypes.c_void_p
        params = subprocess.list2cmdline([os.path.abspath(sys.argv[0])] + sys.argv[1:])
        rc = shell.ShellExecuteW(None, 'runas', sys.executable, params, os.getcwd(), 1)
        return int(rc or 0) > 32
    except Exception:
        return False


def pick_potassium_exe():
    log('Select your potassium.exe file')
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        p = filedialog.askopenfilename(title='Select your potassium.exe file',
                                       filetypes=[('Potassium', 'Potassium.exe'), ('Executable', '*.exe')])
        root.destroy()
        if p:
            return p
    except Exception:
        pass
    try:
        return input('Path to Potassium.exe: ').strip().strip('"')
    except Exception:
        return ''


def saved_potassium_path():
    try:
        p = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'PotassiumFix', 'potassium_path.txt')
        with open(p, 'r', encoding='utf-8') as f:
            path = f.read().strip()
        if path and os.path.isfile(path):
            return path
    except Exception:
        pass
    return None


def save_potassium_path(path):
    try:
        d = os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'PotassiumFix')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'potassium_path.txt'), 'w', encoding='utf-8') as f:
            f.write(path)
    except Exception:
        pass


def create_shortcut(potassium_path, folder):
    try:
        src = os.path.abspath(sys.argv[0])
        script_dst = os.path.join(folder, 'potassium_fix.py')
        if os.path.normcase(src) != os.path.normcase(script_dst):
            shutil.copyfile(src, script_dst)
    except Exception:
        return None
    python = sys.executable
    if not os.path.isfile(python):
        python = shutil.which('python') or 'python'
    lnk = os.path.join(folder, 'PotassiumFix.lnk')
    target = os.path.abspath(potassium_path)
    args = '"' + script_dst + '" --open "' + target + '"'
    if '--vpnfix' in sys.argv[1:]:
        args += ' --vpnfix'
    q = lambda x: x.replace("'", "''")
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut('" + q(lnk) + "');"
          "$s.TargetPath='" + q(python) + "';"
          "$s.Arguments='" + q(args) + "';"
          "$s.WorkingDirectory='" + q(folder) + "';"
          "$s.IconLocation='" + q(target) + ",0';"
          "$s.Description='Potassium Fix';"
          "$s.Save()")
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    if r.returncode != 0 or not os.path.isfile(lnk):
        return None
    try:
        b = bytearray(open(lnk, 'rb').read())
        flags = int.from_bytes(b[0x14:0x18], 'little')
        flags |= 0x2000
        b[0x14:0x18] = flags.to_bytes(4, 'little')
        open(lnk, 'wb').write(bytes(b))
    except Exception:
        return None
    return lnk


def make_launcher():
    exe = pick_potassium_exe()
    if not exe or not os.path.isfile(exe):
        log('potassium.exe not found')
        return
    folder = os.path.dirname(os.path.abspath(exe))
    lnk = create_shortcut(exe, folder)
    if lnk and os.path.isfile(lnk) and os.path.isfile(os.path.join(folder, 'potassium_fix.py')):
        log('created: ' + lnk)
        return
    log('could not write into: ' + folder)
    log('windows security may be protecting this folder')
    here = os.path.dirname(os.path.abspath(sys.argv[0]))
    lnk = create_shortcut(exe, here)
    if lnk and os.path.isfile(lnk):
        log('created: ' + lnk)
        log('move PotassiumFix.lnk and potassium_fix.py into: ' + folder)
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            r.attributes('-topmost', True)
            open_it = messagebox.askyesno(
                'PotassiumFix',
                'Could not write into:\n' + folder + '\n\nFiles were created in:\n' + here +
                '\n\nMove PotassiumFix.lnk and potassium_fix.py into the Potassium folder.\n\nOpen output folder?')
            r.destroy()
            if open_it:
                os.startfile(here)
        except Exception:
            pass
        return
    log('build failed')


def _version_tuple(v):
    return tuple(int(x) for x in v.split('.'))


def _http_get(url, timeout=4.0, accept=None):
    import urllib.request
    hdr = {'User-Agent': 'PotassiumFix/' + VERSION}
    if accept:
        hdr['Accept'] = accept
    req = urllib.request.Request(url, headers=hdr)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _update_state_path():
    return os.path.join(os.environ.get('LOCALAPPDATA', os.path.expanduser('~')), 'PotassiumFix', 'update_state.txt')


def _save_update_state(digest):
    try:
        p = _update_state_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w', encoding='ascii') as f:
            f.write(digest)
    except Exception:
        pass


def check_update():
    try:
        import json
        data = json.loads(_http_get('https://api.github.com/repos/' + REPO + '/releases/tags/main', 4.0,
                                    'application/vnd.github+json').decode('utf-8'))
        asset = None
        for a in data.get('assets') or []:
            if a.get('name') == 'potassium_fix.py':
                asset = a
                break
        if not asset:
            return None
        digest = (asset.get('digest') or '').replace('sha256:', '').lower()
        if digest:
            try:
                with open(_update_state_path(), 'r', encoding='ascii') as f:
                    if f.read().strip() == digest:
                        return None
            except Exception:
                pass
        raw = None
        try:
            raw = _http_get(asset.get('url'), 10.0, 'application/octet-stream')
        except Exception:
            raw = None
        if raw is None or (digest and hashlib.sha256(raw).hexdigest() != digest):
            try:
                raw = _http_get(asset.get('browser_download_url'), 8.0)
            except Exception:
                return None
        if digest and hashlib.sha256(raw).hexdigest() != digest:
            return None
        text = raw.decode('utf-8', 'replace')
        m = re.search(r"(?m)^VERSION\s*=\s*'([0-9]+(?:\.[0-9]+)*)'", text)
        if not m:
            return None
        remote_v = m.group(1)
        if _version_tuple(remote_v) <= _version_tuple(VERSION):
            if digest:
                _save_update_state(digest)
            return None
        try:
            compile(text, 'potassium_fix.py', 'exec')
        except Exception:
            return None
        return remote_v, raw, digest
    except Exception:
        return None


def self_update():
    res = check_update()
    if not res:
        return False
    remote_v, raw, digest = res
    msg = 'New version detected (%s -> %s). Do you want to install?' % (VERSION, remote_v)
    ans = False
    try:
        import tkinter as tk
        from tkinter import messagebox
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
        ans = messagebox.askyesno('PotassiumFix', msg, parent=root)
        root.destroy()
    except Exception:
        try:
            ans = input(msg + ' [y/n]: ').strip().lower().startswith('y')
        except Exception:
            ans = False
    if not ans:
        return False
    path = os.path.abspath(sys.argv[0])
    tmp = path + '.new'
    try:
        with open(tmp, 'wb') as f:
            f.write(raw)
        for _ in range(3):
            try:
                os.replace(tmp, path)
                break
            except OSError:
                time.sleep(0.2)
        else:
            log('update failed')
            return False
    except Exception:
        log('update failed')
        return False
    if digest:
        _save_update_state(digest)
    log('updated to ' + remote_v + ', restarting...')
    return True


PIN_HOSTS = ['files.potassium.pro', 'api.potassium.pro']
CF_FALLBACK_IPS = ['104.26.13.64', '104.26.12.64', '172.67.74.9']
ALT_PORTS = (8443, 2053, 2083, 2087, 2096)


def _https_head(ip, hostname, port=443, timeout=4.0):
    import ssl
    try:
        ctx = ssl.create_default_context()
        s = socket.create_connection((ip, port), timeout=timeout)
        ss = ctx.wrap_socket(s, server_hostname=hostname)
        ss.settimeout(timeout)
        ss.sendall(('HEAD /resource HTTP/1.1\r\nHost: ' + hostname + '\r\nConnection: close\r\n\r\n').encode())
        resp = ss.recv(64)
        ss.close()
        return resp.startswith(b'HTTP/')
    except Exception:
        return False


def _hosts_set_pins(pins):
    p = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'System32', 'drivers', 'etc', 'hosts')
    try:
        with open(p, 'rb') as f:
            text = f.read().decode('latin1')
        out = []
        skip = False
        for l in text.splitlines():
            s = l.strip()
            if s == '# PotassiumFix begin':
                skip = True
                continue
            if s == '# PotassiumFix end':
                skip = False
                continue
            if skip:
                continue
            out.append(l)
        if pins:
            out.append('# PotassiumFix begin')
            for dom, ip in pins:
                out.append(ip + ' ' + dom)
            out.append('# PotassiumFix end')
        with open(p, 'wb') as f:
            f.write(('\r\n'.join(out) + '\r\n').encode('latin1'))
        subprocess.call('ipconfig /flushdns', shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def _hosts_read_pins():
    p = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'System32', 'drivers', 'etc', 'hosts')
    pins = []
    try:
        with open(p, 'rb') as f:
            text = f.read().decode('latin1')
        inblk = False
        for l in text.splitlines():
            s = l.strip()
            if s == '# PotassiumFix begin':
                inblk = True
                continue
            if s == '# PotassiumFix end':
                inblk = False
                continue
            if inblk:
                fl = s.split()
                if len(fl) == 2:
                    pins.append((fl[1], fl[0]))
    except Exception:
        pass
    return pins


def _portproxy_delete():
    try:
        subprocess.run(['netsh', 'interface', 'portproxy', 'delete', 'v4tov4', 'listenaddress=127.0.0.1',
                        'listenport=443'], capture_output=True, text=True, timeout=20)
    except Exception:
        pass


def _portproxy_ensure(ip, port):
    try:
        subprocess.run(['sc', 'start', 'iphlpsvc'], capture_output=True, text=True, timeout=20)
        _portproxy_delete()
        subprocess.run(['netsh', 'interface', 'portproxy', 'add', 'v4tov4', 'listenaddress=127.0.0.1',
                        'listenport=443', 'connectaddress=' + ip, 'connectport=' + str(port)],
                       capture_output=True, text=True, timeout=20)
        return True
    except Exception:
        return False


def fix_download_server():
    pins_map = dict(_hosts_read_pins())
    changed = False
    need_proxy = []
    backend = None
    for host in PIN_HOSTS:
        try:
            infos = socket.getaddrinfo(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except OSError:
            infos = []
        ips4 = []
        for i in infos:
            ip = i[4][0]
            if ':' not in ip and ip not in ips4:
                ips4.append(ip)
        if ips4 and _https_head(ips4[0], host):
            continue
        good = []
        for ip in ips4 + CF_FALLBACK_IPS:
            if ip not in good and _https_head(ip, host):
                good.append(ip)
        if good:
            pins_map[host] = good[0]
            changed = True
            continue
        found = None
        for ip in ips4 + CF_FALLBACK_IPS:
            for port in ALT_PORTS:
                if _https_head(ip, host, port):
                    found = (ip, port)
                    break
            if found:
                break
        if found:
            need_proxy.append(host)
            if not backend:
                backend = found
    if need_proxy and backend and _portproxy_ensure(backend[0], backend[1]):
        ok = False
        for _ in range(12):
            if _https_head('127.0.0.1', need_proxy[0]):
                ok = True
                break
            time.sleep(0.5)
        if ok:
            for host in need_proxy:
                pins_map[host] = '127.0.0.1'
                changed = True
            log('alt port: 127.0.0.1:443 -> %s:%d' % backend)
        else:
            log('portproxy check failed')
            return False
    if changed and pins_map:
        if _hosts_set_pins(list(pins_map.items())):
            for dom, ip in sorted(pins_map.items()):
                log(dom + ' pinned to ' + ip)
            return True
    return False


def _dns_auth_hosts():
    try:
        out = subprocess.run(['ipconfig', '/displaydns'], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return []
    hs = []
    for m in re.finditer(r'auth-[0-9a-f]+\.potassium\.pro', out.lower()):
        h = m.group(0)
        if h not in hs:
            hs.append(h)
    return hs


def _watch_auth_once():
    for host in _dns_auth_hosts():
        pins_map = dict(_hosts_read_pins())
        if pins_map.get(host) == '127.0.0.1':
            continue
        try:
            infos = socket.getaddrinfo(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
        except OSError:
            infos = []
        ips4 = []
        for i in infos:
            ip = i[4][0]
            if ':' not in ip and ip not in ips4:
                ips4.append(ip)
        if ips4 and _https_head(ips4[0], host):
            continue
        found = None
        for ip in ips4 + CF_FALLBACK_IPS:
            for port in ALT_PORTS:
                if _https_head(ip, host, port):
                    found = (ip, port)
                    break
            if found:
                break
        if not found:
            continue
        if _portproxy_ensure(found[0], found[1]):
            ok = False
            for _ in range(12):
                if _https_head('127.0.0.1', host):
                    ok = True
                    break
                time.sleep(0.5)
            if ok:
                pins_map[host] = '127.0.0.1'
                _hosts_set_pins(list(pins_map.items()))
                log(host + ' pinned to 127.0.0.1')
            else:
                log('portproxy check failed')


def watch_auth_hosts():
    while True:
        time.sleep(1.5)
        try:
            _watch_auth_once()
        except Exception:
            pass


def main():
    if '--make' not in sys.argv[1:]:
        try:
            if self_update():
                subprocess.Popen([sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:])
                return
        except Exception:
            pass
    if not is_admin():
        log('requesting admin...')
        if spawn_elevated():
            return
        log('elevation cancelled')
        return
    if '--make' in sys.argv[1:]:
        make_launcher()
        return
    log('Execute Potassium and after open Roblox and use it normally')
    log('Keep this window open while injected; if you close it the fix stops working')
    if not ipv6_ok(3.0):
        log('ipv6 not detected')
        log('enabling ipv6...')
        enable_ipv6()
        if not ipv6_ok(3.0, True):
            log('ipv6 still disabled: reboot windows and run again')
            return
        log('ipv6 enabled')
    if '--vpnfix' in sys.argv[1:]:
        try:
            fix_download_server()
        except Exception:
            pass
        threading.Thread(target=watch_auth_hosts, daemon=True).start()
    open_path = None
    if '--open' in sys.argv[1:]:
        i = sys.argv.index('--open')
        if i + 1 < len(sys.argv):
            open_path = sys.argv[i + 1]
    if not open_path or not os.path.isfile(open_path):
        open_path = saved_potassium_path()
    if not open_path or not os.path.isfile(open_path):
        open_path = pick_potassium_exe()
        if open_path and os.path.isfile(open_path):
            save_potassium_path(open_path)
    clean_hosts()
    if open_path and os.path.isfile(open_path):
        try:
            subprocess.Popen([open_path], cwd=os.path.dirname(open_path))
        except Exception:
            pass
    serve()


if __name__ == '__main__':
    main()
