"""Default: isolated mocks, no WinDLL calls. --owned-window: explicit desktop test."""
import ast
import copy
import ctypes as C
from ctypes import wintypes as W
import datetime as D
import json
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent
TESTS = []


def check(name, ok, **details):
    TESTS.append(dict(test=name, passed=bool(ok), **details))
    print(name, 'PASS' if ok else 'FAIL', flush=True)
    assert ok, (name, details)


def mock_tests():
    # Execute only these declarations; module initialization and all DLL loading are excluded.
    names = {'MI', 'KI', 'HI', 'IU', 'INPUT', 'Failure', 'require', 'bounded', 'binding_path',
             'load_binding', 'make_mouse', 'send', 'cancelled', 'verify_current_pointer', 'dispatch', 'safe_dispatch'}
    source = ast.parse((ROOT/'debug_tool.py').read_text(encoding='utf-8-sig'))
    selected = [n for n in source.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names
                or isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in ('FIELDS', 'INPUT_OPS') for t in n.targets)]
    declaration = compile(ast.Module(body=selected, type_ignores=[]), str(ROOT/'debug_tool.py'), 'exec')
    identity = dict(hwnd='0x1234', pid=123, process_created_filetime=100, executable='owned.exe', thread_id=456,
                    window_class='Owned', process_name='owned.exe', client_width=520, client_height=340,
                    client_origin_screen=[200, 100], dpi=144, foreground=True, visible=True, minimized=False, elevated=False)
    binding = 'a'*32

    class Harness:
        def __init__(self):
            self.packets = []; self.positions = [[260, 160], [260, 160]]; self.windows = [copy.deepcopy(identity) for _ in range(3)]
            self.hits = [0x1234, 0x1234]; self.roots = [0x1234, 0x1234]; self.markers = [1, 1, 1]
            self.metrics = [0, 0, 3840, 2160]; self.cancel_at = None; self.cancel_calls = 0
            self.load_calls = 0; self.releases = 0; self.closes = []; self.admin = True; self.file_exists = True
            saved = dict(identity=identity, property='owned-marker')
            class File:
                def mkdir(path, **kw): pass
                def __truediv__(path, name): return path
                def is_file(path): return self.file_exists
                def read_text(path, **kw): return json.dumps(saved)
            def cursor(out):
                pos = self.positions.pop(0)
                if pos is None: return 0
                point = C.cast(out, C.POINTER(W.POINT)).contents
                point.x, point.y = pos
                return 1
            def window(hwnd):
                self.load_calls += 1
                return self.windows.pop(0)
            def wait(handle, ms):
                if handle == 'mutex': return 0
                self.cancel_calls += 1
                return 0 if self.cancel_at == self.cancel_calls else 258
            def send_input(count, pointer, size):
                packet = C.cast(pointer, C.POINTER(self.ns['INPUT'])).contents
                self.packets.append(dict(type=packet.type, flags=packet.mi.dwFlags, data=packet.mi.mouseData,
                                         dx=packet.mi.dx, dy=packet.mi.dy))
                return 1
            self.ns = dict(C=C, W=W, DWORD=W.DWORD, UPTR=C.c_size_t, json=json, STATE=File(), SHOTS=File(),
                           EVENT_NAME='mock-event', NAMESPACE='mock', GAME_NAMES=('yuanshen.exe',),
                           elevated=lambda: self.admin, window=window)
            self.ns['U'] = SimpleNamespace(GetCursorPos=cursor, GetPropW=lambda *a: self.markers.pop(0),
                GetSystemMetrics=lambda i: self.metrics[i-76], WindowFromPoint=lambda p: self.hits.pop(0),
                GetAncestor=lambda *a: self.roots.pop(0), SendInput=send_input)
            self.ns['K'] = SimpleNamespace(CreateEventW=lambda *a: 'event', CreateMutexW=lambda *a: 'mutex',
                WaitForSingleObject=wait, ResetEvent=lambda *a: None,
                ReleaseMutex=lambda *a: setattr(self, 'releases', self.releases+1), CloseHandle=self.closes.append)
            exec(declaration, self.ns)

        def call(self, extra=None, **kw):
            req = dict(op='wheel_current', binding=binding, enable_input=True, delta=120)
            if extra: req.update(extra)
            return self.ns['safe_dispatch'](req, **kw)

    for delta in (-1200, -120, 0, 120, 240, 1200):
        h = Harness(); result = h.call(dict(delta=delta))
        check('mock_wheel_only_'+str(delta), result.get('status')=='success' and result.get('screen_point')==[260,160]
              and result.get('client_point')==[60,60] and result.get('delta')==delta and result.get('released') is True
              and h.packets==[dict(type=0,flags=0x800,data=delta&0xffffffff,dx=0,dy=0)]
              and h.releases==1 and len(h.closes)==2, result=result)

    def rejected(name, error, setup=lambda h: None, extra=None, **kw):
        h=Harness(); setup(h); result=h.call(extra, **kw)
        check('mock_'+name, result.get('error')==error and not h.packets, result=result)
        return result

    for value in (None, True, 1.0, '120', -1201, 1201):
        rejected('invalid_delta_'+repr(value), 'invalid_argument', extra=dict(delta=value))
    for value in (None, False, 1):
        rejected('explicit_input_'+repr(value), 'input_disabled', extra=dict(enable_input=value))
    rejected('session_input_disabled', 'input_disabled', allow_input=False)
    for name in ('x','y','shell'):
        rejected('unknown_field_'+name, 'unknown_field', extra={name:0})
    rejected('invalid_binding', 'invalid_binding', extra=dict(binding='stale'))
    rejected('missing_binding', 'binding_not_found', lambda h: setattr(h,'file_exists',False))
    rejected('privilege_required', 'privilege_required', lambda h: (h.windows[0].update(elevated=True), setattr(h,'admin',False)))
    rejected('bridge_target_filter', 'bridge_target_not_allowed', bridge=True)
    for field, value in dict(hwnd='0x4321',pid=124,process_created_filetime=101,executable='other.exe',thread_id=457,window_class='Other').items():
        rejected('identity_'+field, 'identity_changed', lambda h, f=field,v=value: h.windows[2].update({f:v}))
    rejected('binding_marker_lost', 'window_recreated_or_binding_lost', lambda h: h.markers.__setitem__(2,0))
    for index in (0,2):
        rejected('focus_check_'+str(index), 'focus_mismatch', lambda h,i=index: h.windows[i].update(foreground=False))
    for field, value in (('minimized',True),('visible',False)):
        rejected('window_'+field, 'window_unavailable', lambda h,f=field,v=value: h.windows[2].update({f:v}))
    for field,value in dict(client_width=521,client_height=341,client_origin_screen=[201,100],dpi=96).items():
        rejected('geometry_'+field,'geometry_changed_before_input',lambda h,f=field,v=value:h.windows[2].update({f:v}))
    for index in (0,1):
        rejected('cursor_unavailable_'+str(index), 'cursor_unavailable', lambda h,i=index:h.positions.__setitem__(i,None))
    for point in ([261,160],[260,161]):
        r=rejected('strict_pixel_'+str(point),'pointer_changed_before_input',lambda h,p=point:h.positions.__setitem__(1,p))
        check('mock_drift_diagnostics_'+str(point),r.get('expected_screen')==[260,160] and r.get('actual_screen')==point)
    for point in ([199,160],[720,160],[260,99],[260,440]):
        rejected('outside_client_'+str(point),'point_outside_client',lambda h,p=point:h.positions.__setitem__(0,p))
    rejected('offscreen','point_offscreen',lambda h:setattr(h,'metrics',[300,200,100,100]))
    rejected('invalid_desktop','point_offscreen',lambda h:setattr(h,'metrics',[0,0,1,2160]))
    for index in (0,1):
        rejected('no_hit_'+str(index),'point_occluded',lambda h,i=index:h.hits.__setitem__(i,0))
        rejected('foreign_root_'+str(index),'point_occluded',lambda h,i=index:h.roots.__setitem__(i,0x9999))
    for index in (1,2):
        rejected('cancel_'+str(index),'cancelled',lambda h,i=index:setattr(h,'cancel_at',i))
    h=Harness();h.metrics=[-1920,-1080,3840,2160]
    for win in h.windows:win['client_origin_screen']=[-1800,-900]
    h.positions=[[-1740,-840],[-1740,-840]]
    r=h.call();check('mock_negative_desktop',r.get('status')=='success' and r.get('client_point')==[60,60] and len(h.packets)==1,result=r)


def owned_tests():
    import debug_tool as t
    fixture=None;binding=None;original_send=t.send;original_verify=t.verify_current_pointer
    packets=[];cleanup={};completed=False;receipt=ROOT/'WHEEL_CURRENT_OWNED.json'
    def position():
        p=W.POINT();assert t.U.GetCursorPos(C.byref(p));return [p.x,p.y]
    def command(op,**kw):
        fixture.stdin.write(json.dumps(dict(op=op,**kw))+'\n');fixture.stdin.flush()
        return json.loads(fixture.stdout.readline())
    def record(packet):
        packets.append(dict(flags=packet.mi.dwFlags,dx=packet.mi.dx,dy=packet.mi.dy,data=packet.mi.mouseData))
        original_send(packet)
    def wheel(**kw):
        return t.safe_dispatch(dict(op='wheel_current',binding=binding,enable_input=True,delta=kw.pop('delta',120),**kw))
    try:
        fixture=subprocess.Popen([sys.executable,'-X','utf8','-B',str(ROOT/'fixture.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                 text=True,creationflags=subprocess.CREATE_NO_WINDOW)
        receipt.write_text(json.dumps(dict(running=True,fixture_pid=fixture.pid,test_pid=__import__('os').getpid())),encoding='utf-8')
        ready=json.loads(fixture.stdout.readline());assert ready['ready']
        r=t.safe_dispatch(dict(op='bind',pid=fixture.pid,hwnd=ready['hwnd']));assert r['status']=='success',r
        binding=r['binding'];command('focus')
        moved=t.safe_dispatch(dict(op='move',binding=binding,enable_input=True,x=60,y=60));assert moved['status']=='success',moved
        point=position();before=command('events')['events'];t.send=record
        for delta in (120,-240):
            r=wheel(delta=delta)
            check('owned_success_'+str(delta),r.get('status')=='success' and r.get('screen_point')==point
                  and r.get('client_point')==[60,60] and position()==point,result=r)
        deadline=time.monotonic()+1
        while True:
            events=command('events')['events'][len(before):]
            if len([e for e in events if e['kind']=='wheel'])>=2 or time.monotonic()>deadline:break
            time.sleep(.01)
        check('owned_received_wheel_deltas',[e['delta'] for e in events if e['kind']=='wheel']==[120,-240],events=events)
        check('owned_wheel_packets_have_no_move',len(packets)==2 and all(p['flags']==0x800 and p['dx']==p['dy']==0 for p in packets),packets=packets)
        count=len(packets)
        for req,error in ((dict(delta=1201),'invalid_argument'),(dict(x=60),'unknown_field')):
            r=wheel(**req);check('owned_reject_'+error,r.get('error')==error and len(packets)==count,result=r)
        r=t.safe_dispatch(dict(op='wheel_current',binding=binding,delta=120))
        check('owned_input_disabled',r.get('error')=='input_disabled' and len(packets)==count,result=r)
        def drift(req,expected,expected_screen=None):
            result=original_verify(req,expected,expected_screen)
            if expected_screen is None:
                x,y=result[0];assert t.api(t.U,'SetCursorPos',t.BOOL,C.c_int,C.c_int)(x+1,y)
            return result
        t.verify_current_pointer=drift
        r=wheel();t.verify_current_pointer=original_verify
        check('owned_one_pixel_drift_rejected',r.get('error')=='pointer_changed_before_input' and r.get('actual_screen')==[point[0]+1,point[1]]
              and len(packets)==count,result=r)
        command('other');r=wheel()
        check('owned_focus_loss_rejected',r.get('error')=='focus_mismatch' and len(packets)==count,result=r)
        command('close_other');command('focus')
        check('owned_no_extra_wheel_after_rejection',len([e for e in command('events')['events'][len(before):] if e['kind']=='wheel'])==2)
        completed=True
    finally:
        t.send=original_send;t.verify_current_pointer=original_verify
        if binding:
            cleanup['unbind']=t.safe_dispatch(dict(op='unbind',binding=binding))
            cleanup['binding_removed']=not t.binding_path(binding).exists()
        if fixture and fixture.poll() is None:
            try:command('close');fixture.wait(timeout=3)
            except BaseException:fixture.terminate();fixture.wait(timeout=3)
        cleanup.update(fixture_pid=fixture.pid if fixture else None,fixture_exited=fixture is None or fixture.poll() is not None,
                       mouse_buttons_up=all(not t.U.GetAsyncKeyState(vk)&0x8000 for vk in (1,2,4)),
                       no_guard_record=not (t.STATE/'active-guard.json').exists(),bridge_started=False,game_actions=0)
        cleanup_ok=cleanup.get('binding_removed') and cleanup.get('fixture_exited') and cleanup.get('mouse_buttons_up') and cleanup.get('no_guard_record')
        TESTS.append(dict(test='owned_cleanup',passed=bool(cleanup_ok),cleanup=cleanup))
        print('owned_cleanup','PASS' if cleanup_ok else 'FAIL',flush=True)
        receipt.write_text(json.dumps(dict(time_utc=t.utc(),tests=TESTS,passed=completed and all(x['passed'] for x in TESTS) and len(TESTS)==11,
            cleanup=cleanup),ensure_ascii=False,indent=2),encoding='utf-8')
    assert cleanup_ok, cleanup


if __name__=='__main__':
    owned=sys.argv[1:]==['--owned-window']
    assert not sys.argv[1:] or owned, 'Only --owned-window is supported'
    if owned:owned_tests()
    else:
        mock_tests()
        (ROOT/'WHEEL_CURRENT_MOCK.json').write_text(json.dumps(dict(time_utc=D.datetime.now(D.timezone.utc).isoformat(),
            tests=TESTS,passed=all(t['passed'] for t in TESTS),desktop_calls=0),ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=True,tests=len(TESTS),mode='owned-window' if owned else 'isolated-mocks')),flush=True)
