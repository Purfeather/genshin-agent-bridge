"""Test the fixed bridge on our own window only, WITHOUT elevation/UAC."""
import debug_tool as t
import http.client
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
records=[];fixture=None;server=None;completed=False;error=None
def check(name,condition,**details):
    records.append(dict(test=name,passed=bool(condition),**details));print(name,'PASS' if condition else 'FAIL',flush=True)
    assert condition,(name,details)
def start(allow=False,ttl=20,idle=10):
    global server
    code='import debug_tool as t;t.bridge_server(allow_input='+str(allow)+',ttl='+str(ttl)+',idle='+str(idle)+',fixture_pid='+str(fixture.pid)+')'
    server=subprocess.Popen([sys.executable,'-c',code],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    deadline=time.monotonic()+3
    while not (t.BRIDGE_STATE/'bridge.json').exists():
        assert server.poll() is None and time.monotonic()<deadline, server.stderr.read().decode() if server.poll() is not None else 'startup timeout'
        time.sleep(.01)
def request(obj):return t.via_bridge(obj)
try:
    fixture=subprocess.Popen([sys.executable,str(ROOT/'fixture.py')],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    assert json.loads(fixture.stdout.readline())['ready']
    start()
    r=request({'op':'ping'});check('bridge_default_readonly',r['status']=='success' and not r['input_enabled'],result=r)
    q=request({'op':'query','pid':fixture.pid});check('bridge_fixture_discovery',q['status']=='success' and len(q['candidates'])==1,result=q)
    b=request({'op':'bind','pid':fixture.pid})['binding']
    r=request({'op':'capture','binding':b,'timeout_ms':5000});check('bridge_window_capture',r['status']=='success',result=r)
    r=request({'op':'key','binding':b,'enable_input':True,'key':'F6'});check('bridge_session_input_disabled',r.get('error')=='input_disabled',result=r)
    r=request({'op':'capture','binding':b,'output':'C:\\arbitrary.png'});check('bridge_rejects_output_path',r.get('error')=='unknown_field',result=r)
    r=request({'op':'exec','command':'whoami'});check('bridge_rejects_commands',r.get('error')=='unknown_operation',result=r)
    # Even a valid arbitrary PID cannot bind outside the fixed game/fixture allowlist.
    r=request({'op':'bind','pid':int(t.os.getpid())});check('bridge_rejects_unapproved_target',r['status']=='error',result=r)
    config=json.loads((t.BRIDGE_STATE/'bridge.json').read_text())
    c=http.client.HTTPConnection('127.0.0.1',config['port'],timeout=2)
    c.request('POST','/v1',b'{"op":"ping"}',{'Authorization':'Bearer invalid'})
    response=c.getresponse();check('bridge_requires_secret',response.status==403);response.read();c.close()
    r=request({'op':'shutdown'});server.wait(timeout=4);check('bridge_shutdown',r['status']=='success' and not (t.BRIDGE_STATE/'bridge.json').exists(),result=r)
    start(True)
    b=request({'op':'bind','pid':fixture.pid})['binding']
    fixture.stdin.write('{"op":"focus"}\n');fixture.stdin.flush();json.loads(fixture.stdout.readline())
    r=request({'op':'key','binding':b,'key':'F6'});check('bridge_requires_per_request_enable',r.get('error')=='input_disabled',result=r)
    r=request({'op':'key','binding':b,'key':'F6','enable_input':True});check('bridge_explicit_input',r['status']=='success',result=r)
    request({'op':'shutdown'});server.wait(timeout=4)
    start(ttl=10,idle=2)
    server.wait(timeout=5);check('bridge_idle_expiration',not (t.BRIDGE_STATE/'bridge.json').exists())
    start(ttl=2,idle=10)
    deadline=time.monotonic()+4
    while server.poll() is None and time.monotonic()<deadline:
        try: request({'op':'ping'})
        except Exception: pass
        time.sleep(.15)
    check('bridge_absolute_expiration',server.poll() is not None and not (t.BRIDGE_STATE/'bridge.json').exists())
    completed=True
except BaseException as exc:
    error=repr(exc);raise
finally:
    if server and server.poll() is None:
        try:request({'op':'shutdown'});server.wait(timeout=4)
        except Exception:server.terminate();server.wait(timeout=3)
    if fixture and fixture.poll() is None:fixture.terminate();fixture.wait(timeout=3)
    (ROOT/'BRIDGE_SELFTEST.json').write_text(json.dumps(dict(time_utc=t.utc(),elevated_test=False,completed=completed,error=error,
        passed=completed and len(records)>=12 and all(r['passed'] for r in records),tests=records),ensure_ascii=False,indent=2),encoding='utf-8')
