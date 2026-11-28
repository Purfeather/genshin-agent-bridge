"""SPDX-License-Identifier: GPL-3.0-or-later. Fixed JSON operations; Windows only."""
import ctypes as C
from ctypes import wintypes as W
import datetime as D
import hashlib
import http.client
import http.server
import json
import mmap
import os
from pathlib import Path
import secrets
import struct
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'state'
BRIDGE_STATE = ROOT / 'bridge-state'
LAUNCH_STATUS = ROOT / 'bridge-launch.json'
SHOTS = ROOT / 'screenshots'
U = C.WinDLL('user32', use_last_error=True)
K = C.WinDLL('kernel32', use_last_error=True)
A = C.WinDLL('advapi32', use_last_error=True)

def api(dll, name, restype, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = restype, args
    return f

HANDLE, PTR = W.HANDLE, C.c_void_p
DWORD, UINT, BOOL = W.DWORD, W.UINT, W.BOOL
UPTR = C.c_size_t
EnumProc = C.WINFUNCTYPE(BOOL, W.HWND, W.LPARAM)
api(U, 'SetProcessDpiAwarenessContext', BOOL, PTR)(PTR(-4))
api(U, 'EnumWindows', BOOL, EnumProc, W.LPARAM)
api(U, 'IsWindow', BOOL, W.HWND)
api(U, 'IsWindowVisible', BOOL, W.HWND)
api(U, 'IsIconic', BOOL, W.HWND)
api(U, 'GetForegroundWindow', W.HWND)
api(U, 'GetWindowThreadProcessId', DWORD, W.HWND, C.POINTER(DWORD))
api(U, 'GetWindowTextW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
api(U, 'GetClassNameW', C.c_int, W.HWND, W.LPWSTR, C.c_int)
api(U, 'GetClientRect', BOOL, W.HWND, C.POINTER(W.RECT))
api(U, 'ClientToScreen', BOOL, W.HWND, C.POINTER(W.POINT))
api(U, 'GetDpiForWindow', UINT, W.HWND)
api(U, 'SetPropW', BOOL, W.HWND, W.LPCWSTR, HANDLE)
api(U, 'GetPropW', HANDLE, W.HWND, W.LPCWSTR)
api(U, 'RemovePropW', HANDLE, W.HWND, W.LPCWSTR)
api(U, 'SetForegroundWindow', BOOL, W.HWND)
api(U, 'ShowWindowAsync', BOOL, W.HWND, C.c_int)
api(U, 'GetAsyncKeyState', C.c_short, C.c_int)
api(U, 'GetCursorPos', BOOL, C.POINTER(W.POINT))
api(U, 'MapVirtualKeyW', UINT, UINT, UINT)
api(U, 'GetSystemMetrics', C.c_int, C.c_int)
api(U, 'WindowFromPoint', W.HWND, W.POINT)
api(U, 'GetAncestor', W.HWND, W.HWND, UINT)
api(U, 'MessageBoxW', C.c_int, W.HWND, W.LPCWSTR, W.LPCWSTR, UINT)
api(K, 'OpenProcess', HANDLE, DWORD, BOOL, DWORD)
api(K, 'CloseHandle', BOOL, HANDLE)
api(K, 'GetProcessTimes', BOOL, HANDLE, C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME), C.POINTER(W.FILETIME))
api(K, 'QueryFullProcessImageNameW', BOOL, HANDLE, DWORD, W.LPWSTR, C.POINTER(DWORD))
api(K, 'CreateMutexW', HANDLE, PTR, BOOL, W.LPCWSTR)
api(K, 'ReleaseMutex', BOOL, HANDLE)
api(K, 'WaitForSingleObject', DWORD, HANDLE, DWORD)
api(K, 'CreateEventW', HANDLE, PTR, BOOL, BOOL, W.LPCWSTR)
api(K, 'SetEvent', BOOL, HANDLE)
api(K, 'ResetEvent', BOOL, HANDLE)
api(K, 'GetCurrentProcess', HANDLE)
api(K, 'LocalFree', HANDLE, HANDLE)
api(A, 'OpenProcessToken', BOOL, HANDLE, DWORD, C.POINTER(HANDLE))
api(A, 'GetTokenInformation', BOOL, HANDLE, C.c_int, PTR, DWORD, C.POINTER(DWORD))
api(A, 'ConvertSidToStringSidW', BOOL, PTR, C.POINTER(W.LPWSTR))
api(A, 'ConvertStringSecurityDescriptorToSecurityDescriptorW', BOOL, W.LPCWSTR, DWORD, C.POINTER(PTR), C.POINTER(DWORD))
api(A, 'SetFileSecurityW', BOOL, W.LPCWSTR, DWORD, PTR)

class MI(C.Structure):
    _fields_ = [('dx', W.LONG), ('dy', W.LONG), ('mouseData', DWORD), ('dwFlags', DWORD), ('time', DWORD), ('dwExtraInfo', UPTR)]
class KI(C.Structure):
    _fields_ = [('wVk', W.WORD), ('wScan', W.WORD), ('dwFlags', DWORD), ('time', DWORD), ('dwExtraInfo', UPTR)]
class HI(C.Structure):
    _fields_ = [('uMsg', DWORD), ('wParamL', W.WORD), ('wParamH', W.WORD)]
class IU(C.Union):
    _fields_ = [('mi', MI), ('ki', KI), ('hi', HI)]
class INPUT(C.Structure):
    _anonymous_ = ('u',)
    _fields_ = [('type', DWORD), ('u', IU)]
api(U, 'SendInput', UINT, UINT, C.POINTER(INPUT), C.c_int)
assert C.sizeof(INPUT) == (40 if C.sizeof(PTR) == 8 else 28)

# 不同目录使用不同的互斥锁与取消事件，发布副本不会抢占原工具的会话。
NAMESPACE = 'Local\\BGIDebug-' + hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]
EVENT_NAME = NAMESPACE + '-cancel'
GAME_NAMES = ('yuanshen.exe', 'genshinimpact.exe')

class Failure(Exception):
    def __init__(self, code, **details):
        self.code, self.details = code, details
        super().__init__(code)

def utc():
    return D.datetime.now(D.timezone.utc).isoformat()

def require(condition, code, **details):
    if not condition:
        raise Failure(code, **details)

def bounded(value, low, high, name):
    require(type(value) is int and low <= value <= high, 'invalid_argument', argument=name, minimum=low, maximum=high)
    return value

def elevated():
    return bool(C.windll.shell32.IsUserAnAdmin())

def protect_state(directory):
    """The elevated endpoint's bearer token is readable by this user and SYSTEM only."""
    token, size, sid_text, sd = HANDLE(), DWORD(), W.LPWSTR(), PTR()
    require(A.OpenProcessToken(K.GetCurrentProcess(), 8, C.byref(token)), 'token_acl_failed')
    try:
        A.GetTokenInformation(token, 1, None, 0, C.byref(size))
        buffer = C.create_string_buffer(size.value)
        require(A.GetTokenInformation(token, 1, buffer, size, C.byref(size)), 'token_acl_failed')
        sid = C.cast(buffer, C.POINTER(PTR))[0]
        require(A.ConvertSidToStringSidW(sid, C.byref(sid_text)), 'token_acl_failed')
        sddl = 'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;' + sid_text.value + ')'
        require(A.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, C.byref(sd), None), 'token_acl_failed')
        require(A.SetFileSecurityW(str(directory), 0x80000004, sd), 'token_acl_failed', winerror=C.get_last_error())
    finally:
        if sd: K.LocalFree(sd)
        if sid_text: K.LocalFree(C.cast(sid_text, PTR))
        K.CloseHandle(token)

def process(pid):
    h = K.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION only
    require(h, 'process_unreadable', pid=pid, winerror=C.get_last_error())
    try:
        ft = [W.FILETIME() for _ in range(4)]
        require(K.GetProcessTimes(h, *[C.byref(f) for f in ft]), 'process_times_failed')
        created = (ft[0].dwHighDateTime << 32) | ft[0].dwLowDateTime
        buf, length = C.create_unicode_buffer(32768), DWORD(32768)
        require(K.QueryFullProcessImageNameW(h, 0, buf, C.byref(length)), 'process_path_failed')
        token, is_elevated, returned = HANDLE(), DWORD(), DWORD()
        high = None
        if A.OpenProcessToken(h, 8, C.byref(token)):
            try:
                if A.GetTokenInformation(token, 20, C.byref(is_elevated), C.sizeof(is_elevated), C.byref(returned)):
                    high = bool(is_elevated.value)
            finally:
                K.CloseHandle(token)
        return dict(pid=pid, process_created_filetime=created,
                    process_created_utc=(D.datetime(1601, 1, 1, tzinfo=D.timezone.utc) + D.timedelta(microseconds=created // 10)).isoformat(),
                    executable=buf.value, process_name=Path(buf.value).name, elevated=high)
    finally:
        K.CloseHandle(h)

def window(hwnd):
    require(U.IsWindow(hwnd), 'window_destroyed')
    pid = DWORD()
    tid = U.GetWindowThreadProcessId(hwnd, C.byref(pid))
    info = process(pid.value)
    text, cls = C.create_unicode_buffer(2048), C.create_unicode_buffer(256)
    U.GetWindowTextW(hwnd, text, len(text)); U.GetClassNameW(hwnd, cls, len(cls))
    rect, origin = W.RECT(), W.POINT()
    require(U.GetClientRect(hwnd, C.byref(rect)) and U.ClientToScreen(hwnd, C.byref(origin)), 'geometry_failed')
    info.update(hwnd=hex(hwnd), thread_id=tid, title=text.value, window_class=cls.value,
                client_width=rect.right, client_height=rect.bottom,
                client_origin_screen=[origin.x, origin.y], dpi=U.GetDpiForWindow(hwnd),
                foreground=U.GetForegroundWindow() == hwnd, minimized=bool(U.IsIconic(hwnd)),
                visible=bool(U.IsWindowVisible(hwnd)))
    return info

def candidates(req):
    found, inaccessible = [], []
    pid_filter = req.get('pid')
    if pid_filter is not None:
        bounded(pid_filter, 1, 0xffffffff, 'pid')
    name = req.get('process_name')
    require(name is None or isinstance(name, str), 'invalid_process_name')
    wanted = (name.lower(),) if name else GAME_NAMES
    @EnumProc
    def visit(hwnd, _):
        if not U.IsWindowVisible(hwnd):
            return True
        pid = DWORD(); U.GetWindowThreadProcessId(hwnd, C.byref(pid))
        if pid_filter and pid_filter != pid.value:
            return True
        try:
            info = window(hwnd)
            if (pid_filter or info['process_name'].lower() in wanted) and info['client_width'] > 0 and info['client_height'] > 0:
                found.append(info)
        except Failure as e:
            if pid_filter:
                inaccessible.append(dict(pid=pid.value, error=e.code))
        return True
    U.EnumWindows(visit, 0)
    if req.get('hwnd') is not None:
        require(isinstance(req['hwnd'], str), 'invalid_hwnd')
        found = [f for f in found if f['hwnd'] == hex(int(req['hwnd'], 0))]
    return found, inaccessible

def binding_path(identifier):
    require(isinstance(identifier, str) and len(identifier) == 32 and all(c in '0123456789abcdef' for c in identifier), 'invalid_binding')
    return STATE / (identifier + '.json')

# 每次动作都重新核对窗口“身份证”，不能只相信可能被系统重复使用的窗口句柄。
def load_binding(req, foreground=False):
    path = binding_path(req.get('binding'))
    require(path.is_file(), 'binding_not_found')
    saved = json.loads(path.read_text(encoding='utf-8'))
    hwnd = int(saved['identity']['hwnd'], 0)
    now = window(hwnd)
    for field in ('hwnd', 'pid', 'process_created_filetime', 'executable', 'thread_id', 'window_class'):
        require(now[field] == saved['identity'][field], 'identity_changed', field=field)
    require(U.GetPropW(hwnd, saved['property']) == 1, 'window_recreated_or_binding_lost')
    if foreground:
        require(now['foreground'], 'focus_mismatch', identity=now)
        require(not now['minimized'] and now['visible'], 'window_unavailable')
    return saved, now

def send(inp):
    require(U.SendInput(1, C.byref(inp), C.sizeof(INPUT)) == 1, 'sendinput_failed', winerror=C.get_last_error(),
            hint='Check Windows integrity/UIPI; sandbox escalation is not a Windows administrator token.')

def make_key(vk, up=False):
    extended = vk in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2d, 0x2e, 0x6f, 0x90, 0xa3, 0xa5)
    inp = INPUT(type=1)
    inp.ki = KI(vk, U.MapVirtualKeyW(vk, 0) & 255, (1 if extended else 0) | (2 if up else 0), 0, 0)
    return inp

def make_mouse(flags, data=0, x=0, y=0):
    inp = INPUT(type=0)
    inp.mi = MI(x, y, data & 0xffffffff, flags, 0, 0)
    return inp

def cancelled(event):
    require(K.WaitForSingleObject(event, 0) != 0, 'cancelled')

def watchdog(owner, tag, kind, code):
    """Independent bounded key-up guard; no general execution facility."""
    shared = mmap.mmap(-1, 8, tagname=tag)
    h = K.OpenProcess(0x100000, False, owner)  # SYNCHRONIZE, never VM rights
    cancel = K.CreateEventW(None, True, False, EVENT_NAME)
    shared[1] = 1
    deadline = time.monotonic() + 3.5
    while shared[0] != 2:
        if not h or K.WaitForSingleObject(h, 10) == 0 or time.monotonic() > deadline or K.WaitForSingleObject(cancel, 0) == 0:
            if shared[0] == 1:
                try:
                    send(make_key(code, True) if kind == 'key' else make_mouse(code))
                    shared[0] = 2
                except Failure:
                    shared[2] = 1
            break
        time.sleep(.005)
    if h: K.CloseHandle(h)
    if cancel: K.CloseHandle(cancel)
    if shared[0] != 1:
        record = STATE/'active-guard.json'
        try:
            if record.exists() and json.loads(record.read_text())['tag'] == tag: record.unlink()
        except (OSError, ValueError, KeyError): pass
    shared.close()

# 真正按下鼠标前再查一次：前台、窗口几何、实际指针和遮挡都必须仍然正确。
def verify_pointer(req, expected):
    _, now = load_binding(req, foreground=True)
    for field in ('client_width', 'client_height', 'client_origin_screen', 'dpi'):
        require(now[field] == expected[field], 'geometry_changed_before_input')
    sx, sy = now['client_origin_screen'][0] + req['x'], now['client_origin_screen'][1] + req['y']
    cursor = W.POINT()
    cursor_ok=bool(U.GetCursorPos(C.byref(cursor)))
    require(cursor_ok and [cursor.x, cursor.y] == [sx, sy], 'pointer_changed_before_input',
            expected_screen=[sx,sy], actual_screen=[cursor.x,cursor.y] if cursor_ok else None,
            client_point=[req['x'],req['y']], virtual_desktop=[U.GetSystemMetrics(i) for i in (76,77,78,79)])
    hit = U.WindowFromPoint(W.POINT(sx, sy))
    require(hit and U.GetAncestor(hit, 2) == int(now['hwnd'], 0), 'point_occluded')

# 原地滚轮只读取当前位置；第二次采样要求逐像素相同，绝不偷偷移动或拉回指针。
def verify_current_pointer(req, expected, expected_screen=None):
    _, now = load_binding(req, foreground=True)
    for field in ('client_width', 'client_height', 'client_origin_screen', 'dpi'):
        require(now[field] == expected[field], 'geometry_changed_before_input')
    cursor = W.POINT()
    require(U.GetCursorPos(C.byref(cursor)), 'cursor_unavailable')
    screen = [cursor.x, cursor.y]
    client = [cursor.x-now['client_origin_screen'][0], cursor.y-now['client_origin_screen'][1]]
    vx, vy, vw, vh = [U.GetSystemMetrics(i) for i in (76, 77, 78, 79)]
    if expected_screen is not None:
        require(screen == expected_screen, 'pointer_changed_before_input', expected_screen=expected_screen,
                actual_screen=screen, client_point=client, virtual_desktop=[vx, vy, vw, vh])
    require(vw > 1 and vh > 1 and vx <= cursor.x < vx+vw and vy <= cursor.y < vy+vh, 'point_offscreen')
    require(0 <= client[0] < now['client_width'] and 0 <= client[1] < now['client_height'],
            'point_outside_client', actual_screen=screen, client_point=client)
    hit = U.WindowFromPoint(cursor)
    require(hit and U.GetAncestor(hit, 2) == int(now['hwnd'], 0), 'point_occluded')
    return screen, client, now


# 先让独立释放守卫就绪，再发送按下；调用方退出或失焦后仍要释放本次按键。
def hold(req, event, kind, code, duration, expected=None, decision_stamp=None):
    # No persistent key-down operation. Guard is ready before any down is sent.
    tag = NAMESPACE + '-guard-' + uuid.uuid4().hex
    shared = mmap.mmap(-1, 8, tagname=tag)
    record = STATE/'active-guard.json'
    require(not record.exists(), 'release_unconfirmed', hint='Call stop/release before further input.')
    record.write_text(json.dumps(dict(tag=tag, owner=os.getpid(), kind=kind, code=code)), encoding='utf-8')
    try:
        child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--watchdog', str(os.getpid()), tag, kind, str(code)],
                                 creationflags=subprocess.CREATE_NO_WINDOW)
    except BaseException:
        record.unlink(missing_ok=True); shared.close(); raise
    release = make_key(code, True) if kind == 'key' else make_mouse(code)
    ready_deadline = time.monotonic() + 1.5
    try:
        while shared[1] != 1:
            require(child.poll() is None and time.monotonic() < ready_deadline, 'release_guard_unavailable')
            cancelled(event); time.sleep(.005)
        load_binding(req, foreground=True); cancelled(event)
        if decision_stamp is not None:
            import dialogue
            require(0<=(dialogue.qpc100ns()-decision_stamp)/10000<=3000,'stale_decision')
        if kind == 'mouse':
            verify_pointer(req, expected)
            require(not U.GetAsyncKeyState({4: 1, 16: 2, 64: 4}[code]) & 0x8000, 'button_already_down')
        else:
            require(not U.GetAsyncKeyState(code) & 0x8000, 'key_already_down')
        shared[0] = 1
        if kind == 'key': send(make_key(code))
        else: send(make_mouse({4: 2, 16: 8, 64: 32}[code]))
        deadline = time.monotonic() + duration / 1000
        while time.monotonic() < deadline:
            cancelled(event); load_binding(req, foreground=True); time.sleep(.01)
    finally:
        if shared[0] == 1:
            # Releasing our own down is intentionally allowed after focus loss.
            send(release)
        shared[0] = 2
        child.wait(timeout=2)
        shared.close()
        record.unlink(missing_ok=True)

KEYS = {'ENTER': 13, 'ESC': 27, 'SPACE': 32, 'TAB': 9, 'BACKSPACE': 8,
        'LEFT': 37, 'UP': 38, 'RIGHT': 39, 'DOWN': 40, 'SHIFT': 160, 'CTRL': 162, 'ALT': 164,
        'HOME': 36, 'END': 35, 'PAGEUP': 33, 'PAGEDOWN': 34, 'DELETE': 46, 'INSERT': 45}
KEYS.update({c: ord(c) for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'})
KEYS.update({'F' + str(i): 111+i for i in range(1, 13)})
FIELDS = {
    'dialogue_round': {'binding','enable_input','profile','activate_once','max_ms','max_actions','round_id'},
    'dialogue_status': {'round_id'},
    'query': {'pid', 'process_name', 'hwnd'}, 'bind': {'pid', 'process_name', 'hwnd'},
    'inspect': {'binding'}, 'unbind': {'binding'}, 'capture': {'binding', 'timeout_ms'},
    'activate': {'binding', 'enable_input', 'timeout_ms'},
    'move': {'binding', 'enable_input', 'x', 'y'},
    'click': {'binding', 'enable_input', 'x', 'y', 'button', 'duration_ms'},
    'key': {'binding', 'enable_input', 'key', 'duration_ms'},
    'wheel': {'binding', 'enable_input', 'x', 'y', 'delta'},
    'wheel_current': {'binding', 'enable_input', 'delta'},
    'stop': set(), 'release': set(), 'shutdown': set(), 'ping': set()}
INPUT_OPS = ('activate', 'move', 'click', 'key', 'wheel', 'wheel_current', 'dialogue_round')

def request_cancel():
    h=K.CreateEventW(None,True,False,EVENT_NAME)
    if h:K.SetEvent(h);K.CloseHandle(h)

# 固定操作分发器：先检查字段白名单与授权，再校验绑定；同目录一次只执行一个动作。
def dispatch(req, allow_input=True, bridge=False, fixture_pid=None, _nested=False, _ready_event=None, _decision_stamp=None):
    require(isinstance(req, dict), 'request_must_be_object')
    op = req.get('op')
    require(isinstance(op, str) and op in FIELDS, 'unknown_operation')
    require(set(req) <= FIELDS[op] | {'op'}, 'unknown_field')
    if op=='dialogue_status':
        import dialogue
        return dialogue.status(req.get('round_id'))
    STATE.mkdir(exist_ok=True); SHOTS.mkdir(exist_ok=True)
    event = K.CreateEventW(None, True, False, EVENT_NAME)
    mutex = K.CreateMutexW(None, False, NAMESPACE + '-operation')
    require(event and mutex, 'synchronization_unavailable')
    locked = False
    try:
        if op in ('stop', 'release', 'shutdown'):
            K.SetEvent(event)
            acquired = K.WaitForSingleObject(mutex, 3500)
            if acquired in (0, 0x80):
                locked = True
                deadline = time.monotonic() + 3.5
                while (STATE/'active-guard.json').exists():
                    require(time.monotonic() < deadline, 'release_unconfirmed', released=False)
                    time.sleep(.01)
                return dict(status='success', stopped=True, released=True)
            raise Failure('stop_timeout', released=False)
        if op == 'ping':
            return dict(status='success', elevated=elevated(), input_enabled=allow_input)
        require(K.WaitForSingleObject(mutex, 0) in (0, 0x80), 'busy')
        locked = True
        if _nested:cancelled(event)
        else:K.ResetEvent(event)
        if _ready_event:_ready_event.set()
        if op in INPUT_OPS:
            require(req.get('enable_input') is True and allow_input, 'input_disabled')
        if op in ('query', 'bind'):
            found, inaccessible = candidates(req)
            if bridge:
                found = [f for f in found if f['process_name'].lower() in GAME_NAMES or f['pid'] == fixture_pid]
            if op == 'query':
                return dict(status='ambiguous' if len(found)>1 else 'success' if found else 'not_found', candidates=found, inaccessible=inaccessible)
            require(len(found) == 1, 'ambiguous_target' if found else 'target_not_found', candidates=found, inaccessible=inaccessible)
            info = found[0]; identifier = uuid.uuid4().hex
            prop = 'BGIDebugBinding-' + identifier
            require(U.SetPropW(int(info['hwnd'], 0), prop, HANDLE(1)), 'binding_marker_denied', winerror=C.get_last_error(),
                    hint='Use ordinary UAC bridge for a higher-integrity window; no bypass.')
            saved = dict(binding=identifier, property=prop, identity=info, created_utc=utc())
            try:
                binding_path(identifier).write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
            except BaseException:
                U.RemovePropW(int(info['hwnd'], 0), prop); raise
            return dict(status='success', **saved)
        saved, info = load_binding(req, foreground=op in INPUT_OPS and op not in ('activate','dialogue_round'))
        hwnd = int(info['hwnd'], 0)
        if bridge:
            require(info['process_name'].lower() in GAME_NAMES or info['pid'] == fixture_pid, 'bridge_target_not_allowed')
        if op == 'inspect': return dict(status='success', identity=info)
        if op == 'dialogue_round':
            import dialogue
            return dialogue.run_round(req,event,lambda r,stamp=None:safe_dispatch(r,allow_input=allow_input,bridge=bridge,fixture_pid=fixture_pid,_nested=True,_decision_stamp=stamp))
        if op == 'unbind':
            U.RemovePropW(hwnd, saved['property']); binding_path(req['binding']).unlink()
            return dict(status='success')
        if op == 'capture':
            require(not info['minimized'] and info['visible'], 'window_unavailable', identity=info)
            timeout = bounded(req.get('timeout_ms', 3000), 1, 10000, 'timeout_ms')
            started = utc(); begin = time.monotonic()
            path = SHOTS / (D.datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex + '.png')
            child = subprocess.Popen([str(ROOT/'capture.exe'), info['hwnd'], str(path), str(timeout), EVENT_NAME],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                while child.poll() is None:
                    cancelled(event)
                    require(time.monotonic()-begin < timeout/1000, 'timeout')
                    time.sleep(.005)
                out, err = child.communicate()
                result = json.loads(out.decode('utf-8'))
                require(result['status'] != 'error', result.get('error', 'capture_failed'), native=result)
                _, after = load_binding(req)
                for field in ('client_width', 'client_height', 'client_origin_screen', 'dpi'):
                    require(info[field] == after[field], 'geometry_changed')
                require(result['width'] == info['client_width'] and result['height'] == info['client_height'], 'capture_geometry_mismatch')
                result.update(path=str(path.resolve()), sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                              request_started_utc=started, completed_utc=utc(), identity=after,
                              coordinate_space='client physical pixels; PNG (0,0) = client (0,0); no scaling',
                              png_encoding='BGRA8 SDR; alpha set opaque; no enhancement')
                return result
            except BaseException:
                if child.poll() is None: child.kill()
                child.communicate(); path.unlink(missing_ok=True); raise
        require(not info['elevated'] or elevated(), 'privilege_required', hint='Sandbox permission is not Windows elevation. Use normal UAC bridge.')
        if op == 'activate':
            timeout = bounded(req.get('timeout_ms', 1000), 1, 2000, 'timeout_ms')
            if info['minimized']: U.ShowWindowAsync(hwnd, 9)
            U.SetForegroundWindow(hwnd)
            deadline = time.monotonic() + timeout/1000
            while time.monotonic() < deadline:
                cancelled(event)
                _, info = load_binding(req)
                if info['foreground'] and not info['minimized']: return dict(status='success', identity=info)
                time.sleep(.01)
            raise Failure('activation_refused', identity=info)
        if op == 'wheel_current':
            delta = bounded(req.get('delta'), -1200, 1200, 'delta')
            screen, _, _ = verify_current_pointer(req, info)
            cancelled(event)
            screen, client, now = verify_current_pointer(req, info, screen)
            cancelled(event)
            send(make_mouse(0x800, delta))
            return dict(status='success', action=op, identity=now, released=True,
                        screen_point=screen, client_point=client, delta=delta)
        if op in ('move', 'click', 'wheel'):
            x = bounded(req.get('x'), 0, info['client_width']-1, 'x')
            y = bounded(req.get('y'), 0, info['client_height']-1, 'y')
            if op == 'click':
                button = req.get('button', 'left')
                require(button in ('left', 'right', 'middle'), 'invalid_button')
                duration = bounded(req.get('duration_ms', 80), 30, 2000, 'duration_ms')
                vk, up = {'left': (1, 4), 'right': (2, 16), 'middle': (4, 64)}[button]
                require(not U.GetAsyncKeyState(vk) & 0x8000, 'button_already_down')
            if op == 'wheel': delta = bounded(req.get('delta'), -1200, 1200, 'delta')
            _, info = load_binding(req, foreground=True)
            sx, sy = info['client_origin_screen'][0]+x, info['client_origin_screen'][1]+y
            # Reject overlays/other windows at the actual client point, even while target is foreground.
            hit = U.WindowFromPoint(W.POINT(sx, sy))
            require(hit and U.GetAncestor(hit, 2) == hwnd, 'point_occluded')
            vx, vy, vw, vh = [U.GetSystemMetrics(i) for i in (76, 77, 78, 79)]
            require(vw > 1 and vh > 1 and vx <= sx < vx+vw and vy <= sy < vy+vh, 'point_offscreen')
            cancelled(event); load_binding(req, foreground=True)
            # Aim at the pixel bin's center; endpoint interpolation can land one pixel left/up.
            nx=((sx-vx)*2+1)*65536//(vw*2)
            ny=((sy-vy)*2+1)*65536//(vh*2)
            send(make_mouse(0x8000 | 0x4000 | 1, x=nx, y=ny))
            if op == 'click': hold(req, event, 'mouse', up, duration, expected=info, decision_stamp=_decision_stamp)
            if op == 'wheel':
                verify_pointer(req, info); cancelled(event); send(make_mouse(0x800, delta))
        if op == 'key':
            key = req.get('key')
            require(isinstance(key, str) and key.upper() in KEYS, 'invalid_key', allowed=list(KEYS))
            vk = KEYS[key.upper()]
            require(not U.GetAsyncKeyState(vk) & 0x8000, 'key_already_down')
            duration = bounded(req.get('duration_ms', 80), 30, 2000, 'duration_ms')
            hold(req, event, 'key', vk, duration, decision_stamp=_decision_stamp)
        return dict(status='success', action=op, identity=load_binding(req)[1], released=True)
    finally:
        if locked: K.ReleaseMutex(mutex)
        K.CloseHandle(mutex); K.CloseHandle(event)

def safe_dispatch(req, **kwargs):
    try:
        return {'protocol':1, **dispatch(req, **kwargs)}
    except Failure as e:
        return dict(protocol=1, status='error', error=e.code, **e.details)
    except KeyboardInterrupt:
        return dict(protocol=1, status='error', error='cancelled')
    except Exception as e:
        return dict(protocol=1, status='error', error=type(e).__name__, message=str(e))

# 后台只监听本机，执行同一套固定操作；令牌认证、输入开关和到期退出分别生效。
def bridge_server(allow_input=False, ttl=900, idle=120, fixture_pid=None):
    """One expiring loopback endpoint. Only FIELDS operations; no shell/paths/code."""
    BRIDGE_STATE.mkdir(exist_ok=True)
    protect_state(BRIDGE_STATE)
    session_mutex = K.CreateMutexW(None, False, NAMESPACE + '-bridge')
    require(session_mutex and K.WaitForSingleObject(session_mutex, 0) in (0, 0x80), 'bridge_already_running')
    secret = secrets.token_urlsafe(32)
    end, last = time.monotonic()+ttl, [time.monotonic()]
    stopping = threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_POST(self):
            if self.path != '/v1' or not secrets.compare_digest(self.headers.get('Authorization', ''), 'Bearer '+secret):
                self.send_error(403); return
            if time.monotonic() >= end or stopping.is_set(): self.send_error(410); return
            self.connection.settimeout(2)
            try:
                size = int(self.headers.get('Content-Length', '0'))
                require(0 < size <= 16384, 'invalid_request_size')
                req = json.loads(self.rfile.read(size))
                last[0] = time.monotonic()
                # A killed/timed-out caller must not leave a dialogue sending input in the background.
                monitor_done=threading.Event()
                operation_ready=threading.Event()
                if isinstance(req,dict) and req.get('op')=='dialogue_round':
                    def watch_disconnect():
                        import select,socket
                        while not operation_ready.wait(.05):
                            if monitor_done.is_set():return
                        while not monitor_done.wait(.05):
                            try:
                                if select.select([self.connection],[],[],0)[0] and self.connection.recv(1,socket.MSG_PEEK)==b'':
                                    if not monitor_done.is_set():request_cancel()
                                    return
                            except OSError:
                                if not monitor_done.is_set():request_cancel()
                                return
                    threading.Thread(target=watch_disconnect,daemon=True).start()
                try:result = safe_dispatch(req, allow_input=allow_input, bridge=True, fixture_pid=fixture_pid,_ready_event=operation_ready)
                finally:monitor_done.set()
                if isinstance(req, dict) and req.get('op') == 'shutdown': stopping.set()
            except Exception as e:
                result = dict(status='error', error='invalid_request', message=str(e))
            data = json.dumps(result, ensure_ascii=False).encode('utf-8')
            self.send_response(200); self.send_header('Content-Type', 'application/json; charset=utf-8')
            try:
                self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)
            except ConnectionError:
                pass  # A disconnected round caller was already cancelled; result remains on disk.
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.timeout = .2
    config = dict(port=server.server_address[1], secret=secret, pid=os.getpid(), elevated=elevated(),
                  input_enabled=allow_input, created_utc=utc(), ttl_seconds=ttl, idle_seconds=idle)
    path = BRIDGE_STATE/'bridge.json'
    path.write_text(json.dumps(config, indent=2), encoding='utf-8')
    if fixture_pid is None:
        LAUNCH_STATUS.write_text(json.dumps(dict(status='ready', pid=os.getpid(), elevated=elevated(),
            input_enabled=allow_input, ttl_seconds=ttl, idle_seconds=idle, time_utc=utc()), indent=2), encoding='utf-8')
    try:
        while not stopping.is_set() and time.monotonic()<end and time.monotonic()-last[0]<idle:
            server.handle_request()
    finally:
        stopping.set(); safe_dispatch({'op':'stop'})
        server.server_close()
        if path.exists() and json.loads(path.read_text())['secret'] == secret: path.unlink()
        if fixture_pid is None:
            LAUNCH_STATUS.write_text(json.dumps(dict(status='stopped', pid=os.getpid(), time_utc=utc()), indent=2), encoding='utf-8')
        K.ReleaseMutex(session_mutex); K.CloseHandle(session_mutex)

# 调用方只需发送业务JSON；认证令牌从本机受保护目录读取，不应打印或提交。
def via_bridge(req):
    config = json.loads((BRIDGE_STATE/'bridge.json').read_text(encoding='utf-8'))
    budget=15
    if isinstance(req,dict) and req.get('op')=='dialogue_round':
        requested=req.get('max_ms',45000)
        budget=(min(90000,max(3000,requested))/1000+10) if type(requested) is int else 15
    connection = http.client.HTTPConnection('127.0.0.1', config['port'], timeout=budget)
    try:
        connection.request('POST', '/v1', json.dumps(req).encode('utf-8'),
                           {'Authorization':'Bearer '+config['secret'], 'Content-Type':'application/json'})
        response = connection.getresponse()
        require(response.status == 200, 'bridge_http_error', http_status=response.status)
        return json.loads(response.read(65536))
    finally: connection.close()

def main():
    args = sys.argv[1:]
    if args and args[0] == '--watchdog':
        watchdog(int(args[1]), args[2], args[3], int(args[4])); return
    if args and args[0] == '--bridge':
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument('--bridge', action='store_true'); parser.add_argument('--allow-input', action='store_true')
        parser.add_argument('--ttl', type=int, default=900); parser.add_argument('--idle', type=int, default=120)
        opt = parser.parse_args()
        bounded(opt.ttl, 5, 1800, 'ttl'); bounded(opt.idle, 2, 300, 'idle')
        try:
            bridge_server(opt.allow_input, opt.ttl, opt.idle)
        except Exception as exc:
            details = dict(status='failed', pid=os.getpid(), error=type(exc).__name__, message=str(exc), time_utc=utc())
            if isinstance(exc, Failure): details.update(error=exc.code, details=exc.details)
            LAUNCH_STATUS.write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding='utf-8')
            U.MessageBoxW(None, '调试桥接启动失败。请把同目录 bridge-launch.json 提供给主会话。', '调试工具启动失败', 0x10)
            sys.exit(1)
        return
    remote = bool(args and args[0] == '--via-bridge')
    if remote: args.pop(0)
    try:
        require(len(args)<=1, 'usage', hint='python debug_tool.py [--via-bridge] [request.json]; otherwise JSON on stdin')
        data = Path(args[0]).read_text(encoding='utf-8-sig') if args else sys.stdin.read(16385)
        require(len(data.encode('utf-8'))<=16384, 'invalid_request_size')
        req = json.loads(data)
        result = via_bridge(req) if remote else safe_dispatch(req)
    except Exception as e:
        result = dict(protocol=1, status='error', error=e.code if isinstance(e, Failure) else type(e).__name__, message=str(e))
    print(json.dumps(result, ensure_ascii=False), flush=True)
    sys.exit(1 if result.get('status') == 'error' else 0)

if __name__ == '__main__':
    sys.modules.setdefault('debug_tool',sys.modules[__name__])
    main()
