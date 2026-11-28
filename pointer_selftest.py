"""Exact-pixel movement and one-pixel race regression, using only an owned fixture."""
import ctypes as C
import json
from pathlib import Path
import subprocess
import sys
import debug_tool as t
ROOT=Path(__file__).resolve().parent
tests=[];fixture=None;binding=None;completed=False;error=None

def check(name,passed,**details):
 tests.append(dict(test=name,passed=bool(passed),**details));print(name,'PASS' if passed else 'FAIL',flush=True);assert passed,(name,details)
def command(op,**kw):
 fixture.stdin.write(json.dumps(dict(op=op,**kw))+'\n');fixture.stdin.flush();return json.loads(fixture.stdout.readline())
def position():
 p=t.W.POINT();assert t.U.GetCursorPos(C.byref(p));return [p.x,p.y]
try:
 fixture=subprocess.Popen([sys.executable,'-X','utf8','-B',str(ROOT/'fixture.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True,creationflags=subprocess.CREATE_NO_WINDOW)
 ready=json.loads(fixture.stdout.readline());assert ready['ready']
 bound=t.safe_dispatch(dict(op='bind',pid=fixture.pid,hwnd=ready['hwnd']));assert bound['status']=='success',bound;binding=bound['binding']
 command('move',geometry='520x340+0+0');command('focus')
 info=t.load_binding({'binding':binding},foreground=True)[1]
 for x in range(1,25):
  r=t.safe_dispatch(dict(op='move',binding=binding,enable_input=True,x=x,y=20));actual=position();expected=[info['client_origin_screen'][0]+x,info['client_origin_screen'][1]+20]
  check('exact_edge_pixel_'+str(x),r['status']=='success' and actual==expected,expected=expected,actual=actual)
 r=t.safe_dispatch(dict(op='click',binding=binding,enable_input=True,x=5,y=20))
 check('edge_click_succeeds',r['status']=='success' and r.get('released') is True,result=r)
 events=command('events')['events'];clicks=[e for e in events if e['kind']=='click']
 check('received_exact_client_click',len(clicks)==1 and [clicks[0]['x'],clicks[0]['y']]==[5,20],clicks=clicks)
 original=t.subprocess.Popen
 def drift_after_guard_starts(*args,**kwargs):
  p=original(*args,**kwargs)
  cursor=position();t.api(t.U,'SetCursorPos',t.BOOL,C.c_int,C.c_int)(cursor[0]+1,cursor[1]);return p
 t.subprocess.Popen=drift_after_guard_starts
 try:r=t.safe_dispatch(dict(op='click',binding=binding,enable_input=True,x=5,y=20))
 finally:t.subprocess.Popen=original
 check('one_pixel_actual_drift_rejected',r.get('error')=='pointer_changed_before_input' and r.get('expected_screen')==[info['client_origin_screen'][0]+5,info['client_origin_screen'][1]+20]
       and r.get('actual_screen')==[r['expected_screen'][0]+1,r['expected_screen'][1]],result=r)
 events=command('events')['events'];check('no_mouse_down_on_drift',len([e for e in events if e['kind']=='click'])==1)
 r=t.safe_dispatch(dict(op='click',binding=binding,enable_input=True,x=-1,y=20));check('negative_coordinate_rejected',r.get('error')=='invalid_argument',result=r)
 r=t.safe_dispatch(dict(op='click',binding=binding,x=5,y=20));check('input_default_disabled',r.get('error')=='input_disabled',result=r)
 check('mouse_released_and_no_guard',not t.U.GetAsyncKeyState(1)&0x8000 and not (t.STATE/'active-guard.json').exists())
 completed=True
except BaseException as exc:error=repr(exc);raise
finally:
 if binding:t.safe_dispatch(dict(op='unbind',binding=binding))
 if fixture and fixture.poll() is None:fixture.terminate();fixture.wait(timeout=3)
 (ROOT/'POINTER_SELFTEST.json').write_text(json.dumps(dict(time_utc=t.utc(),completed=completed,error=error,tests=tests,
  passed=completed and len(tests)==31 and all(x['passed'] for x in tests),game_actions=0),ensure_ascii=False,indent=2),encoding='utf-8')
