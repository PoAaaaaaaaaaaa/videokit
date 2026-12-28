"""AI-authored layer compositor. Pillow only: same file runs as phone proof tool.

Space: 1600 × 900. Time: fraction of the final measured shot. All artwork is
rasterized once; FFmpeg receives only trusted expressions derived from numbers.
"""
from __future__ import annotations

from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
import sys
from PIL import Image, ImageDraw, ImageFont, ImageOps


@lru_cache(maxsize=96)
def font(size, face):
    family = 'Serif' if face.startswith('serif') else 'Sans'
    weight = 'Bold' if face.endswith('bold') else 'Regular'
    roots = ['/usr/share/fonts/noto', '/usr/share/fonts/opentype/noto', '/usr/share/fonts/truetype/noto',
             '/usr/share/fonts/noto-cjk', '/system/fonts', '/sdcard/OperitDev/fonts']
    for fam, wt in dict.fromkeys([(family, weight), ('Sans', weight), ('Sans', 'Regular')]):
        for root in roots:
            path = Path(root) / f'Noto{fam}CJK-{wt}.ttc'
            if path.is_file():
                try:
                    return ImageFont.truetype(str(path), size, index=2)
                except OSError:
                    return ImageFont.truetype(str(path), size)
    for path in os.environ.get('VIDEOKIT_FONTS', '').split(os.pathsep) + ['/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc']:
        if path and Path(path).is_file():
            return ImageFont.truetype(path, size)
    raise ValueError('需要 Noto Sans CJK 中文字体')


def number(v, lo=0, hi=1):
    return type(v) in (float, int) and lo <= v <= hi


def vector(v, n, lo=0, hi=1):
    return isinstance(v, list) and len(v) == n and all(number(x, lo, hi) for x in v)


def color(c):
    return isinstance(c, str) and re.fullmatch('#[0-9a-fA-F]{6}', c)


def validate(bg, layers, poster=None):
    if not (color(bg) or isinstance(bg, list) and len(bg) == 2 and all(map(color, bg))):
        raise ValueError('invalid bg')
    if poster is not None and not number(poster):
        raise ValueError('invalid poster')
    if not isinstance(layers, list) or not 1 <= len(layers) <= 24:
        raise ValueError('expected 1–24 layers')
    for i, layer in enumerate(layers, 1):
        def need(ok, key):
            if not ok:
                raise ValueError(f'layer {i}: invalid {key}')
        need(isinstance(layer, dict) and sum(k in layer for k in ('file','text','shape')) == 1, 'type')
        keys = {'box','time','move','opacity'}
        if 'file' in layer:
            keys.update(('file','fit','focus','credit','source','license','label','query','url'))
            f = layer['file']
            need(isinstance(f, str) and len(f) <= 200 and '..' not in f and
                 re.fullmatch(r'photo/[^/\\\s]+\.(?:jpe?g|png|webp)', f, re.I), 'file')
            need(layer.get('fit','cover') in ('cover','contain') and vector(layer.get('focus',[.5,.5]),2),'fit/focus')
            need(all(isinstance(layer.get(k,''),str) and len(layer.get(k,''))<=600 for k in ('credit','source','license','label','query','url')), 'metadata')
            need(not layer.get('url') or re.match(r'https?://',layer['url'],re.I), 'url')
            layer.setdefault('box',[0,0,1600,900])
        elif 'text' in layer:
            keys.update(('text','font','size','align','color'))
            t = layer['text']
            need(isinstance(t,str) and t.strip() and len(t)<=160 and t.count('\n')<6,'text')
            need(layer.get('font','bold') in ('bold','sans','serif','serif_bold') and number(layer.get('size',72),12,550),'font/size')
            need(layer.get('align','left') in ('left','center','right'),'align')
        else:
            keys.update(('shape','color','stroke','radius'))
            kind = layer['shape']
            need(kind in ('rect','line','ellipse','path','polygon'),'shape')
            need(number(layer.get('radius',0),0,450) and number(layer.get('stroke',0),0,120),'radius/stroke')
            if kind in ('polygon','path'):
                keys.add('points')
                pts=layer.get('points')
                need(isinstance(pts,list) and (2 if kind=='path' else 3)<=len(pts)<=64 and all(vector(p,2) for p in pts),'points')
        need(not set(layer)-keys, 'keys '+str(set(layer)-keys))
        need(color(layer.get('color','#ffffff')) and number(layer.get('opacity',1),.01,1),'color/opacity')
        need(vector(layer.get('box'),4,0,1600) and vector(layer.get('move',[0,0]),2,-1600,1600),'box/move')
        x,y,w,h=layer['box']
        dx,dy=layer.get('move',[0,0])
        need(w>0 and h>0 and 0<=min(x,x+dx) and max(x,x+dx)+w<=1600 and 0<=min(y,y+dy) and max(y,y+dy)+h<=900,'bounds')
        times=layer.get('time',[0,1])
        need(vector(times,2) and times[1]-times[0]>=.019999,'time')
    if sum('file' in l for l in layers)>4 or sum('time' in l or 'move' in l for l in layers)>10:
        raise ValueError('too many photo or timed layers')
    if poster is not None and not any(visible(l,poster) for l in layers):
        raise ValueError('poster has no visible layer')


def visible(layer,t):
    a,b=layer.get('time',[0,1])
    return a<=t and (t<b or b==1)


def position(layer,t,sx,sy):
    x,y=layer['box'][:2]
    dx,dy=layer.get('move',[0,0])
    a,b=layer.get('time',[0,1])
    u=min(1,max(0,(t-a)/(b-a)))
    return round((x+dx*u)*sx),round((y+dy*u)*sy)


def lettering(img,layer,scale):
    d=ImageDraw.Draw(img)
    text=layer['text']
    align=layer.get('align','left')
    size=max(1,round(layer.get('size',72)*scale))
    while True:
        face=font(size,layer.get('font','bold'))
        gap=round(size*.22)
        x,y,r,b=d.multiline_textbbox((0,0),text,font=face,spacing=gap,align=align)
        ratio=min(img.width/max(1,r-x),img.height/max(1,b-y))
        if ratio>=1:
            break
        if size<=1:
            raise ValueError('text does not fit box')
        size=max(1,min(size-1,int(size*ratio)))
    left=round((img.width-r+x)*{'left':0,'center':.5,'right':1}[align])-x
    d.multiline_text((left,(img.height-b+y)//2-y),text,font=face,fill=layer.get('color','#ffffff'),spacing=gap,align=align)
    return size/scale


def raster(layer,root,sx,sy):
    w,h=max(1,round(layer['box'][2]*sx)),max(1,round(layer['box'][3]*sy))
    img=Image.new('RGBA',(w,h))
    size=None
    if 'file' in layer:
        path=(Path(root)/layer['file']).resolve()
        if not path.is_relative_to(Path(root).resolve()):
            raise ValueError('photo outside job')
        with Image.open(path) as raw:
            if raw.width*raw.height>36_000_000:
                raise ValueError('photo exceeds 36 megapixels')
            raw.draft('RGB',(w,h))
            src=ImageOps.exif_transpose(raw).convert('RGBA')
        if layer.get('fit')=='contain':
            part=ImageOps.contain(src,(w,h),Image.Resampling.LANCZOS)
            img.paste(part,((w-part.width)//2,(h-part.height)//2))
        else:
            img=ImageOps.fit(src,(w,h),Image.Resampling.LANCZOS,centering=tuple(layer.get('focus',[.5,.5])))
    elif 'text' in layer:
        size=lettering(img,layer,sy)
    else:
        d=ImageDraw.Draw(img)
        c=layer.get('color','#ffffff'); kind=layer['shape']
        stroke=layer.get('stroke',0); width=max(1,round((stroke or 4)*sy))
        inks=dict(fill=None if stroke else c,outline=c if stroke else None,width=width)
        xy=(0,0,w-1,h-1)
        if kind=='rect':
            d.rounded_rectangle(xy,radius=round(layer.get('radius',0)*sy),**inks)
        elif kind=='ellipse':
            d.ellipse(xy,**inks)
        elif kind=='line':
            d.line(xy,fill=c,width=width)
        else:
            points=[(round(a*(w-1)),round(b*(h-1))) for a,b in layer['points']]
            if kind=='path':
                d.line(points,fill=c,width=width,joint='curve')
            else:
                d.polygon(points,**inks)
    if layer.get('opacity',1)<1:
        img.putalpha(img.getchannel('A').point(lambda a: round(a*layer['opacity'])))
    return img,size


def background(bg,wh):
    if isinstance(bg,str):
        return Image.new('RGBA',wh,bg)
    return ImageOps.colorize(Image.linear_gradient('L').resize(wh),bg[0],bg[1]).convert('RGBA')


def pieces(bg,layers,root,wh,notes=None):
    """Flatten adjacent static runs; the fast encoder crops transparent pixels."""
    validate(bg,layers)
    sx,sy=wh[0]/1600,wh[1]/900
    base=background(bg,wh)
    static=None
    dynamic=False
    credits=[]
    for j,l in enumerate(layers):
        if 'file' in l:
            credit=l.get('credit') or l.get('source')
            if credit and credit not in credits:
                credits.append(credit)
        part,size=raster(l,root,sx,sy)
        if notes is not None and size is not None and size<23:
            notes.append(f'第 {j+1} 层实际字号约 {size:.0f}，请放大或换行')
        if 'time' in l or 'move' in l:
            if not dynamic:
                yield None,base
                dynamic=True
            if static is not None:
                yield {'box':[0,0,1600,900]},static
                static=None
            yield l,part
        else:
            if dynamic and static is None:
                static=Image.new('RGBA',wh)
            (static if dynamic else base).alpha_composite(part,position(l,0,sx,sy))
    if credits:
        if dynamic and static is None:
            static=Image.new('RGBA',wh)
        d=ImageDraw.Draw(static if dynamic else base)
        d.text((round(wh[0]*.98),round(wh[1]*.977)),' · '.join(credits)[:58],anchor='rs',font=font(max(8,round(18*sy)),'sans'),fill='white',stroke_width=max(1,round(sy)),stroke_fill='#111111')
    if not dynamic:
        yield None,base
    elif static is not None:
        yield {'box':[0,0,1600,900]},static


def frame(parts, t):
    seq=iter(parts)
    _,img=next(seq)
    out=img.copy()
    for layer,bitmap in seq:
        if visible(layer,t):
            out.alpha_composite(bitmap,position(layer,t,out.width/1600,out.height/900))
    return out.convert('RGB')


def proof(data,root,target):
    shots=data['shots']; times=data['times']
    if not 1<=len(shots)<=24 or not 1<=len(times)<=4 or len(times)*len(shots)>24 or not all(number(t) for t in times):
        raise ValueError('preview limit: 24 frames')
    n=len(shots)*len(times); cols=min(n,2 if n<9 else 3)
    w=960 if n==1 else 640; h=w*9//16
    sheet=Image.new('RGB',(w*cols,(h+30)*math.ceil(n/cols)),'#191c21')
    d=ImageDraw.Draw(sheet); warnings=[]; k=0
    for s in shots:
        notes=[]
        try:
            parts=list(pieces(s['bg'],s['layers'],root,(w,h),notes))
        except Exception as exc:
            raise ValueError(f"第 {s['number']} 幕：{exc}") from exc
        warnings.extend(f"第 {s['number']} 幕{note}" for note in notes)
        for t in times:
            x,y=(k%cols)*w,(k//cols)*(h+30)
            img=frame(parts,t)
            if data.get('captions') and s.get('voiceover'):
                text=s['voiceover']; m=max(1,math.ceil(len(text)/18))
                a=min(m-1,int(t*m)); cap=text[round(a*len(text)/m):round((a+1)*len(text)/m)]
                ImageDraw.Draw(img).text((w//2,round(h*.895)),cap,font=font(round(h*.048),'bold'),anchor='mm',fill='white',stroke_width=2,stroke_fill='#161616')
            sheet.paste(img,(x,y)); k+=1
            d.text((x+10,y+h+4),f"{s['number']:02}   /   {t:.0%}",font=font(15,'sans'),fill='#ccdae4')
    sheet.save(target,quality=91,subsampling=0)
    return {'ok':True,'frames':n,'warnings':warnings}


if __name__=='__main__':
    try:
        src=Path(sys.argv[1]); target=Path(sys.argv[3])
        if src.stat().st_size>1_500_000:
            raise ValueError('preview input too large')
        result=proof(json.loads(src.read_text(encoding='utf-8')),Path(sys.argv[2]),target)
    except Exception as exc:
        result={'ok':False,'error':str(exc)}
    print(json.dumps(result,ensure_ascii=False))
