"""Small stdlib PNG/BMP test data generator. Never reads a live window."""
from pathlib import Path
import struct
import zlib

ROOT=Path(__file__).resolve().parent
def read_png(path):
    data=Path(path).read_bytes();pos=8;compressed=b''
    while pos<len(data):
        n=struct.unpack('>I',data[pos:pos+4])[0];kind=data[pos+4:pos+8];part=data[pos+8:pos+8+n];pos+=n+12
        if kind==b'IHDR':w,h,depth,color,_,_,interlace=struct.unpack('>IIBBBBB',part)
        if kind==b'IDAT':compressed+=part
    assert depth==8 and color in (0,2,6) and interlace==0
    bpp={0:1,2:3,6:4}[color];stride=w*bpp;raw=zlib.decompress(compressed);prev=bytearray(stride);rgb=bytearray()
    for y in range(h):
        f=raw[y*(stride+1)];cur=bytearray(raw[y*(stride+1)+1:(y+1)*(stride+1)])
        for i in range(stride):
            a=cur[i-bpp] if i>=bpp else 0;b=prev[i];c=prev[i-bpp] if i>=bpp else 0
            p=a+b-c;pa,pb,pc=abs(p-a),abs(p-b),abs(p-c)
            pred=(0,a,b,(a+b)//2,a if pa<=pb and pa<=pc else b if pb<=pc else c)[f];cur[i]=(cur[i]+pred)&255
        for i in range(w):rgb.extend(cur[i*bpp:i*bpp+3] if bpp>1 else bytes([cur[i]])*3)
        prev=cur
    return w,h,rgb
def write_png(path,w,h,pixels):
    def chunk(kind,data):return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
    raw=b''.join(b'\0'+pixels[y*w*3:(y+1)*w*3] for y in range(h))
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',w,h,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b''))
def write_bmp(path,w,h,pixels):
    stride=(w*3+3)&~3;body=bytearray()
    for y in reversed(range(h)):
        line=bytearray(pixels[y*w*3:(y+1)*w*3]);line[0::3],line[2::3]=line[2::3],line[0::3];body.extend(line);body.extend(b'\0'*(stride-w*3))
    Path(path).write_bytes(b'BM'+struct.pack('<IHHI',54+len(body),0,0,54)+struct.pack('<IiiHHIIiiII',40,w,h,1,24,0,len(body),0,0,0,0)+body)
def scene(name,shift=0):
    w,h=1920,1080;out=bytearray(b'\x23\x39\x4b')*(w*h)
    def paste(asset,x,y):
        folder='test-assets' if asset=='donna_name_rgb.png' else 'assets'
        aw,ah,p=read_png(ROOT/folder/asset)
        for j in range(ah):out[((y+j)*w+x)*3:((y+j)*w+x+aw)*3]=p[j*aw*3:(j+1)*aw*3]
    if name not in ('world','modal','revive','blank'):
        paste('disabled_ui.png',266,38)
        if name!='speaker_bad':paste('donna_name_rgb.png',929,852)
    if name in ('choices','unknown','risk','choices_shift'):
        paste('icon_option.png',1285+shift,724);paste('icon_option.png',1285+shift,798)
        if name!='unknown':paste('donna_farewell.png',1325+shift,792)
        if name=='risk':paste('icon_exclamation.png',1500,650)
    if name in ('world','modal','revive'):paste('paimon_menu.png',40,35)
    if name=='modal':paste('btn_white_confirm.png',1100,750)
    if name=='revive':paste('revive_confirm.png',1100,750)
    return w,h,out
if __name__=='__main__':
    folder=ROOT/'test-scenes';folder.mkdir(exist_ok=True)
    for name in ['talk','goodbye','choices','unknown','risk','world','modal','revive','blank','speaker_bad','choices_shift']:
        w,h,p=scene(name,30 if name=='choices_shift' else 0);write_png(folder/(name+'.png'),w,h,p);write_bmp(folder/(name+'.bmp'),w,h,p)
    print('Created 11 synthetic scenes, original templates preserved.')
