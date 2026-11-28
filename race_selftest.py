"""Controlled pointer/window changes while the release guard starts; owned window only."""
import debug_tool as t
import ctypes as C
import json
import subprocess
import sys
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parent
fixture=None;completed=False;error=None;tests=[]
def check(name,ok,**kw):
    tests.append(dict(test=name,passed=bool(ok),**kw));print(name,'PASS' if ok else 'FAIL',flush=True);assert ok,(name,kw)
def command(op,**kw):
    fixture.stdin.write(json.dumps(dict(op=op,**kw))+'\n');fixture.stdin.flush();return json.loads(fixture.stdout.readline())
def slow_click(b):
    # Test-only scheduling delay after real guard creation, never exposed in tool protocol.
    code="import debug_tool as t,time,json;original=t.subprocess.Popen\ndef delayed(*a,**k):\n p=original(*a,**k);time.sleep(.4);return p\nt.subprocess.Popen=delayed\nprint(json.dumps(t.safe_dispatch("+repr(dict(op='click',binding=b,enable_input=True,x=140,y=150))+")),flush=True)"
    return subprocess.Popen([sys.executable,'-c',code],cwd=ROOT,stdout=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
def await_pointer(info):
    expected=[info['client_origin_screen'][0]+140,info['client_origin_screen'][1]+150];deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        p=t.W.POINT();t.U.GetCursorPos(C.byref(p))
        if [p.x,p.y]==expected:return
        time.sleep(.002)
    raise AssertionError('pointer move did not arrive')
try:
    fixture=subprocess.Popen([sys.executable,str(ROOT/'fixture.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
    assert json.loads(fixture.stdout.readline())['ready']
    bound=t.safe_dispatch({'op':'bind','pid':fixture.pid});assert bound['status']=='success',bound
    b=bound['binding'];command('focus')
    info=t.safe_dispatch({'op':'inspect','binding':b})['identity']
    t.safe_dispatch(dict(op='move',binding=b,enable_input=True,x=30,y=40))
    worker=slow_click(b);await_pointer(info)
    command('move',geometry='520x340+380+260')
    result=json.loads(worker.communicate(timeout=4)[0])
    check('window_moves_while_guard_starts',result.get('error')=='geometry_changed_before_input',result=result)
    events=command('events')['events'];check('no_click_after_geometry_race',not any(e['kind']=='click' for e in events))
    command('focus');info=t.safe_dispatch({'op':'inspect','binding':b})['identity']
    t.safe_dispatch(dict(op='move',binding=b,enable_input=True,x=30,y=40))
    worker=slow_click(b);await_pointer(info)
    t.api(t.U,'SetCursorPos',t.BOOL,C.c_int,C.c_int)(info['client_origin_screen'][0]+200,info['client_origin_screen'][1]+200)
    result=json.loads(worker.communicate(timeout=4)[0])
    check('pointer_moves_while_guard_starts',result.get('error')=='pointer_changed_before_input',result=result)
    events=command('events')['events'];check('no_click_after_pointer_race',not any(e['kind']=='click' for e in events))
    completed=True
except BaseException as exc:error=repr(exc);raise
finally:
    if fixture and fixture.poll() is None:fixture.terminate();fixture.wait(timeout=3)
    (ROOT/'RACE_SELFTEST.json').write_text(json.dumps(dict(time_utc=t.utc(),completed=completed,error=error,
        passed=completed and len(tests)==4 and all(r['passed'] for r in tests),tests=tests),ensure_ascii=False,indent=2),encoding='utf-8')
