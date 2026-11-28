"""Owned native Win32 window; no third-party GUI runtime. JSON stdin/stdout."""
import debug_tool as t
import ctypes as C
from ctypes import wintypes as W
import json
import queue
import re
import sys
import threading
import time
from pathlib import Path

U, K = t.U, t.K
G = C.WinDLL('gdi32')
LRESULT=C.c_ssize_t
Proc=C.WINFUNCTYPE(LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
class WC(C.Structure):
    _fields_=[('style',W.UINT),('lpfnWndProc',Proc),('cbClsExtra',C.c_int),('cbWndExtra',C.c_int),
              ('hInstance',W.HINSTANCE),('hIcon',W.HICON),('hCursor',W.HANDLE),('hbrBackground',W.HBRUSH),
              ('lpszMenuName',W.LPCWSTR),('lpszClassName',W.LPCWSTR)]
class PAINT(C.Structure):
    _fields_=[('hdc',W.HDC),('fErase',W.BOOL),('rcPaint',W.RECT),('fRestore',W.BOOL),('fIncUpdate',W.BOOL),('reserved',C.c_byte*32)]
t.api(U,'DefWindowProcW',LRESULT,W.HWND,W.UINT,W.WPARAM,W.LPARAM)
t.api(U,'RegisterClassW',W.WORD,C.POINTER(WC))
t.api(K,'GetModuleHandleW',W.HINSTANCE,W.LPCWSTR)
t.api(U,'CreateWindowExW',W.HWND,W.DWORD,W.LPCWSTR,W.LPCWSTR,W.DWORD,C.c_int,C.c_int,C.c_int,C.c_int,W.HWND,W.HMENU,W.HINSTANCE,C.c_void_p)
t.api(U,'GetWindowRect',W.BOOL,W.HWND,C.POINTER(W.RECT))
t.api(U,'MoveWindow',W.BOOL,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.BOOL)
t.api(U,'DestroyWindow',W.BOOL,W.HWND)
t.api(U,'ShowWindow',W.BOOL,W.HWND,C.c_int)
t.api(U,'SetFocus',W.HWND,W.HWND)
t.api(U,'SetTimer',C.c_size_t,W.HWND,C.c_size_t,W.UINT,C.c_void_p)
t.api(U,'GetMessageW',W.BOOL,C.POINTER(W.MSG),W.HWND,W.UINT,W.UINT)
t.api(U,'TranslateMessage',W.BOOL,C.POINTER(W.MSG))
t.api(U,'DispatchMessageW',LRESULT,C.POINTER(W.MSG))
t.api(U,'InvalidateRect',W.BOOL,W.HWND,C.c_void_p,W.BOOL)
t.api(U,'UpdateWindow',W.BOOL,W.HWND)
t.api(U,'BeginPaint',W.HDC,W.HWND,C.POINTER(PAINT))
t.api(U,'EndPaint',W.BOOL,W.HWND,C.POINTER(PAINT))
t.api(U,'FillRect',C.c_int,W.HDC,C.POINTER(W.RECT),W.HBRUSH)
t.api(G,'CreateSolidBrush',W.HBRUSH,W.DWORD)
t.api(G,'DeleteObject',W.BOOL,W.HANDLE)
t.api(U,'LoadImageW',W.HANDLE,W.HINSTANCE,W.LPCWSTR,W.UINT,C.c_int,C.c_int,W.UINT)
t.api(G,'CreateCompatibleDC',W.HDC,W.HDC)
t.api(G,'DeleteDC',W.BOOL,W.HDC)
t.api(G,'SelectObject',W.HANDLE,W.HDC,W.HANDLE)
t.api(G,'BitBlt',W.BOOL,W.HDC,C.c_int,C.c_int,C.c_int,C.c_int,W.HDC,C.c_int,C.c_int,W.DWORD)
t.api(U,'SetWindowPos',W.BOOL,W.HWND,W.HWND,C.c_int,C.c_int,C.c_int,C.c_int,W.UINT)
commands=queue.Queue();events=[];color='#1d4ed8';markers=True;other=None;hwnd=None
dialogue_mode=len(sys.argv)>1 and sys.argv[1]=='--dialogue'
scenario=sys.argv[2] if len(sys.argv)>2 else 'normal'
stage={'initial_world':'world','unknown':'unknown','speaker':'speaker_bad','occluded':'choices'}.get(scenario,'talk')
transition_at=None
def change_scene(value):
    global stage,transition_at
    stage=value;transition_at=time.monotonic() if value=='blank' else None
    U.InvalidateRect(hwnd,None,True);U.UpdateWindow(hwnd)
instance=K.GetModuleHandleW(None)
def emit(value): print(json.dumps(value),flush=True)
def fill(dc,rect,value):
    n=int(value[1:],16); bgr=((n>>16)&255)|(n&0xff00)|((n&255)<<16)
    brush=G.CreateSolidBrush(bgr);U.FillRect(dc,C.byref(rect),brush);G.DeleteObject(brush)
def new_window(title,x=180,y=160):
    h=U.CreateWindowExW(0,'BGIDebugOwnedFixture',title,0x00cf0000,x,y,600,400,None,None,instance,None)
    assert h
    cr,wr=W.RECT(),W.RECT();U.GetClientRect(h,C.byref(cr));U.GetWindowRect(h,C.byref(wr))
    U.MoveWindow(h,x,y,(1920 if dialogue_mode else 520)+(wr.right-wr.left-cr.right),(1080 if dialogue_mode else 340)+(wr.bottom-wr.top-cr.bottom),True)
    U.ShowWindow(h,5);U.UpdateWindow(h);return h
def poll():
    global color,markers,other,hwnd
    if dialogue_mode and transition_at and time.monotonic()-transition_at>.7 and scenario!='timeout':
        change_scene('modal' if scenario=='modal_after' else 'world')
    while not commands.empty():
        req=commands.get();op=req['op']
        if op=='color':color=req['value'];markers=req.get('markers',True);U.InvalidateRect(hwnd,None,True);U.UpdateWindow(hwnd)
        elif op=='move':
            _,_,x,y=[int(v) for v in re.findall(r'\d+',req['geometry'])]
            wr=W.RECT();U.GetWindowRect(hwnd,C.byref(wr));U.MoveWindow(hwnd,x,y,wr.right-wr.left,wr.bottom-wr.top,True)
        elif op=='focus':U.SetForegroundWindow(hwnd);U.SetFocus(hwnd)
        elif op=='other':other=new_window('BGI Debug Owned Other',1000,200);U.SetForegroundWindow(other);U.SetFocus(other)
        elif op=='close_other':
            if other:U.DestroyWindow(other);other=None
        elif op=='minimize':U.ShowWindow(hwnd,6)
        elif op=='restore':U.ShowWindow(hwnd,9)
        elif op=='recreate':
            old=hwnd;hwnd=new_window('BGI Debug Recreated Fixture',400,300);U.SetTimer(hwnd,1,10,None);U.DestroyWindow(old)
            emit({'recreated':True,'hwnd':hex(hwnd)});continue
        elif op=='close':emit({'closed':True});U.DestroyWindow(hwnd);U.PostQuitMessage(0);return
        emit({'ok':True,'events':list(events)})
@Proc
def wnd(h,msg,wp,lp):
    if msg==0x000f:
        paint=PAINT();dc=U.BeginPaint(h,C.byref(paint));rect=W.RECT();U.GetClientRect(h,C.byref(rect));fill(dc,rect,color)
        if dialogue_mode:
            path=str(Path(__file__).resolve().parent/'test-scenes'/(stage+'.bmp'))
            bitmap=U.LoadImageW(None,path,0,0,0,0x10|0x2000);memory=G.CreateCompatibleDC(dc);old=G.SelectObject(memory,bitmap)
            G.BitBlt(dc,0,0,1920,1080,memory,0,0,0x00cc0020);G.SelectObject(memory,old);G.DeleteObject(bitmap);G.DeleteDC(memory)
        elif markers:
            fill(dc,W.RECT(0,0,24,24),'#ff0000');fill(dc,W.RECT(496,316,520,340),'#00ff00')
        U.EndPaint(h,C.byref(paint));return 0
    if msg==0x0113:poll();return 0
    kinds={0x201:'click',0x202:'up',0x204:'click',0x205:'up',0x207:'click',0x208:'up',0x100:'key_down',0x101:'key_up',0x200:'move',0x20a:'wheel'}
    if msg in kinds:
        key=chr(wp).lower() if msg in (0x100,0x101) and 32<=wp<127 else str(wp)
        x=C.c_short(lp&65535).value;y=C.c_short((lp>>16)&65535).value
        events.append(dict(kind=kinds[msg],x=x,y=y,key=key,vk=int(wp),scan=(lp>>16)&255,delta=C.c_short((wp>>16)&65535).value if msg==0x20a else 0))
        if dialogue_mode and h==hwnd:
            if msg==0x101 and wp==32:
                if scenario=='lostfocus':
                    new=new_window('Owned Focus Loss',2200,200);U.SetForegroundWindow(new);U.SetFocus(new)
                elif scenario=='timeout':change_scene('blank')
                elif scenario!='stuck':change_scene('choices' if stage=='talk' else 'blank' if stage=='goodbye' else stage)
            elif msg==0x202 and stage=='choices' and 1310<=x<=1470 and 780<=y<=840:change_scene('goodbye')
    return U.DefWindowProcW(h,msg,wp,lp)
wc=WC(0,wnd,0,0,instance,None,None,None,None,'BGIDebugOwnedFixture')
assert U.RegisterClassW(C.byref(wc))
hwnd=new_window('BGI Debug Tool Owned Fixture')
if dialogue_mode and scenario=='occluded':
    origin=W.POINT();U.ClientToScreen(hwnd,C.byref(origin))
    cover=U.CreateWindowExW(0x08000000,'BGIDebugOwnedFixture','Owned Occluder',0x80000000,origin.x+1300,origin.y+760,250,130,None,None,instance,None)
    U.SetWindowPos(cover,W.HWND(-1),origin.x+1300,origin.y+760,250,130,0x10|0x40)
U.SetTimer(hwnd,1,10,None)
def read():
    for line in sys.stdin:commands.put(json.loads(line))
threading.Thread(target=read,daemon=True).start();emit({'ready':True,'hwnd':hex(hwnd)})
message=W.MSG()
while U.GetMessageW(C.byref(message),None,0,0)>0:U.TranslateMessage(C.byref(message));U.DispatchMessageW(C.byref(message))
