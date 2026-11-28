"""Owned-window acceptance only. No game discovery, screenshots, or input."""
import debug_tool as t
import ctypes as C
import json
from pathlib import Path
import struct
import subprocess
import sys
import time
import zlib

ROOT = Path(__file__).resolve().parent
evidence = []
fixture = None

def check(name, ok, **details):
    evidence.append(dict(test=name, passed=bool(ok), **details))
    print(name, 'PASS' if ok else 'FAIL', flush=True)
    assert ok, (name, details)

def fixture_call(op, **kw):
    fixture.stdin.write(json.dumps(dict(op=op, **kw))+'\n'); fixture.stdin.flush()
    return json.loads(fixture.stdout.readline())

def call(req):
    p = subprocess.run([sys.executable, '-X', 'utf8', str(ROOT/'debug_tool.py')], input=json.dumps(req),
                       text=True, capture_output=True, timeout=15)
    return json.loads(p.stdout)

def rgb(path, x, y):
    """Read native PNG without packages; WIC emits RGB/RGBA 8-bit scanlines."""
    data = Path(path).read_bytes(); pos=8; compressed=b''
    while pos<len(data):
        n=struct.unpack('>I', data[pos:pos+4])[0]; kind=data[pos+4:pos+8]; part=data[pos+8:pos+8+n]; pos+=12+n
        if kind==b'IHDR': width,height,depth,color,_,_,interlace=struct.unpack('>IIBBBBB',part)
        if kind==b'IDAT': compressed+=part
    assert depth==8 and color in (2,6) and interlace==0
    bpp=3 if color==2 else 4; stride=width*bpp; raw=zlib.decompress(compressed); prev=bytearray(stride)
    for row in range(y+1):
        f=raw[row*(stride+1)]; cur=bytearray(raw[row*(stride+1)+1:(row+1)*(stride+1)])
        for i in range(stride):
            a=cur[i-bpp] if i>=bpp else 0; b=prev[i]; c=prev[i-bpp] if i>=bpp else 0
            p=a+b-c; pa,pb,pc=abs(p-a),abs(p-b),abs(p-c)
            predictor=(0,a,b,(a+b)//2,a if pa<=pb and pa<=pc else b if pb<=pc else c)[f]
            cur[i]=(cur[i]+predictor)&255
        prev=cur
    return list(prev[x*bpp:x*bpp+3])

def main():
    global fixture
    fixture = subprocess.Popen([sys.executable, '-X', 'utf8', str(ROOT/'fixture.py')], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    assert json.loads(fixture.stdout.readline())['ready']
    q = call({'op':'query','pid':fixture.pid})
    check('discovery', q['status']=='success' and len(q['candidates'])==1, result=q)
    r = call({'op':'bind','pid':fixture.pid}); b=r['binding']; identity=r['identity']
    check('bind_identity', identity['client_width']==520 and identity['client_height']==340 and identity['dpi']>0, result=r)
    cap = call({'op':'capture','binding':b,'timeout_ms':5000})
    check('wgc_client_current_frame', cap['status']=='success' and rgb(cap['path'],50,50)==[29,78,216]
          and rgb(cap['path'],5,5)==[255,0,0] and rgb(cap['path'],510,330)==[0,255,0], result=cap)
    fixture_call('color', value='#b91c1c')
    cap2 = call({'op':'capture','binding':b,'timeout_ms':5000})
    check('fresh_frame_after_color_change', cap2['status']=='success' and rgb(cap2['path'],50,50)==[185,28,28]
          and cap2['sha256']!=cap['sha256'] and cap2['frame_qpc_100ns']>=cap2['session_start_qpc_100ns'], result=cap2)
    fixture_call('move', geometry='520x340+380+260'); fixture_call('focus')
    inspect=call({'op':'inspect','binding':b})
    check('physical_geometry_after_move', inspect['identity']['client_origin_screen'] != identity['client_origin_screen'], result=inspect)
    moved=call({'op':'capture','binding':b,'timeout_ms':5000})
    check('crop_after_move', moved['status']=='success' and rgb(moved['path'],5,5)==[255,0,0], result=moved)
    denied=call({'op':'click','binding':b,'x':80,'y':90})
    check('input_default_disabled', denied.get('error')=='input_disabled', result=denied)
    for op, extra in [('move',dict(x=70,y=80)), ('click',dict(x=80,y=90)), ('key',dict(key='F6')), ('wheel',dict(x=80,y=90,delta=120))]:
        r=call(dict(op=op,binding=b,enable_input=True,**extra))
        check('input_'+op,r['status']=='success',result=r)
    events=fixture_call('events')['events']
    check('received_click_client_coordinates', any(e['kind']=='click' and e['x']==80 and e['y']==90 for e in events), events=events)
    check('received_key_down_up', any(e['kind']=='key_down' and e['vk']==117 for e in events)
          and any(e['kind']=='key_up' and e['vk']==117 for e in events), events=events)
    check('received_wheel',any(e['kind']=='wheel' and e['delta']==120 for e in events),events=events)
    fixture_call('other')
    q=call({'op':'query','pid':fixture.pid})
    r=call({'op':'bind','pid':fixture.pid})
    check('multiple_windows_rejected',q['status']=='ambiguous' and r.get('error')=='ambiguous_target',query=q,result=r)
    r=call({'op':'key','binding':b,'enable_input':True,'key':'B'})
    check('focus_loss_rejected',r.get('error')=='focus_mismatch',result=r)
    fixture_call('close_other'); fixture_call('focus')
    r=call({'op':'activate','binding':b,'enable_input':True})
    check('explicit_activation',r['status']=='success',result=r)
    key_req=json.dumps(dict(op='key',binding=b,enable_input=True,key='C',duration_ms=2000))
    held=subprocess.Popen([sys.executable,str(ROOT/'debug_tool.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    held.stdin.write(key_req); held.stdin.close()
    deadline=time.monotonic()+2
    while not t.U.GetAsyncKeyState(ord('C')) & 0x8000 and time.monotonic()<deadline: time.sleep(.01)
    check('hold_started',bool(t.U.GetAsyncKeyState(ord('C')) & 0x8000))
    stop=call({'op':'stop'}); held.wait(timeout=5); result=json.loads(held.stdout.read())
    check('stop_cancels_and_releases',stop['status']=='success' and result.get('error')=='cancelled'
          and not t.U.GetAsyncKeyState(ord('C')) & 0x8000,stop=stop,result=result)
    # Force owner termination: only our just-created key process, guard must send up.
    fixture_call('focus')
    held=subprocess.Popen([sys.executable,str(ROOT/'debug_tool.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    held.stdin.write(json.dumps(dict(op='key',binding=b,enable_input=True,key='D',duration_ms=2000)));held.stdin.close()
    deadline=time.monotonic()+2
    while not t.U.GetAsyncKeyState(ord('D')) & 0x8000 and time.monotonic()<deadline: time.sleep(.01)
    check('guard_hold_started',bool(t.U.GetAsyncKeyState(ord('D')) & 0x8000))
    held.kill(); held.wait(timeout=2)
    after_kill_stop=call({'op':'stop'})
    deadline=time.monotonic()+2
    while t.U.GetAsyncKeyState(ord('D')) & 0x8000 and time.monotonic()<deadline: time.sleep(.01)
    check('owner_killed_guard_releases',after_kill_stop['status']=='success' and not t.U.GetAsyncKeyState(ord('D')) & 0x8000,stop=after_kill_stop)
    r=call({'op':'capture','binding':b,'timeout_ms':1})
    check('capture_deadline',r.get('error')=='timeout',result=r)
    cap_process=subprocess.Popen([sys.executable,str(ROOT/'debug_tool.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    cap_process.stdin.write(json.dumps(dict(op='capture',binding=b,timeout_ms=10000)));cap_process.stdin.close()
    mutex=t.K.CreateMutexW(None,False,t.NAMESPACE+'-operation');deadline=time.monotonic()+2
    while time.monotonic()<deadline:
        acquired=t.K.WaitForSingleObject(mutex,0)
        if acquired==258:break
        if acquired in (0,128):t.K.ReleaseMutex(mutex)
        time.sleep(.001)
    t.K.CloseHandle(mutex)
    stop=call({'op':'stop'});cap_process.wait(timeout=4);r=json.loads(cap_process.stdout.read())
    check('capture_cancelled',r.get('error')=='cancelled' and stop['status']=='success',result=r,stop=stop)
    fixture_call('color',value='#000000',markers=False)
    r=call({'op':'capture','binding':b,'timeout_ms':5000})
    check('black_frame_marked',r['status']=='black_frame' and rgb(r['path'],50,50)==[0,0,0],result=r)
    fixture_call('color',value='#f5f5f5',markers=False)
    r=call({'op':'capture','binding':b,'timeout_ms':5000})
    check('uniform_frame_marked',r['status']=='suspicious_frame' and rgb(r['path'],50,50)==[245,245,245],result=r)
    fixture_call('minimize')
    r=call({'op':'capture','binding':b})
    check('minimized_rejected',r.get('error')=='window_unavailable',result=r)
    fixture_call('restore');fixture_call('focus')
    path=t.binding_path(b); saved=json.loads(path.read_text()); altered=json.loads(path.read_text())
    altered['identity']['process_created_filetime']+=1; path.write_text(json.dumps(altered))
    r=call({'op':'inspect','binding':b});path.write_text(json.dumps(saved))
    check('process_generation_mismatch',r.get('error')=='identity_changed',result=r)
    # Window marker deletion stands in for exact same-handle reuse; real destroy follows.
    t.U.RemovePropW(int(identity['hwnd'],0),saved['property'])
    r=call({'op':'inspect','binding':b})
    check('same_handle_missing_generation_marker',r.get('error')=='window_recreated_or_binding_lost',result=r)
    t.U.SetPropW(int(identity['hwnd'],0),saved['property'],t.HANDLE(1))
    fixture_call('recreate')
    r=call({'op':'inspect','binding':b})
    check('window_recreation_rejected',r.get('error') in ('window_destroyed','window_recreated_or_binding_lost','identity_changed'),result=r)
    fixture.terminate();fixture.wait(timeout=3)
    fixture=subprocess.Popen([sys.executable,'-X','utf8',str(ROOT/'fixture.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    assert json.loads(fixture.stdout.readline())['ready']
    new=call({'op':'bind','pid':fixture.pid})
    old=call({'op':'inspect','binding':b})
    check('same_executable_new_process',new['status']=='success' and new['identity']['pid']!=identity['pid']
          and new['identity']['process_created_filetime']!=identity['process_created_filetime'] and old['status']=='error',new=new,old=old)

if __name__=='__main__':
    completed=False
    error=None
    try:
        main();completed=True
    except BaseException as exc:
        error=repr(exc);raise
    finally:
        if fixture and fixture.poll() is None:
            fixture.terminate();fixture.wait(timeout=3)
        (ROOT/'SELFTEST.json').write_text(json.dumps(dict(time_utc=t.utc(),tests=evidence,completed=completed,error=error,passed=completed and len(evidence)>=20 and all(x['passed'] for x in evidence)),ensure_ascii=False,indent=2),encoding='utf-8')
