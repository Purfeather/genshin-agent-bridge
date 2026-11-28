"""Real WGC + guarded bridge against ONLY our owned native fixture."""
import debug_tool as t
import dialogue as d
import http.client
import json
from pathlib import Path
import subprocess
import sys
import threading
import time

ROOT=Path(__file__).resolve().parent
# Create only the deterministic owned-window artwork; no game screenshots.
subprocess.run([sys.executable,'-X','utf8','-B',str(ROOT/'make_fixtures.py')],check=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
tests=[];fixture=None;server=None;completed=False;error=None
def check(name,passed,**details):
    tests.append(dict(test=name,passed=bool(passed),**details));print(name,'PASS' if passed else 'FAIL',flush=True);assert passed,(name,details)
def setup(scenario):
    global fixture,server
    fixture=subprocess.Popen([sys.executable,'-X','utf8',str(ROOT/'fixture.py'),'--dialogue',scenario],
        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    ready=json.loads(fixture.stdout.readline());assert ready['ready']
    code='import debug_tool as t;t.bridge_server(True,120,120,fixture_pid='+str(fixture.pid)+')'
    server=subprocess.Popen([sys.executable,'-c',code],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    deadline=time.monotonic()+3
    while not (t.BRIDGE_STATE/'bridge.json').exists():
        assert server.poll() is None and time.monotonic()<deadline
        time.sleep(.01)
    bound=t.via_bridge(dict(op='bind',pid=fixture.pid,hwnd=ready['hwnd']));assert bound['status']=='success',bound
    return bound['binding']
def teardown():
    global fixture,server
    if server and server.poll() is None:
        t.via_bridge({'op':'shutdown'});server.wait(timeout=8)
    if fixture and fixture.poll() is None:fixture.terminate();fixture.wait(timeout=3)
    fixture=server=None
def request(b,max_ms=20000):
    return dict(op='dialogue_round',round_id=t.uuid.uuid4().hex,binding=b,enable_input=True,profile='donna_zhCN',max_ms=max_ms,max_actions=12)
def events():
    fixture.stdin.write('{"op":"events"}\n');fixture.stdin.flush();return json.loads(fixture.stdout.readline())['events']
try:
    for scenario,reason in [('normal',None),('initial_world','initial_not_dialogue'),('unknown','unknown_options'),
                            ('speaker','speaker_mismatch'),('modal_after','modal_ui'),('stuck','no_visual_progress'),
                            ('lostfocus','focus_mismatch'),('occluded','point_occluded'),('timeout','round_timeout'),('action_cap','action_limit')]:
        b=setup(scenario);req=request(b,3500 if scenario=='timeout' else 20000)
        if scenario=='action_cap':req['max_actions']=1
        r=t.via_bridge(req)
        check(scenario, r['status']=='success' if reason is None else r.get('reason')==reason,result=r)
        receipt=json.loads(Path(r['result_path']).read_text(encoding='utf-8'))
        check(scenario+'_release_and_last_frame',r['released'] and r['last_frame'] and Path(r['last_frame']).exists()
              and not (t.STATE/'active-guard.json').exists(),result_path=r['result_path'])
        if scenario=='normal':
            check('one_request_full_round',r['observed_dialogue'] and r['world_confirmations']==3 and r['actions']==3,
                  steps=[(s['decision']['state'],s.get('action')) for s in receipt['steps']])
        if scenario in ('unknown','initial_world','speaker','occluded'):
            check(scenario+'_no_unsafe_down',not any(e['kind'] in ('click','key_down') for e in events()))
        teardown()
    b=setup('stuck');req=request(b);answer={}
    worker=threading.Thread(target=lambda:answer.update(t.via_bridge(req)));worker.start()
    deadline=time.monotonic()+3
    while not (d.run_path(req['round_id'])/'result.json').exists() and time.monotonic()<deadline:time.sleep(.01)
    observed=t.via_bridge(dict(op='dialogue_status',round_id=req['round_id']))
    check('status_while_running',observed['status']=='running')
    stop=t.via_bridge({'op':'stop'});worker.join(timeout=5)
    check('external_cancel',not worker.is_alive() and answer.get('reason')=='cancelled' and stop.get('released'),result=answer,stop=stop)
    teardown()
    b=setup('stuck');req=request(b);config=json.loads((t.BRIDGE_STATE/'bridge.json').read_text())
    c=http.client.HTTPConnection('127.0.0.1',config['port'],timeout=3)
    c.request('POST','/v1',json.dumps(req),{'Authorization':'Bearer '+config['secret'],'Content-Type':'application/json'})
    deadline=time.monotonic()+3
    while not (d.run_path(req['round_id'])/'result.json').exists() and time.monotonic()<deadline:time.sleep(.01)
    c.close()  # model killed caller / timed-out wrapper; no final response consumed
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        r=t.via_bridge(dict(op='dialogue_status',round_id=req['round_id']))
        if r['status']!='running':break
        time.sleep(.05)
    check('caller_disconnect_cancels',r.get('reason')=='cancelled' and r['released'],result=r)
    count=len([e for e in events() if e['kind']=='key_down']);time.sleep(.4)
    check('no_inputs_after_disconnected_completion',count==len([e for e in events() if e['kind']=='key_down']))
    teardown()
    # Inject bad capture metadata around real captures of our OWN fixture; no live game.
    for mode in ('stale','duplicate'):
        b=setup('normal');req=request(b);req['activate_once']=True
        event=t.K.CreateEventW(None,True,False,t.EVENT_NAME);t.K.ResetEvent(event);stamp=[None]
        def call(q,decision_stamp=None):
            r=t.safe_dispatch(q,_nested=True,_decision_stamp=decision_stamp)
            if q['op']=='capture' and r['status']=='success':
                if mode=='stale':r['frame_qpc_100ns']=d.qpc100ns()-50000000;r['session_start_qpc_100ns']=r['frame_qpc_100ns']-1
                elif stamp[0] is None:stamp[0]=r['frame_qpc_100ns']
                else:r['frame_qpc_100ns']=stamp[0];r['session_start_qpc_100ns']=stamp[0]-1
            return r
        r=d.run_round(req,event,call);t.K.CloseHandle(event)
        check(mode+'_frame_rejected',r.get('reason')==('stale_frame' if mode=='stale' else 'repeated_or_old_frame'),result=r)
        teardown()
    b=setup('normal');real_popen=t.subprocess.Popen
    def delayed_guard(*args,**kwargs):
        p=real_popen(*args,**kwargs);time.sleep(.4);return p
    t.subprocess.Popen=delayed_guard
    try:r=t.safe_dispatch(dict(op='key',binding=b,enable_input=True,key='F6'),_decision_stamp=d.qpc100ns()-28000000)
    finally:t.subprocess.Popen=real_popen
    check('decision_expires_while_guard_starts',r.get('error')=='stale_decision',result=r)
    check('no_down_after_decision_expiry',not any(e['kind']=='key_down' for e in events()))
    teardown()
    b=setup('normal');req=request(b)
    p=subprocess.run([sys.executable,str(ROOT/'debug_tool.py')],input=json.dumps(req),text=True,capture_output=True,timeout=30)
    r=json.loads(p.stdout);check('direct_cli_single_round',r.get('status')=='success' and r.get('world_confirmations')==3,result=r)
    req=request(b);req['profile']='unsupported'
    p=subprocess.run([sys.executable,str(ROOT/'debug_tool.py')],input=json.dumps(req),text=True,capture_output=True,timeout=5)
    r=json.loads(p.stdout);check('direct_cli_profile_rejection',r.get('error')=='unsupported_profile',result=r)
    for label,changes,expected in [('round_input_default_off',{'enable_input':False},'input_disabled'),
                                  ('round_invalid_budget',{'max_ms':2999},'invalid_argument'),
                                  ('round_invalid_action_limit',{'max_actions':0},'invalid_argument')]:
        req=request(b);req.update(changes);r=t.via_bridge(req);check(label,r.get('error')==expected,result=r)
    teardown()
    completed=True
except BaseException as exc:error=repr(exc);raise
finally:
    teardown()
    (ROOT/'DIALOGUE_SELFTEST.json').write_text(json.dumps(dict(time_utc=t.utc(),completed=completed,error=error,
        passed=completed and len(tests)==38 and all(x['passed'] for x in tests),tests=tests),ensure_ascii=False,indent=2),encoding='utf-8')
