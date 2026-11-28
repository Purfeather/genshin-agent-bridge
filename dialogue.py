"""Bounded, image-driven ordinary-NPC exit. No game input except through debug_tool."""
import ctypes as C
import json
import subprocess
import threading
import time
import debug_tool as t

RUNS=t.ROOT/'runs'
PROFILE='donna_zhCN'

def run_path(identifier):
    t.binding_path(identifier)  # same strict 32 lowercase hex validation; no arbitrary paths
    return RUNS/identifier

def write_json(path, value):
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
    temporary.replace(path)

def status(identifier):
    path=run_path(identifier)/'result.json'
    t.require(path.exists(),'round_not_found')
    data=json.loads(path.read_text(encoding='utf-8'))
    return {k:v for k,v in data.items() if k!='steps'}

def qpc100ns():
    a,b=C.c_longlong(),C.c_longlong()
    t.K.QueryPerformanceCounter(C.byref(a));t.K.QueryPerformanceFrequency(C.byref(b))
    return a.value*10000000//b.value

def recognize(path, event, deadline):
    child=subprocess.Popen([str(t.ROOT/'vision.exe'),str(path),str(t.ROOT/'assets')],
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        end=min(deadline,time.monotonic()+4)
        while child.poll() is None:
            t.cancelled(event);t.require(time.monotonic()<end,'recognition_timeout');time.sleep(.01)
        stdout,stderr=child.communicate();result=json.loads(stdout)
        t.require(result.get('status')=='success',result.get('error','recognition_failed'))
        return result
    finally:
        if child.poll() is None:child.kill()
        child.communicate()

# 保守分类：先排除风险界面，再核对唐娜与退出文字；不猜测未知选项。
def classify(vision):
    m=vision['matches'];hits=lambda k:m[k]['hits']
    talk,world=bool(hits('talk')),bool(hits('main'))
    modal=[k for k in ('modal_star','modal_white','modal_black','modal_recover','modal_revive') if hits(k)]
    if modal:return dict(state='modal_ui',markers=modal)
    if talk and world:return dict(state='conflicting_ui')
    # Risk templates are vetoes, never actionable targets. Unknown UIs are never advanced.
    risk=[k for k in ('quest','reward','expedition','submit') if hits(k)]
    if talk and risk:return dict(state='risky_ui',risk=risk)
    if world and not talk:return dict(state='world')
    if not talk:return dict(state='unknown')
    if len(hits('speaker'))!=1:return dict(state='speaker_mismatch')
    pairs=[];scale=vision['width']/1920
    for text in hits('exit_text'):
        if any(20*scale<text['x']-o['x']<300*scale and abs(text['y']-o['y'])<24*scale for o in hits('option')):
            pairs.append(text)
    if len(pairs)>1:return dict(state='ambiguous_exit')
    if pairs:return dict(state='exit_option',point=[pairs[0]['x'],pairs[0]['y']],score=pairs[0]['score'])
    if hits('option') or hits('exit'):return dict(state='unknown_options')
    return dict(state='talk_line')

def check_frame(frame, previous_stamp):
    t.require(frame.get('status')!='error',frame.get('error','capture_failed'))
    t.require(frame.get('status')=='success','unusable_frame',quality=frame.get('status'))
    stamp=frame.get('frame_qpc_100ns',0)
    t.require(stamp>=frame.get('session_start_qpc_100ns',1) and stamp>previous_stamp,'repeated_or_old_frame')
    age=(qpc100ns()-stamp)/10000
    t.require(0<=age<=1500,'stale_frame',age_ms=age)
    return stamp

def run_round(req,event,call):
    """call invokes the SAME guarded single-step dispatcher without clearing cancellation."""
    t.require(req.get('profile')==PROFILE,'unsupported_profile',supported=[PROFILE])
    t.require(type(req.get('activate_once',False)) is bool,'invalid_activate_once')
    max_ms=t.bounded(req.get('max_ms',45000),3000,90000,'max_ms')
    max_actions=t.bounded(req.get('max_actions',20),1,40,'max_actions')
    folder=run_path(req.get('round_id'));folder.parent.mkdir(exist_ok=True)
    t.require(not folder.exists(),'round_id_already_used')
    folder.mkdir()
    start=time.monotonic();deadline=start+max_ms/1000
    result=dict(protocol=1,operation='dialogue_round',round_id=req['round_id'],status='running',profile=PROFILE,
        started_utc=t.utc(),max_ms=max_ms,max_actions=max_actions,actions=0,observed_dialogue=False,
        world_confirmations=0,last_frame=None,result_path=str(folder/'result.json'),steps=[],released=True)
    write_json(folder/'result.json',result)
    timer=threading.Timer(max_ms/1000,t.request_cancel);timer.daemon=True;timer.start()
    last_stamp=0;last_hash=None;stagnant=0;pending_exit=None;exit_clicked=False;unknown_since=None
    pinned=None
    def guard():
        t.require(time.monotonic()<deadline,'round_timeout');t.cancelled(event)
        _,now=t.load_binding(req,foreground=True)
        if pinned:
            for field in ('client_width','client_height','client_origin_screen','dpi'):
                t.require(now[field]==pinned[field],'geometry_changed_during_round')
        return now
    def pause(seconds=.3):
        until=min(deadline,time.monotonic()+seconds)
        while time.monotonic()<until:guard();time.sleep(.02)
    def act(op,**kw):
        guard();t.require(result['actions']<max_actions,'action_limit')
        t.require((qpc100ns()-last_stamp)/10000<=3000,'stale_decision')
        response=call(dict(op=op,binding=req['binding'],enable_input=True,**kw),last_stamp)
        result['actions']+=1;result['steps'][-1]['action']=dict(op=op,**kw)
        result['steps'][-1]['action_result']=response
        t.require(response.get('status')=='success',response.get('error','input_failed'))
        t.require(response.get('released') is True,'release_unconfirmed')
    try:
        if req.get('activate_once'):
            response=call(dict(op='activate',binding=req['binding'],enable_input=True,timeout_ms=1000))
            t.require(response.get('status')=='success',response.get('error','activation_failed'))
            result['activation']=response
        pinned=guard();result['identity']=pinned
        while True:
            guard()
            frame=call(dict(op='capture',binding=req['binding'],timeout_ms=min(3000,max(1,int((deadline-time.monotonic())*1000)))))
            step=dict(index=len(result['steps'])+1,time_utc=t.utc(),frame=frame)
            result['steps'].append(step)
            if frame.get('path'):result['last_frame']=frame['path']
            last_stamp=check_frame(frame,last_stamp)
            step['vision']=recognize(frame['path'],event,deadline)
            decision=classify(step['vision']);step['decision']=decision;state=decision['state']
            result['current_state']=state
            guard()
            if state=='world':
                t.require(result['observed_dialogue'],'initial_not_dialogue')
                result['world_confirmations']+=1
                if result['world_confirmations']>=3:
                    result.update(status='success',reason='world_confirmed_after_dialogue');break
                pending_exit=None
            elif state in ('talk_line','exit_option'):
                result['observed_dialogue']=True;result['world_confirmations']=0;unknown_since=None
                if state=='exit_option':
                    point=decision['point']
                    if exit_clicked:raise t.Failure('exit_option_persisted')
                    if pending_exit and max(abs(point[i]-pending_exit[i]) for i in (0,1))<=6:
                        act('click',x=point[0],y=point[1],button='left',duration_ms=80)
                        exit_clicked=True;pending_exit=None
                    else:pending_exit=point
                else:
                    pending_exit=None
                    stagnant=stagnant+1 if frame['sha256']==last_hash else 0
                    t.require(stagnant<2,'no_visual_progress')
                    act('key',key='SPACE',duration_ms=80)
            elif state=='unknown' and result['observed_dialogue']:
                result['world_confirmations']=0;pending_exit=None
                if unknown_since is None:unknown_since=time.monotonic()
                t.require(time.monotonic()-unknown_since<6,'unknown_ui')
            else:
                raise t.Failure('initial_not_dialogue' if state in ('world','unknown') else state)
            last_hash=frame.get('sha256')
            write_json(folder/'result.json',result);pause()
    except BaseException as exc:
        reason=exc.code if isinstance(exc,t.Failure) else 'cancelled' if isinstance(exc,KeyboardInterrupt) else type(exc).__name__
        if time.monotonic()>=deadline:reason='round_timeout'
        result.update(status='error',reason=reason,error=reason)
        if isinstance(exc,t.Failure):result['details']=exc.details
        else:result['message']=str(exc)
    finally:
        timer.cancel()
        timer.join(timeout=1)
        if (t.STATE/'active-guard.json').exists():
            result.update(status='error',error='release_unconfirmed',reason='release_unconfirmed',released=False)
        result.update(completed_utc=t.utc(),elapsed_ms=round((time.monotonic()-start)*1000))
        write_json(folder/'result.json',result)
    return {k:v for k,v in result.items() if k!='steps'}
