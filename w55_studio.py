#!/usr/bin/env python3
# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""W55 Studio 1.1 — scene-adaptive, non-generative photographic emulation."""
import argparse, json, os, sys, threading, queue, warnings, io, tempfile, math
from pathlib import Path
from functools import lru_cache
import numpy as np
import cv2
from PIL import Image, ImageTk, JpegImagePlugin
from w55_core import load_rgb, SRGB, ISO_VALUES, PHOTO_EXTENSIONS
from w55_precision import FLOAT_KEY, encoded_rgb

ROOT=Path(__file__).resolve().parent
VERSION='1.1'
APP_NAME=f'W55 Studio {VERSION}'
OUTPUT_SUFFIX=f'_W55 Studio {VERSION}'
DEFAULT_CONTRAST=0.
BASE_CONTRAST=-.5

# Cooperative cancellation: never interrupt native NumPy/OpenCV/Torch calls
# or share mutable render caches between two imports.
_cancel_context=threading.local()
class ImportCancelled(BaseException):
    pass

def check_cancelled():
    event=getattr(_cancel_context,'event',None)
    if event is not None and event.is_set(): raise ImportCancelled()
# Measured medians from a 2048x1536 W55 still-life WebP reference.
MEASURED=np.array([[121,75,53],[209,158,141],[104,132,180],[93,104,47],[148,144,197],[121,195,196],
[222,134,4],[77,107,201],[206,88,94],[92,60,118],[165,188,46],[222,171,1],
[35,70,177],[73,147,70],[190,47,43],[229,204,3],[197,98,169],[47,142,198],
[239,236,236],[207,204,205],[167,166,169],[125,123,123],[75,74,77],[34,32,35]],np.float32)
# Nominal sRGB approximations for a pre-2015 ColorChecker Classic; not measurements of the same physical chart.
NOMINAL=np.array([[115,82,68],[194,150,130],[98,122,157],[87,108,67],[133,128,177],[103,189,170],
[214,126,44],[80,91,166],[193,90,99],[94,60,108],[157,188,64],[224,163,46],
[56,61,150],[70,148,73],[175,54,60],[231,199,31],[187,86,149],[8,133,161],
[243,243,242],[200,200,200],[160,160,160],[122,122,121],[85,85,85],[52,52,52]],np.float32)
# Auto-ISO scene estimates; color is defined by the unified reference profile.
PROFILES={'Daylight':100, 'Overcast':100, 'Indoor daylight':200, 'Tungsten':400,
'Night':800, 'Flash-like':400, 'High Sensitivity':800}
SCENE_LABELS={'Daylight':'an outdoor photograph in direct sunlight during the day', 'Overcast':'an outdoor photograph in cloudy overcast daylight', 'Indoor daylight':'an indoor photograph lit by a window with natural daylight', 'Tungsten':'an indoor photograph under warm artificial electric lights', 'Night':'a dark nighttime photograph', 'Flash-like':'a nighttime indoor snapshot illuminated by direct on-camera flash'}

# Sony DSC-W55 still-photo modes, from the original camera handbook.
OUTPUT_MODES = {'7M': (3072, 2304), '3:2': (3072, 2048),
                '5M': (2592, 1944), '3M': (2048, 1536),
                '2M': (1632, 1224), 'VGA': (640, 480), '16:9': (1920, 1080)}
SIZE_CHOICES = ('native', 'original', *OUTPUT_MODES)  # legacy aliases are capped too
SIZE_LABELS = {k: f'{k} — {w}×{h}' for k, (w,h) in OUTPUT_MODES.items()}
SIZE_KEYS = {v:k for k,v in SIZE_LABELS.items()}


def output_geometry(dimensions, mode, wide_mode='crop', crop_position=.5):
    """Return output dimensions and source crop (before any resizing).
    Crop on whichever axis is necessary for the selected output aspect.
    All output modes support adjustable crop, stretch, and preserve aspect ratio.
    """
    mode = SIZE_KEYS.get(mode, mode)
    w,h = dimensions
    if w<1 or h<1: raise ValueError('Invalid input dimensions')
    if mode not in SIZE_CHOICES: raise ValueError('Unsupported output mode: '+str(mode))
    if wide_mode not in ('crop','stretch','preserve'): raise ValueError('Choose crop, stretch or preserve aspect ratio')
    if not 0<=crop_position<=1: raise ValueError('Crop position must be 0 to 1')
    box = (0.,0.,float(w),float(h))
    if mode == 'original': return (w,h),box
    if mode == 'native':
        return (w,h),box
    tw,th = OUTPUT_MODES[mode]
    if h>w: tw,th = th,tw
    if wide_mode=='preserve':
        # Use the selected camera mode's actual pixel budget, without upscaling.
        budget=tw*th
        if w*h<=budget: return (w,h),box
        scale=(budget/(w*h))**.5
        pw,ph=max(1,int(w*scale+1e-9)),max(1,int(h*scale+1e-9))
        # Extremely thin images can hit the one-pixel minimum.
        if pw*ph>budget:
            if pw>=ph: pw=budget//ph
            else: ph=budget//pw
        return (pw,ph),box
    if wide_mode=='stretch': return (tw,th),box
    pos=crop_position
    if w*th > h*tw:
        cw = h*tw/th; left = (w-cw)*pos
        box = (left,0.,left+cw,float(h))
    elif w*th < h*tw:
        ch = w*th/tw; top = (h-ch)*pos
        box = (0.,top,float(w),top+ch)
    return (tw,th),box


def input_crop_box(dimensions, mode, framing='crop', position=.5, crop_view=None):
    """Integer original-pixel crop, locked to the selected oriented aspect.

    crop_view is (normalized center x, center y, zoom relative to maximal crop).
    Keep the requested center independently of the clamped rectangle so changing
    aspect ratio is reversible. No previous crop is ever used as input.
    """
    w,h=dimensions; mode=SIZE_KEYS.get(mode,mode)
    if framing!='crop' or mode not in OUTPUT_MODES: return (0,0,w,h)
    tw,th=OUTPUT_MODES[mode]
    if h>w: tw,th=th,tw
    divisor=math.gcd(tw,th); a,b=tw//divisor,th//divisor
    if crop_view is None:
        _,box=output_geometry(dimensions,mode,'crop',position)
        cx=(box[0]+box[2])/(2*w); cy=(box[1]+box[3])/(2*h); zoom=1.
    else:
        cx,cy,zoom=map(float,crop_view)
        if not (math.isfinite(cx) and math.isfinite(cy) and math.isfinite(zoom) and 0<=cx<=1 and 0<=cy<=1 and 1<=zoom<=16):
            raise ValueError('Crop center must be in 0–1 and zoom in 1–16')
    units=min(w//a,h//b)
    if units:
        n=max(1,min(units,round(units/zoom))); cw,ch=n*a,n*b
    else: # Tiny inputs cannot represent every exact ratio in integer pixels.
        cw=max(1,min(w,round(min(w,h*a/b)/zoom)))
        ch=max(1,min(h,round(cw*b/a)))
    x=max(0,min(w-cw,round(cx*w-cw/2))); y=max(0,min(h-ch,round(cy*h-ch/2)))
    return (x,y,x+cw,y+ch)


def cropped_input(im, mode, framing='crop', position=.5, crop_view=None):
    full=im.info.get('w55_fullres_image',im)
    box=input_crop_box(full.size,mode,framing,position,crop_view)
    if box==(0,0,*full.size): return im,box
    cropped=full.crop(box)
    if FLOAT_KEY in full.info:
        l,t,r,b=box; cropped.info[FLOAT_KEY]=full.info[FLOAT_KEY][t:b,l:r]
    for key in ('w55_fullres_image','w55_source_analysis','w55_source_tone'):
        cropped.info.pop(key,None)
    cropped.info['w55_original_size']=cropped.size
    return cropped,box


def input_output_geometry(dimensions, mode, framing='crop', position=.5, allow_upscale=False, crop_view=None):
    mode=SIZE_KEYS.get(mode,mode)
    box=input_crop_box(dimensions,mode,framing,position,crop_view)
    cw,ch=box[2]-box[0],box[3]-box[1]
    sensor=sensor_dimensions((cw,ch))
    # Crop has already happened on original pixels. Never crop again on the grid.
    if framing=='crop' and mode in OUTPUT_MODES:
        target=OUTPUT_MODES[mode]
        if dimensions[1]>dimensions[0]: target=target[::-1]
        if not allow_upscale: target=cap_output_size(target,(cw,ch))
        return target,(0.,0.,float(sensor[0]),float(sensor[1])),box
    target,final_box=final_output_geometry(sensor,(cw,ch),mode,framing,position,allow_upscale)
    return target,final_box,box


def sensor_dimensions(dimensions, mode=None):
    """Full-frame, aspect-preserving grid with the W55 native pixel budget.
    Exactly 3072x2304 for 4:3; never crop or stretch on import.
    """
    w,h=dimensions
    if w<1 or h<1: raise ValueError('Invalid input dimensions')
    factor=(3072*2304/(w*h))**.5
    return max(1,round(w*factor)),max(1,round(h*factor))


def sensor_pixel_scale(shape):
    """Spatial effects use the same nominal pixel scale across aspect ratios."""
    h,w=shape[:2]
    return (h*w/(3072*2304))**.5


def _auto_soften_bias(amount):
    """Preserve zero; rise quickly on positive sharpening evidence."""
    return round(min(2.,amount+min(.4,3.*amount)),1)


def _supplemental_sharpening(y):
    """Detect missed strong halos and excess fine-scale acutance.

    Use a bounded set of native-pixel tiles, never a resized image. The
    frequency test is a conservative proxy for excessive crispness, not proof
    of prior sharpening. It rejects flat noise and weak/isolated evidence.
    """
    h,w=y.shape
    if min(h,w)<128: return 0.,0.
    # At most 25 tiles; large photos need not allocate additional full-size
    # float images. Keep the original spatial scale for the analysis.
    side=384
    yy=np.linspace(0,max(0,h-side),min(5,max(1,h//side)),dtype=int)
    xx=np.linspace(0,max(0,w-side),min(5,max(1,w//side)),dtype=int)
    fine=[]; mid=[]; coarse=[]; coherence=[]; halo=[[] for _ in range(3)]
    for top in yy:
        check_cancelled()
        for left in xx:
            check_cancelled()
            tile=np.ascontiguousarray(y[top:top+side,left:left+side])
            b1=cv2.GaussianBlur(tile,(0,0),.7)
            b2=cv2.GaussianBlur(tile,(0,0),1.6)
            b3=cv2.GaussianBlur(tile,(0,0),3.2)
            def pool(a):
                # Exclude tile boundaries and use disjoint 15-pixel patches.
                return cv2.boxFilter(a,-1,(15,15))[15:-14:15,15:-14:15].ravel()
            for arr,band in ((fine,tile-b1),(mid,b1-b2),(coarse,b2-b3)):
                arr.append(np.sqrt(np.maximum(pool(band*band),0)))
            dx=cv2.Sobel(b1,-1,1,0,ksize=3,scale=1/8)
            dy=cv2.Sobel(b1,-1,0,1,ksize=3,scale=1/8)
            gx=pool(dx*dx); gy=pool(dy*dy); gxy=pool(dx*dy)
            coherence.append(np.sqrt((gx-gy)**2+4*gxy**2)/(gx+gy+1e-8))
            for i,step in enumerate((1,2,3)):
                for a in (tile,tile.T):
                    if a.shape[1]<=18*step: continue
                    d=np.abs(a[:,step:]-a[:,:-step]); pad=8*step
                    core=d[:,pad:-pad]
                    rr,cc=np.nonzero((core>.075)&(core>=d[:,pad-1:-pad-1])&(core>=d[:,pad+1:-pad+1])); cc+=pad
                    if len(rr)>1000:
                        take=np.random.default_rng(55).choice(len(rr),1000,replace=False); rr=rr[take]; cc=cc[take]
                    if not len(rr): continue
                    p=a[rr[:,None],cc[:,None]+np.arange(-8,10)*step]
                    flip=p[:,:3].mean(1)>p[:,-3:].mean(1); p[flip]=p[flip,::-1]
                    low=p[:,:3].mean(1); high=p[:,-3:].mean(1); c=high-low
                    st=np.maximum(np.ptp(p[:,:3],axis=1),np.ptp(p[:,-3:],axis=1))
                    valid=(c>.12)&(st<.018+.10*c)&((p[:,9]-p[:,8])>.4*c)
                    u=(low-p[:,3:9].min(1))/np.maximum(c,.01)
                    o=(p[:,9:15].max(1)-high)/np.maximum(c,.01)
                    penalty=st/np.maximum(c,.01)*.5
                    # When one plateau is near the signal limit and its halo
                    # actually clips, accept strong evidence on the other side.
                    clow=(low<.055)&(p[:,3:9].min(1)<.008)&(high<.9)
                    chigh=(high>.945)&(p[:,9:15].max(1)>.992)&(low>.10)
                    paired=np.minimum(u,o)-penalty
                    score=np.where(clow,o,np.where(chigh,u,paired))-penalty
                    halo[i].append(score[valid])
    f,m,l,coh=map(np.concatenate,(fine,mid,coarse,coherence))
    texture_amount=0.
    if len(f)>=1000:
        flat=(m<.004)&(l<.005)
        noise=float(np.median(f[flat]) if flat.sum()>20 else np.quantile(f,.1))
        valid=(m>.009)&(m<.065)&(l>.008)&(coh>.40)&(f>2*noise)
        if valid.sum()>=max(80,.02*len(f)):
            ratio=np.sqrt(np.maximum(0,f[valid]**2-noise**2))/(m[valid]+1e-5)
            med,q75=np.quantile(ratio,[.5,.75])
            if med>1.15 and q75>1.35 and np.mean(ratio>1.1)>.55:
                texture_amount=round(float(np.clip(.6+1.6*(med-1.10),.6,1.5)),1)
    halo_amount=0.
    evidence=[]
    for scores in halo:
        if not scores: continue
        s=np.concatenate(scores); hits=s[s>.12]
        if len(s)<40 or len(hits)<12: continue
        fraction=len(hits)/len(s); med=float(np.median(hits))
        if fraction>=.25 and med>=.25:
            evidence.append((fraction,med))
    # A single scale needs especially strong evidence. Multiple scales may
    # corroborate less severe halos. Preserve the old result otherwise.
    if len(evidence)>=2 or any(f>=.32 and m>=.35 for f,m in evidence):
        halo_amount=round(float(np.clip(max(.6+2.6*(m-.20)+1.2*(f-.25) for f,m in evidence),.6,2.)),1)
    return halo_amount,texture_amount


def _oriented_halo_evidence(y):
    """Estimate paired edge ringing along the local gradient, with tangential
    averaging to suppress noise and sampling-phase artifacts. Bounded tiles.
    """
    h,w=y.shape; allp=[]; noise_bands=[]
    side=384
    for top in np.linspace(0,max(0,h-side),min(4,max(1,h//side)),dtype=int):
        check_cancelled()
        for left in np.linspace(0,max(0,w-side),min(4,max(1,w//side)),dtype=int):
            check_cancelled()
            t=np.ascontiguousarray(y[top:top+side,left:left+side])
            if min(t.shape)<32:continue
            b=cv2.GaussianBlur(t,(0,0),.7)
            b2=cv2.GaussianBlur(t,(0,0),1.6); b3=cv2.GaussianBlur(t,(0,0),3.2)
            def energy(a):
                return np.sqrt(np.maximum(cv2.boxFilter(a*a,-1,(15,15))[7:-7:15,7:-7:15].ravel(),0.))
            noise_bands.append(np.stack([energy(t-b),energy(b-b2),energy(b2-b3)],axis=1))
            gx=cv2.Sobel(b,-1,1,0,ksize=3,scale=1/8); gy=cv2.Sobel(b,-1,0,1,ksize=3,scale=1/8); mag=np.hypot(gx,gy)
            r,c=np.nonzero(mag[12:-12,12:-12]>.025); r+=12;c+=12
            if not len(r):continue
            if len(r)>6000:
                ix=np.random.default_rng(42).choice(len(r),6000,replace=False);r=r[ix];c=c[ix]
            nx=gx[r,c]/mag[r,c]; ny=gy[r,c]/mag[r,c]; c=c.astype('float32');r=r.astype('float32')
            def sample(img,d,tan=0):
                return cv2.remap(img,c[:,None]+nx[:,None]*d-ny[:,None]*tan,r[:,None]+ny[:,None]*d+nx[:,None]*tan,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT101)
            d=np.array([-1.,1.],np.float32); valid=(mag[r.astype(int),c.astype(int)]>=sample(mag,d).max(1)*.98)
            c,r,nx,ny=c[valid],r[valid],nx[valid],ny[valid]
            if not len(r):continue
            d=np.arange(-10,10.1,.5,dtype=np.float32)
            p=sum(sample(t,d,tan) for tan in (-1.5,0,1.5))/3
            low=p[:,:7].mean(1); high=p[:,-7:].mean(1); con=high-low
            st=np.maximum(p[:,:7].std(1),p[:,-7:].std(1))/np.maximum(con,.03)
            valid=(con>.10)&(st<.14)&((p[:,23]-p[:,17])>.55*con)
            u=(low-p[:,7:19].min(1))/np.maximum(con,.03); o=(p[:,22:34].max(1)-high)/np.maximum(con,.03)
            score=np.where((low<.055)&(p[:,7:19].min(1)<.01),o,np.where((high>.945)&(p[:,22:34].max(1)>.99),u,np.minimum(u,o))) - st*.8
            allp.extend(score[valid])
    a=np.asarray(allp,dtype=np.float32)
    if len(a)<24: return 0.,0.,0.,len(a),0.
    q75,q90=np.quantile(a,[.75,.9]); fraction=float(np.mean(a>.07))
    fine,mid,coarse=np.concatenate(noise_bands).T
    flat=(mid<.004)&(coarse<.005)
    noise=float(np.median(fine[flat]) if flat.sum()>10 else np.quantile(fine,.1))
    return float(q75),float(q90),fraction,len(a),noise


def _corroborate_sharpening(y, amount):
    """Rescue missed halos without replacing successful conservative estimates.
    A population of aligned edges must support the increase; isolated extremes
    or mere high-frequency energy alone do not trigger this correction.
    """
    q75,q90,fraction,n,noise=_oriented_halo_evidence(y)
    if n<24 or q90<.10 or fraction<.13:
        return amount
    # Noise alone can push a few profiles over threshold. Require stronger
    # evidence in that ambiguous band rather than boosting a noisy input.
    if q90<.15 and (noise>.012 or (fraction<.24 and q75<.025)):
        return amount
    evidence=5.5*(q90-.10)+2.*(fraction-.13)+max(0.,q75-.04)
    if n<80 and not (fraction>.25 and q90>.22): evidence*=n/80.
    estimate=round(min(2.,.4+evidence),1)
    return max(amount,estimate)


def source_luma(im):
    if FLOAT_KEY in im.info:
        return encoded_rgb(im) @ np.array([.299,.587,.114],np.float32)
    return np.asarray(im.convert('L'),dtype=np.float32)/255.


def analyze_sharpening(im):
    """Measure paired edge overshoot/undershoot on the original pixel grid."""
    y=source_luma(im)
    candidates=0; scores=[]
    for a in (y,y.T):
        check_cancelled()
        if a.shape[1]<18: continue
        d=np.abs(np.diff(a,axis=1)); core=d[:,8:-8]
        # Single dominant edge, not generic Laplacian energy or sharpness.
        rr,cc=np.nonzero((core>.075)&(core>=d[:,7:-9])&(core>=d[:,9:-7])); cc+=8
        if len(rr)>20000:
            take=np.random.default_rng(55).choice(len(rr),20000,replace=False); rr=rr[take]; cc=cc[take]
        p=a[rr[:,None],cc[:,None]+np.arange(-8,10)]
        if not len(p): continue
        flip=p[:,0:3].mean(1)>p[:,-3:].mean(1); p[flip]=p[flip,::-1]
        low=p[:,:3].mean(1); high=p[:,-3:].mean(1); contrast=high-low
        stable=np.maximum(np.ptp(p[:,:3],axis=1),np.ptp(p[:,-3:],axis=1))
        valid=(contrast>.10)&(low>.025)&(high<.975)&(stable<.012+.06*contrast)&((p[:,9]-p[:,8])>.35*contrast)
        candidates+=int(valid.sum())
        under=(low-p[:,3:9].min(1))/np.maximum(contrast,.01)
        over=(p[:,9:15].max(1)-high)/np.maximum(contrast,.01)
        # Both sides must ring above the plateau variation/noise floor.
        score=np.minimum(under,over)-stable/np.maximum(contrast,.01)*.5
        scores.extend(score[valid].tolist())
    s=np.asarray(scores)
    hits=s[s>.035]; fraction=len(hits)/max(candidates,1)
    ratio=float(np.median(hits)) if len(hits) else 0.
    # Conservative estimate: require repeated evidence across the photo.
    # Six native W55 JPEGs had combined scores at or below .051.
    # Allow normal camera/JPEG edge ringing; only act on excess evidence.
    excess=ratio*min(1.,fraction/.45)-.055
    amount=0.
    if candidates>=40 and len(hits)>=12 and fraction>=.12 and excess>0:
        amount=round(float(np.clip(excess*8,0,1.5)),1)
    halo_amount=amount
    # Bias only positive sharpening evidence. Clean images retain a zero
    # setting; flat patches and identified W55 photos get no added bias.
    model=str(im.info.get('w55_capture_hints',{}).get('model','')).upper()
    edge_energy=max(float(np.mean(np.abs(np.diff(y,axis=i)))) if y.shape[i]>1 else 0. for i in (0,1))
    if 'DSC-W55' not in model and float(y.std())>.035 and edge_energy>.0025:
        amount=_auto_soften_bias(amount)
    # Only rescue misses at the existing automatic floor. Keep successful
    # estimates and native W55 captures on their established path.
    if amount<=.4 and 'DSC-W55' not in model and min(y.shape)>=512 and float(y.std())>.035 and edge_energy>.0025:
        extra_halo,extra_texture=_supplemental_sharpening(y)
        amount=max(amount,extra_halo,extra_texture)
        # Large originals can have crisp texture at a wider pixel scale than
        # the native-grid test detects. Check several area-averaged analysis
        # grids (no Lanczos ringing); never resize the actual filter input.
        # Require corroboration, and only rescue a native-grid miss.
        if amount<=.4 and max(y.shape)>2048:
            h,w=y.shape
            estimates=[]
            for long_side in (1200,1350,1500,1650,1800,1950):
                check_cancelled()
                scale=long_side/max(h,w)
                dims=(max(1,round(w*scale)),max(1,round(h*scale)))
                if min(dims)<512: continue
                reduced=cv2.resize(y,dims,interpolation=cv2.INTER_AREA)
                _,texture_estimate=_supplemental_sharpening(reduced)
                if texture_estimate>.4: estimates.append(texture_estimate)
            if len(estimates)>=2:
                amount=max(amount,sorted(estimates)[-2])
    # Keep successful legacy estimates: stronger evidence is used only to
    # rescue a floor-level miss. This avoids over-softening moderate sharpening.
    if amount<=.4 and 'DSC-W55' not in model and min(y.shape)>=128 and float(y.std())>.035 and edge_energy>.0025:
        amount=_corroborate_sharpening(y,amount)
    return {'amount':amount,'halo_amount':halo_amount,'edges':candidates,'halo_edges':len(hits),'halo_fraction':round(fraction,3),'halo_ratio':round(ratio,3)}



def analyze_source_tone(im):
    """Conservative detector for bright/HDR-like phone processing.
    Separate from W55-style EV: this targets lifted shadows and compressed,
    over-clean tonal rendering in the source photo."""
    y=source_luma(im)
    q02,q05,q25,q50,q75,q95,q98=np.quantile(y,[.02,.05,.25,.50,.75,.95,.98])
    # Mid-scale local contrast. Tone-mapped/HDR phone images often have both
    # lifted shadows and unusually persistent local contrast.
    blur=cv2.GaussianBlur(y,(0,0),4.0)
    local=float(np.std(y-blur))
    lift=max(0., q05-.085)*2.8 + max(0., q25-.30)*1.4
    bright=max(0., q50-.58)*1.8 + max(0., q75-.76)*1.3
    compressed=max(0., .84-(q95-q05))*1.0
    clarity=max(0., local-.080)*4.0
    hdr_amount=float(np.clip(0.60*lift + 0.65*compressed + 0.35*clarity,0,0.8))
    ev=float(np.clip(-(0.45*bright + 0.35*max(0.,q75-.78)*2.0 + 0.20*lift),-.8,0.))
    # Do not aggressively darken high-contrast normal photos or genuinely dark scenes.
    if q25<.18 or q98>.99 and q05<.05:
        hdr_amount=min(hdr_amount,0.2)
    if q25<.22 and q50<.45:
        ev=min(0., ev+0.2)
    return {'hdr_amount':round(hdr_amount,2),'auto_ev':round(ev,1),'q05':round(float(q05),3),'q25':round(float(q25),3),'q50':round(float(q50),3),'q75':round(float(q75),3),'q95':round(float(q95),3),'local_contrast':round(local,3)}

def reduction_kernel(ratio):
    """Positive, scale-dependent low-pass before Lanczos reduction."""
    sigma=max(.40*np.sqrt(max(0.,ratio*ratio-1.)), .40*min(1.,max(0.,ratio-1.)/.15))
    if sigma<.1: return np.ones((1,1),np.float32)
    k=cv2.getGaussianKernel(2*int(np.ceil(4*sigma))+1,sigma,cv2.CV_32F)
    # Tiny kernels would round to identity; avoid a needless full-image pass.
    if k[k.size//2,0]>=.9999: return np.ones((1,1),np.float32)
    return k


def resize_photo(im, target, box=None):
    """Lanczos-3 for photographic resizing, with scale-adaptive antialiasing.
    Prefilter only reducing axes. Pillow widens the Lanczos kernel on reduction.
    """
    w,h=im.size
    tw,th=target
    l,t,r,b=box if box is not None else (0.,0.,float(w),float(h))
    if (tw,th)==(w,h) and (l,t,r,b)==(0.,0.,float(w),float(h)):
        result=im.copy(); result.info.pop(FLOAT_KEY,None); return result
    eps=1e-7
    down_x=tw<r-l-eps; down_y=th<b-t-eps
    kx=reduction_kernel((r-l)/tw) if down_x else np.ones((1,1),np.float32)
    ky=reduction_kernel((b-t)/th) if down_y else np.ones((1,1),np.float32)
    if len(kx)>1 or len(ky)>1:
        # Photographic float planes retain their precision. RGB previews are
        # already byte images; OpenCV returns the same dtype and channel order.
        im=Image.fromarray(cv2.sepFilter2D(np.asarray(im),-1,kx,ky,borderType=cv2.BORDER_REFLECT_101))
    result=im.resize((tw,th),Image.Resampling.LANCZOS,box=(l,t,r,b))
    result.info.pop(FLOAT_KEY,None) # display/analysis proxy, not the retained source
    return result


def resize_preview(im,target,box=None):
    """Display-only pure Lanczos-3, including fractional viewport geometry.
    Pillow already widens its kernel for reduction. No extra Gaussian pass,
    no full-size filtered copy. Never transfer the retained float source to a tile.
    """
    result=im.resize(target,Image.Resampling.LANCZOS,box=box)
    result.info.pop(FLOAT_KEY,None)
    return result


def photo_thumbnail(im, bounds):
    """Fit inside a display box without enlarging, using pure Lanczos-3."""
    w,h=im.size
    factor=min(1.,bounds[0]/w,bounds[1]/h)
    target=(max(1,round(w*factor)),max(1,round(h*factor)))
    return resize_preview(im,target)


def import_sensor(im, scan=True):
    """Keep the untouched input and a proportional, uncropped sensor preview."""
    retained=im.info.get('w55_fullres_image')
    fullres=retained if retained is not None else im.copy()
    original=tuple(fullres.info.get('w55_original_size',fullres.size))
    report=im.info.get('w55_source_analysis') or fullres.info.get('w55_source_analysis')
    tone=im.info.get('w55_source_tone') or fullres.info.get('w55_source_tone')
    if report is None and scan: report=analyze_sharpening(fullres)
    check_cancelled()
    if tone is None and scan: tone=analyze_source_tone(fullres)
    check_cancelled()
    target=sensor_dimensions(fullres.size)
    # Reuse the untouched sensor view on repeat renders; do not re-scan it.
    result=im if retained is not None and im.size==target else resize_photo(fullres,target)
    if 'w55_capture_hints' in fullres.info:
        result.info['w55_capture_hints']=fullres.info['w55_capture_hints'].copy()
    result.info['w55_fullres_image']=fullres
    result.info['w55_original_size']=original
    if report is not None: result.info['w55_source_analysis']=dict(report)
    if tone is not None: result.info['w55_source_tone']=dict(tone)
    return result


def load_sensor(path, scan=True):
    return import_sensor(load_rgb(path),scan=scan)


def prepare_source_softened_sensor(im, amount):
    """Only input de-sharpening operates at original source resolution.
    Resize the entire image proportionally, without any crop.
    """
    fullres=im.info.get('w55_fullres_image',im)
    target=sensor_dimensions(fullres.size)
    rgb=srgb_to_linear(encoded_rgb(fullres))
    if amount>0:
        rgb=source_soften_pass(rgb,amount,pixel_scale=1.0)
    return resample_float(rgb,target,(0.,0.,float(fullres.width),float(fullres.height)))


def cap_output_size(target_size, original_size):
    """Never export above the imported file's oriented pixel dimensions."""
    tw,th=map(int,target_size); ow,oh=map(int,original_size)
    if tw<1 or th<1 or ow<1 or oh<1:
        raise ValueError('Invalid output or original dimensions')
    scale=min(1.,ow/tw,oh/th)
    return (max(1,round(tw*scale)), max(1,round(th*scale)))


def final_output_geometry(sensor_size, original_size, mode, framing='crop', position=.5, allow_upscale=False):
    """Compute final output dimensions.
    By default, never export above the imported pixel dimensions. When
    allow_upscale is enabled, honor the selected output mode instead.
    """
    target,box=output_geometry(sensor_size,mode,framing,position)
    if allow_upscale:
        return target,box
    if framing=='preserve' and mode not in ('native','original'):
        target,_=output_geometry(original_size,mode,framing,position)
        return target,box
    return cap_output_size(target,original_size),box


def resample_float(rgb,target,box):
    """Crop and direction-aware resampling, float channels until quantization."""
    h,w=rgb.shape[:2]
    if target==(w,h) and box==(0.,0.,float(w),float(h)):
        return np.clip(rgb,0,1)
    out=np.empty((target[1],target[0],3),np.float32)
    for c in range(3):
        plane=Image.fromarray(np.ascontiguousarray(rgb[:,:,c]))
        out[:,:,c]=np.asarray(resize_photo(plane,target,box))
    return np.clip(out,0,1)


def statistics(im):
    full=im.info.get('w55_fullres_image',im)
    if FLOAT_KEY in full.info:
        w,h=im.size; factor=min(1.,384/w,384/h)
        target=(max(1,round(w*factor)),max(1,round(h*factor)))
        x=resample_float(encoded_rgb(full),target,(0.,0.,float(full.width),float(full.height)))
    else:
        small=im.copy(); small.thumbnail((384,384)); x=np.asarray(small,dtype=np.float32)/255
    hsv=cv2.cvtColor(x,cv2.COLOR_RGB2HSV); y=x@np.array([.2126,.7152,.0722],np.float32)
    q=np.quantile(y,[.05,.25,.5,.75,.95]); top=hsv[:max(1,len(x)//3)]
    sky=float(np.mean((top[:,:,0]>175)&(top[:,:,0]<250)&(top[:,:,1]>.10)&(top[:,:,2]>.45)))
    warm=float(np.mean((hsv[:,:,0]<65)&(hsv[:,:,1]>.16)&(hsv[:,:,2]>.25)))
    h,sat,v=hsv[:,:,0],hsv[:,:,1],hsv[:,:,2]
    green=((h>55)&(h<165)&(sat>.25)&(v>.15))
    green_fraction=float(green.mean()); green_sat=float(np.median(sat[green])) if green.any() else 0.
    top_neutral=float(np.mean((top[:,:,1]<.14)&(top[:,:,2]>.68)))
    return {'p05':float(q[0]),'p25':float(q[1]),'median':float(q[2]),'p75':float(q[3]),'p95':float(q[4]),'sky':sky,'warm':warm,'green_fraction':green_fraction,'green_sat':green_sat,'top_neutral':top_neutral}

def heuristic_scene(s):
    if s['median']<.22 and s['p75']<.40: return 'Night'
    # A bright neutral background with a few green objects is not enough
    # evidence of a cloudy sky (e.g. indoor portraits or studio targets).
    if s['green_fraction']>.10 and s['top_neutral']>.20 and s['sky']<.10 and s['median']>.28 and s['p95']-s['p05']<.70: return 'Overcast'
    # A large blue upper region is stronger evidence of clear daylight than
    # global contrast, which can be low when the frame is mostly sky.
    if s['sky']>.35 and s['p25']>.24: return 'Daylight'
    if s['sky']>.16: return 'Daylight' if s['p95']-s['p05']>.63 else 'Overcast'
    # Shaded vegetation can dominate an outdoor frame even without visible sky.
    if s['green_fraction']>.18 and s['median']>.24 and s['p75']>.43 and s['p95']>.65: return 'Daylight'
    if s['warm']>.60 and s['median']<.55: return 'Tungsten'
    if s['p95']-s['p05']>.70 and s['median']>.34: return 'Daylight'
    return 'Indoor daylight'

@lru_cache(maxsize=1)
def clip_model():
    import torch
    from transformers import CLIPModel, CLIPProcessor
    path=ROOT/'ai_model'
    if not (path/'config.json').exists(): raise RuntimeError('AI model not installed. Run Start_W55_Studio.bat --repair from Command Prompt.')
    device='cpu'
    if torch.cuda.is_available():
        try:
            torch.ones(1,device='cuda').sum().item(); device='cuda'
        except Exception: pass
    model=CLIPModel.from_pretrained(str(path),local_files_only=True,use_safetensors=True).eval().to(device)
    proc=CLIPProcessor.from_pretrained(str(path),local_files_only=True,use_fast=False)
    return model,proc,device

def metadata_scene(im):
    """Use explicit capture evidence, not source ISO or exposure as target settings."""
    hints=im.info.get('w55_capture_hints')
    if hints is None:
        # Also support direct PIL callers, not just files loaded by Studio.
        try:
            e=im.getexif(); sub=e.get_ifd(34665)
            hints={name:sub.get(tag,e.get(tag)) for name,tag in
                   (('flash',37385),('light_source',37384))}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, SyntaxError):
            return None
    if not isinstance(hints,dict): return None
    flash=hints.get('flash')
    # EXIF Flash bit 0 means fired, bit 5 means no flash function.
    if isinstance(flash,int) and 0<=flash<=127 and flash&1 and not flash&32:
        return 'Flash-like','EXIF: flash fired'
    # Explicit tungsten white balance is a useful hint, not a measured illuminant.
    if hints.get('light_source')==3:
        return 'Tungsten','EXIF: tungsten light source'
    return None


def scene_analysis(im,scene='Auto',ai=False):
    s=statistics(im); method='Image statistics'; confidence=None
    if scene!='Auto': return scene,s,'Manual',None
    hint=metadata_scene(im)
    if hint is not None: return hint[0],s,hint[1],None
    choice=heuristic_scene(s)
    if ai:
        try:
            import torch
            model,proc,device=clip_model()
            inputs=proc(text=list(SCENE_LABELS.values()),images=im,return_tensors='pt',padding=True).to(device)
            check_cancelled()
            with torch.inference_mode(): p=model(**inputs).logits_per_image.softmax(-1)[0].cpu().numpy()
            check_cancelled()
            order=np.argsort(p); confidence=float(p[order[-1]])
            if confidence>=.35 and p[order[-1]]-p[order[-2]]>=.08:
                choice=list(SCENE_LABELS)[order[-1]]; method=f'CLIP ({device})'
            else: method=f'Image statistics (CLIP uncertain, {device})'
        except Exception as exc: method=f'Image statistics (AI unavailable: {exc})'
    return choice,s,method,confidence

def auto_iso(scene, stats):
    if scene=='High Sensitivity':
        return 1000 if stats['median']<.24 else 800 if stats['median']<.45 else 400
    return PROFILES[scene]


def tenth(x, low, high):
    return float(round(max(low,min(high,x)),1))


def auto_midtone_ev(scene, stats, tone=None):
    """Conservative auto EV for already-rendered source photos.
    Separate from HDR-look rollback: this is for overall midtone brightness,
    not lifted-shadow phone processing."""
    limits={'Daylight':(.53,.71),'Overcast':(.56,.69),
            'Indoor daylight':(.51,.62),'Tungsten':(.48,.60),
            'Flash-like':(.54,.71),'High Sensitivity':(.53,.67)}
    ev=float((tone or {}).get('auto_ev',0.)) if tone else 0.
    if stats.get('p05',0)>.42:
        return 0.
    if scene not in limits:
        out=tenth(ev,-.8,.4)
        if stats.get('top_neutral',0)>.20 and stats.get('sky',0)<.10:
            out=tenth((out+max(out,-0.3))/2.,-.8,.4)
        return out
    med,upper=limits[scene]
    excess=min(stats['median']-med,stats['p75']-upper)
    if excess>.015 and stats['p25']>.20:
        ev=min(ev, -min(.8,excess*6.0))
    out=tenth(ev,-.8,.4)
    if stats.get('top_neutral',0)>.20 and stats.get('sky',0)<.10:
        out=tenth((out+max(out,-0.3))/2.,-.8,.4)
    return out


def source_hdr_rollback(rgb, amount):
    """Reduce lifted-shadow / HDR-like source tonemapping without using EV.
    Works primarily on shadow and lower-mid luminance, preserving highlights.
    """
    if amount is None or amount<=0: return rgb
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    target=np.power(np.clip(y,0,1),1.+0.34*amount)
    protect=_smoothstep(y,.70,.98)
    y2=target*(1.-protect)+y*protect
    ratio=y2/np.maximum(y,1e-5)
    return np.clip(rgb*ratio[...,None],0,1)


def midtone_exposure(rgb,ev):
    """Highlight-protected EV-like input tone correction, in linear RGB.
    A rational curve has fixed black/white endpoints and monotone response.
    Common RGB gain preserves channel ratios; max-channel headroom avoids clipping.
    """
    if ev==0: return rgb
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    peak=np.maximum(np.maximum(rgb[:,:,0],rgb[:,:,1]),rgb[:,:,2])
    # Protect bright/saturated channels without changing hue. Dark midtones
    # receive close to the requested gain; white and black stay fixed.
    anchor=np.clip(np.maximum(y,peak),0,1)
    g=2.**ev
    gain=g/(1.+(g-1.)*anchor)
    return np.clip(rgb*gain[...,None],0,1)


def auto_headroom(scene, stats):
    """Estimate limited dynamic range strength by scene character.
    Overcast / neutral scenes should not be pushed as hard as flash or strong sunlight."""
    amt=.75
    if scene in ('Overcast','Indoor daylight','Tungsten'): amt=.60
    elif scene=='Daylight': amt=.80
    elif scene in ('Flash-like','High Sensitivity'): amt=.90
    # Neutral cloudy top-of-frame: back off the clipping feel.
    if stats.get('top_neutral',0)>.20 and stats.get('sky',0)<.10:
        amt-=.10
    # Very bright/high-key scenes can tolerate slightly more headroom loss.
    if stats.get('p75',0)>.72 and stats.get('p95',0)>.88:
        amt+=.05
    # Preserve low-contrast scenes.
    if stats.get('median',0)<.44 and stats.get('p75',0)<.64:
        amt-=.05
    return tenth((1.+tenth(float(np.clip(amt,0.,1.25)),0.,2.))/2.,0.,2.)


def auto_settings(im, ai=False):
    """One-shot, editable estimates. CLIP (optional) classifies the scene;
    numerical image statistics set the controls. Not actual camera metering.
    """
    choice,stats,method,confidence=scene_analysis(im,'Auto',ai)
    iso=auto_iso(choice,stats)
    strength=1.
    sharp=im.info.get('w55_source_analysis')
    if sharp is None: sharp=analyze_sharpening(im)
    tone=im.info.get('w55_source_tone')
    if tone is None: tone=analyze_source_tone(im)
    exposure=auto_midtone_ev(choice,stats,tone)
    # NR is ISO dependent inside noise_reduction, so don't double-count ISO here.
    values={'scene':choice,'iso':str(iso),'strength':strength,'texture':1.,'nr':1.,'optics':2.,'fringe':1.5,'source_soften':max(.4,float(sharp.get('amount',0.))),'source_hdr':tenth(float(tone.get('hdr_amount',0.)),0.,1.5),'exposure':exposure,'headroom':auto_headroom(choice,stats),'legacy_sharp':1.}
    return values,(choice,stats,method,confidence)


def apply_lut_cpu(rgb,lut):
    # Trilinear interpolation in bounded row blocks. RGB data; LUT axes B,G,R.
    n=len(lut); out=np.empty_like(rgb)
    for i in range(0,len(rgb),128):
        x=np.clip(rgb[i:i+128],0,1)*(n-1); lo=np.floor(x).astype(np.int32); hi=np.minimum(lo+1,n-1); f=x-lo.astype(x.dtype) if x.dtype==np.float32 else x-lo
        r,g,b=np.moveaxis(lo,-1,0); R,G,B=np.moveaxis(hi,-1,0); fr,fg,fb=np.moveaxis(f.astype(np.float32),-1,0)
        fr,fg,fb=fr[...,None],fg[...,None],fb[...,None]
        low=(lut[b,g,r]*(1-fr)+lut[b,g,R]*fr)*(1-fg)+(lut[b,G,r]*(1-fr)+lut[b,G,R]*fr)*fg
        high=(lut[B,g,r]*(1-fr)+lut[B,g,R]*fr)*(1-fg)+(lut[B,G,r]*(1-fr)+lut[B,G,R]*fr)*fg
        out[i:i+128]=low*(1-fb)+high*fb
    return out

def apply_lut(rgb,lut,gpu):
    if gpu:
        try:
            import torch
            import torch.nn.functional as F
            if not torch.cuda.is_available(): raise RuntimeError('CUDA not available')
            out=np.empty_like(rgb)
            with torch.inference_mode():
                table=torch.from_numpy(lut).to('cuda').permute(3,0,1,2).unsqueeze(0).contiguous()
                for i in range(0,len(rgb),256):
                    grid=torch.from_numpy(rgb[i:i+256]).to('cuda').mul(2).sub(1).unsqueeze(0).unsqueeze(0)
                    z=F.grid_sample(table,grid,mode='bilinear',padding_mode='border',align_corners=True)
                    out[i:i+256]=z[0,:,0].permute(1,2,0).cpu().numpy()
            return out,'CUDA LUT'
        except Exception as exc: return apply_lut_cpu(rgb,lut),f'CPU (CUDA fallback: {exc})'
    return apply_lut_cpu(rgb,lut),'CPU'

# Review-informed relative strengths; not measured sensor noise curves.
# Each tuple: (detail-smear base, luma noise, chroma noise, sharpening, chroma NR)
TEXTURE={100:(.65,.0023,.0015,.12,.16),200:(.85,.0035,.0024,.11,.22),400:(1.20,.0060,.0042,.08,.34),800:(1.80,.0105,.0075,.04,.52),1000:(2.20,.0145,.0105,.02,.62)}

def _smoothstep(x, edge0, edge1):
    t=np.clip((x-edge0)/max(edge1-edge0,1e-6),0,1)
    return t*t*(3-2*t)

# Effective outward channel offsets at the corner (native pixels), estimated
# from achromatic edge crossings in six native W55 JPEGs. Values are rounded;
# source edges, JPEG subsampling and focus confound optical-only measurement.
# Fixed W55 wide-angle optical response; no selectable lens profiles.
W55_OPTICAL_OFFSETS=(.90,.49)


def fringe_pass(rgb, amount, offsets=(.90,.49)):
    """Signed radial lateral CA plus mild differential channel spread.
    No painted purple edge, and no artificial opposing red/cyan doublet.
    """
    if amount <= 0: return rgb
    h,w=rgb.shape[:2]; cx=(w-1)/2; cy=(h-1)/2
    scale=sensor_pixel_scale((h,w))
    yy,xx=np.indices((h,w),dtype=np.float32)
    radius=np.float32(max(np.hypot(cx,cy),1.))
    dx=(xx-cx)/radius; dy=(yy-cy)/radius
    radial=np.sqrt(dx*dx+dy*dy)
    out=rgb.copy()
    for channel,offset,spread in ((0,offsets[0],.46),(2,offsets[1],.72)):
        shift=offset*scale*amount
        plane=rgb[:,:,channel]
        moved=cv2.remap(plane,xx-shift*dx,yy-shift*dy,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REFLECT_101)
        # Slightly broader R/B edge response than G, observed in several originals.
        # Spread is an effective estimate, not a measured optical PSF.
        sigma=max(.15,spread*scale*amount)
        if sigma>.25:
            blurred=cv2.GaussianBlur(moved,(0,0),sigma)
            moved+=(blurred-moved)*(.20+.80*radial)
        out[:,:,channel]=moved
    return out


def srgb_to_linear(rgb):
    rgb=np.clip(rgb,0,1).astype(np.float32,copy=False)
    return np.where(rgb<=.04045,rgb/12.92,((rgb+.055)/1.055)**2.4).astype(np.float32)


def linear_to_srgb(rgb):
    rgb=np.clip(rgb,0,1).astype(np.float32,copy=False)
    return np.where(rgb<=.0031308,12.92*rgb,1.055*rgb**(1/2.4)-.055).astype(np.float32)


# Signal-dependent noise variance = shot * signal + read**2. These effective
# linear-RGB parameters are illustrative, NOT measured W55 electrons or gain.
# Independent channels approximate capture noise; no claim of RAW CFA access.
SENSOR_NOISE={100:(.00010,.0015),200:(.00020,.0025),400:(.00040,.0045),
              800:(.00080,.0080),1000:(.00110,.0110)}


def effective_noise_iso(iso):
    """Noise floor: nominal 100 -> old 200, 1000 unchanged."""
    return 200.+(float(iso)-100.)*800./900.


def noise_parameters(iso, calibration, lum):
    """Interpolate old capture noise coefficients and calibration in ISO space."""
    effective=effective_noise_iso(iso)
    keys=sorted(SENSOR_NOISE)
    hi=next((k for k in keys if k>=effective),keys[-1]); lo=max(k for k in keys if k<=effective)
    f=(effective-lo)/(hi-lo) if hi!=lo else 0.
    shot,read=(a+(b-a)*f for a,b in zip(SENSOR_NOISE[lo],SENSOR_NOISE[hi]))
    def gain(k):
        rows=(calibration or {}).get('noise',{}).get(str(k),[])
        if not rows: return 1.
        pts=sorted((r['level'],r['gain']) for r in rows)
        return np.interp(lum,[p[0] for p in pts],[p[1] for p in pts]).astype(np.float32)
    g=gain(lo)
    if f: g=g*(1-f)+gain(hi)*f
    return shot,read,g


def sensor_noise(rgb,iso,amount,seed,calibration=None,shadow_blue_scale=1.):
    """Independent luminance photon/read noise and separate chroma fields.
    Effective linear-light luma/opponent model, not recovered CCD RAW.
    Only the generated noise fields are spatially filtered, never image luminance.
    All noise is generated before the original V2.8.5 NR stage.
    """
    if amount<=0: return rgb
    rng=np.random.default_rng(seed)
    y=np.clip(cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY),0,1)
    shot,read,gainmap=noise_parameters(iso,calibration,linear_to_srgb(y))
    mult=amount*gainmap
    level=(effective_noise_iso(iso)-100)/900.
    # Poisson arrivals have larger absolute variance at higher signal, but
    # lower relative noise. Read noise remains present in deep shadows.
    # A gentle highlight taper is an effective rendering approximation.
    taper=1.-(.20+.32*level)*_smoothstep(y,.35,.95)
    photons=rng.poisson(y/shot).astype(np.float32)
    # Optional reference-fitted residual noise shape, keyed by nominal ISO.
    # The historical signal-dependent variance and NR estimate stay intact.
    fine_factor,coarse_factor,chroma_factor=(calibration or {}).get('noise_shape',{}).get(str(iso),(1.,0.,1.))
    fine_chroma=(calibration or {}).get("fine_chroma",{}).get(str(iso),.60) if str(iso) in (calibration or {}).get("noise_shape",{}) else .60
    dy=(photons*shot-y+rng.standard_normal(y.shape,dtype=np.float32)*read)*(.68*mult*taper*fine_factor)
    del photons
    sigma=np.sqrt(shot*y+read*read)*mult
    shadow=1.-_smoothstep(y,.06,.48)
    # Chroma has a fine independent component plus a bounded correlated
    # component from independent white noise. No repeated tiles or pattern.
    scale=float(np.clip(sensor_pixel_scale(y.shape),.4,2.))
    def chroma(spread):
        fine=rng.standard_normal(y.shape,dtype=np.float32)
        field=rng.standard_normal(y.shape,dtype=np.float32)
        coarse=cv2.GaussianBlur(field,(0,0),max(.55,spread*scale))
        coarse/=max(float(coarse.std()),1e-6)
        # ISO-dependent shadow color noise; reference shape accounts for NR.
        return sigma*(fine_chroma*fine+chroma_factor*(.10+.26*level)*shadow*coarse)*taper
    r=chroma(1.35); b=chroma(1.85)
    if coarse_factor:
        # Mixed-scale correlated field to keep the residual luminance noise
        # spatially related but less uniformly cloudy in smooth backgrounds.
        f1=rng.standard_normal(y.shape,dtype=np.float32)
        f2=rng.standard_normal(y.shape,dtype=np.float32)
        s1=max(.45,.65*scale)
        s2=max(.60,1.20*scale)
        f1=cv2.GaussianBlur(f1,(0,0),s1)
        f2=cv2.GaussianBlur(f2,(0,0),s2)
        field=.85*f1+.30*f2
        field/=max(float(field.std()),1e-6)
        coarse_gain=coarse_factor*(.92-.10*level)
        dy+=sigma*taper*coarse_gain*field
        del f1,f2,field
    # ISO 1000 residual spectrum: soften only the broad component of the
    # generated fields, not source detail. A small gain restores fine grain.
    # Keep custom/legacy calibration and every other ISO unchanged.
    if iso==1000 and str(iso) in (calibration or {}).get('noise_shape',{}):
        def trim(z,k):
            return z-k*cv2.GaussianBlur(z,(0,0),max(.65,2.4*scale))
        dy=trim(dy,.12)*1.08
        r=trim(r,.22)*1.15
        b=trim(b,.22)*1.15
        # ISO 1000 shadow-channel imbalance: empirical approximation of
        # channel-dependent amplification and residual grain in processed JPEGs.
        # Fade out at the black floor and in brighter areas; no new random
        # overlay or modification to the source signal. A small noise-dependent
        # offset counters mean blue lift from clipping and nonlinear tone mapping.
        ratio_b=rgb[:,:,2]/(sigma+1e-8)
        ratio_g=rgb[:,:,1]/(sigma+1e-8)
        weight=(1.-_smoothstep(y,.018,.12))*_smoothstep(ratio_b,.12,.8)*_smoothstep(ratio_g,.12,.8)
        b=b+shadow_blue_scale*weight*(.35*b+.25*(b-cv2.GaussianBlur(b,(0,0),max(.55,.95*scale)))-.075*sigma*np.exp(-.5*ratio_b**2))
        del ratio_b,ratio_g,weight
    out=np.empty_like(rgb)
    out[:,:,0]=rgb[:,:,0]+dy+r
    out[:,:,2]=rgb[:,:,2]+dy+b
    out[:,:,1]=rgb[:,:,1]+dy-(.299*r+.114*b)/.587
    return np.minimum(out,1.)


def _adaptive_band(detail, variance, radius, strength, floor, noise_factor):
    """Neighborhood Wiener gain: a single large coefficient cannot veto NR.
    Smooth the gain field, not the output; coherent detail survives preferentially.
    """
    k=2*radius+1
    energy=cv2.boxFilter(detail*detail,-1,(k,k),normalize=True)
    expected=np.maximum(variance*noise_factor,1e-10)
    signal=np.maximum(energy-expected,0.)
    gain=floor+(1.-floor)*signal/(signal+strength*expected+1e-10)
    gain=cv2.boxFilter(gain,-1,(3,3),normalize=True)
    return detail*gain


def noise_reduction(rgb,iso,nr,pixel_scale=None,noise_amount=1.,calibration=None):
    """Local signal/noise power shrinkage in luminance and independent chroma.
    Not Sony's proprietary algorithm. All bands are processed on the sensor grid.
    """
    if nr<=0: return rgb
    scale=float(np.clip(sensor_pixel_scale(rgb.shape),.4,2.)) if pixel_scale is None else pixel_scale
    level=(iso-100)/900
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    shot,read,gain=noise_parameters(iso,calibration,linear_to_srgb(y))
    # Use a locally averaged signal so the noise estimate doesn't follow spikes.
    variance=(shot*np.clip(cv2.GaussianBlur(y,(0,0),max(.5,scale)),0,1)+read*read)*(max(0.,noise_amount)*gain+.12)**2
    radius=max(2,round(3*scale)); blend=min(1.,nr)
    # At high ISO progressively attenuate fine and mid-frequency detail. Retain
    # a small continuous residual instead of isolated hard-threshold speckles.
    floor=(.72-.20*level)/(1.+nr**2.5)
    # High-ISO NR: narrower second smoothing band limits overly broad residual
    # grain while retaining local power shrinkage. Fit to processed references;
    # not a recovered Sony kernel. Preserve the low-ISO and custom-gain paths.
    smear_scale=(1.-.20*level) if (iso>=800 and noise_amount>0 and str(iso) in (calibration or {}).get('noise_shape',{})) else 1.
    def bandpass(z, chroma=False):
        a=cv2.GaussianBlur(z,(0,0),max(.55,(.90 if not chroma else 1.15)*scale))
        b=cv2.GaussianBlur(a,(0,0),max(.65,(1.25+1.15*level if not chroma else 1.75+2.0*level)*scale*smear_scale))
        v=variance*(1.0 if not chroma else 1.6)
        fine=_adaptive_band(z-a,v,radius,nr*(1.9+2.6*level)*(1.7 if chroma else 1.),floor*(.35 if chroma else 1.),.36 if not chroma else .55)
        # Small, calibrated survival of stronger fine chroma deviations.
        # Smooth gating avoids an isolated hard-threshold speckle generator.
        # This is an RGB-domain approximation, not Sony Clear RAW code.
        if chroma and noise_amount>0 and str(iso) in (calibration or {}).get('noise_shape',{}):
            keep=(calibration or {}).get('chroma_tail_keep',{}).get(str(iso),0.)*min(1.,noise_amount)
            if keep:
                residual=z-a
                tail=_smoothstep(np.abs(residual)/np.sqrt(v+1e-10),.65,1.6)
                fine=fine+keep*tail*(residual-fine)
        mid=_adaptive_band(a-b,v,radius+1,nr*(.8+2.5*level)*(2.6 if chroma else 1.),floor*(.5 if chroma else 1.),.055 if not chroma else .065)
        filtered=b+fine+mid
        # Strong coherent edges, not individual noise spikes, retain their shape.
        gx=cv2.Sobel(a,cv2.CV_32F,1,0,ksize=3,scale=.125)
        gy=cv2.Sobel(a,cv2.CV_32F,0,1,ksize=3,scale=.125)
        edge=_smoothstep(np.hypot(gx,gy)/np.sqrt(v+1e-10),2.5,6.)
        return z+(filtered-z)*blend*(1.-edge*.9)
    y2=bandpass(y)
    # Two independent opponents, reconstruct G to keep luma invariant.
    r=bandpass(rgb[:,:,0]-y,True); b=bandpass(rgb[:,:,2]-y,True)
    out=np.empty_like(rgb); out[:,:,0]=y2+r; out[:,:,2]=y2+b
    out[:,:,1]=y2-(.299*r+.114*b)/.587
    return out


@lru_cache(maxsize=32)
def _band_variance_factors(scale,sigmas):
    impulse=np.zeros((101,101),np.float32); impulse[50,50]=1.
    bands=[impulse]+[cv2.GaussianBlur(impulse,(0,0),max(.4,s*scale)) for s in sigmas]
    return tuple(float(np.sum((a-b)**2)) for a,b in zip(bands,bands[1:]))


def source_soften_pass(rgb, amount, pixel_scale=None):
    """Rollback oversharpened / overly crisp modern source rendering before the
    simulated W55 lens/sensor path. This is stronger than a simple blur blend:
    it also reduces small high-frequency luma acutance and slightly softens
    chroma, which helps remove the clean modern-phone look.
    """
    if amount<=0:
        return rgb
    scale=float(np.clip(min(rgb.shape[:2])/2304,.4,2.)) if pixel_scale is None else pixel_scale
    sigma=max(.22,(.42+.62*amount)*scale)
    base=cv2.GaussianBlur(rgb,(0,0),sigma)
    blend=min(.86,.50*amount)
    out=rgb+(base-rgb)*blend
    y=cv2.cvtColor(out,cv2.COLOR_RGB2GRAY)
    fine_base=cv2.GaussianBlur(y,(0,0),max(.35,.55*scale))
    fine=y-fine_base
    mid=fine_base-cv2.GaussianBlur(y,(0,0),max(.5,1.25*scale))
    coring=_smoothstep(np.abs(fine),.0035,.020)+0.55*_smoothstep(np.abs(mid),.004,.025)
    rollback=(.28*amount*fine + .16*amount*mid)*np.clip(coring,0,1)
    out=np.clip(out-rollback[...,None],0,1)
    y=cv2.cvtColor(out,cv2.COLOR_RGB2GRAY)
    r=out[:,:,0]-y; b=out[:,:,2]-y
    rs=cv2.GaussianBlur(r,(0,0),max(.30,.65*scale)); bs=cv2.GaussianBlur(b,(0,0),max(.30,.75*scale))
    mix=min(.55,.22+.18*amount)
    out[:,:,0]=y+r*(1-mix)+rs*mix
    out[:,:,2]=y+b*(1-mix)+bs*mix
    out[:,:,1]=y-(.299*(out[:,:,0]-y)+.114*(out[:,:,2]-y))/.587
    return np.clip(out,0,1)


def highlight_diffusion(rgb,amount,pixel_scale=1.):
    """Approximate compact-lens veiling at bright boundaries, in linear light.
    Broad, weak achromatic/scene-colored optical PSF; not measured CCD blooming.
    The optical component is energy-redistributing, not a post-process overlay.
    """
    if amount<=0: return rgb
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    weight=_smoothstep(y,.70,.96)*_smoothstep(np.maximum(np.maximum(rgb[:,:,0],rgb[:,:,1]),rgb[:,:,2]),.82,.995)
    if not np.any(weight>0): return rgb
    bright=rgb*weight[...,None]
    halo=.56*cv2.GaussianBlur(bright,(0,0),max(.5,2.4*pixel_scale))
    halo+=.30*cv2.GaussianBlur(bright,(0,0),max(.7,8.0*pixel_scale))
    halo+=.14*cv2.GaussianBlur(bright,(0,0),max(1.,22.0*pixel_scale))
    return np.maximum(rgb+(.115*amount)*(halo-bright),0)

def highlight_charge_spill(rgb,amount,pixel_scale=1.):
    """Proxy for clipped-channel spill/bloom near and beyond full scale.
    Simulates slight blooming around overexposed highlights, not CCD streaking.
    """
    if amount<=0 or float(rgb.max())<=1: return np.minimum(rgb,1)
    peak=np.maximum(np.maximum(rgb[:,:,0],rgb[:,:,1]),rgb[:,:,2])
    excess=np.clip(rgb-1,0,1)
    near=_smoothstep(peak,.93,1.04)
    if float(excess.max())<=0 and not np.any(near>0):
        return np.minimum(rgb,1)
    seed=np.maximum(excess, np.maximum(rgb-.985,0)*near[...,None]*.65)
    spill=.72*cv2.GaussianBlur(seed,(0,0),max(.35,1.0*pixel_scale))
    spill+=.28*cv2.GaussianBlur(seed,(0,0),max(.45,2.2*pixel_scale))
    clipped=np.minimum(rgb,1)
    return np.minimum(clipped+(.14*amount)*spill,1)


def saturated_highlight_veil(rgb,amount,pixel_scale=1.):
    """Reference-guided wide veiling glare at saturated sky/object boundaries.
    Castle reference shows a diffuse transition over tens of native pixels;
    true optical PSF is unknown. A near-white seed avoids colored-object glow.
    Scattering follows highlight color, without painting a blue border.
    Runs on simulated exposure, before hard clipping, noise and NR.
    """
    if amount<=0: return rgb
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    weight=_smoothstep(y,.80,1.00)*_smoothstep(np.minimum(np.minimum(rgb[:,:,0],rgb[:,:,1]),rgb[:,:,2]),.65,.95)
    if float(weight.max())<=0: return rgb
    seed=np.minimum(rgb,1.35)*weight[...,None]
    # Broad wings, native-pixel sigmas. Quarter-size convolution of the broad
    # field is efficient; the near edge stays full-resolution.
    h,w=rgb.shape[:2]; factor=4 if min(h,w)>=512 else 1
    small=cv2.resize(seed,(max(1,w//factor),max(1,h//factor)),interpolation=cv2.INTER_AREA) if factor>1 else seed
    broad=.60*cv2.GaussianBlur(small,(0,0),max(.6,18.*pixel_scale/factor))
    broad+=.40*cv2.GaussianBlur(small,(0,0),max(.8,48.*pixel_scale/factor))
    if factor>1: broad=cv2.resize(broad,(w,h),interpolation=cv2.INTER_LINEAR)
    near=cv2.GaussianBlur(seed,(0,0),max(.5,4.*pixel_scale))
    halo=.28*near+.72*broad
    # Mostly visible in darker adjacent material, not a global contrast filter.
    gate=1.-_smoothstep(y,.30,.80)
    delta=np.maximum(halo-seed,0)*gate[...,None]
    return rgb+(.22*amount)*delta


def capture_pass(rgb,iso,amount,optics,seed,fringe=1.,nr=1.,exposure=0.,calibration=None,highlight_glow=0.,headroom=0.,shadow_blue_scale=1.):
    """Approximate capture in linearized sRGB, not reconstructed scene RAW."""
    h,w=rgb.shape[:2]; scale=float(np.clip(sensor_pixel_scale((h,w)),.4,2.))
    if optics>0:
        yy=np.linspace(-1,1,h,dtype=np.float32)[:,None]; xx=np.linspace(-1,1,w,dtype=np.float32)[None,:]
        rad=np.clip((xx*xx+yy*yy)/2,0,1)
        center_sigma=.34*optics*scale
        edge_sigma=.98*optics*scale
        center=cv2.GaussianBlur(rgb,(0,0),max(.15,center_sigma))
        edge=cv2.GaussianBlur(rgb,(0,0),max(.15,edge_sigma))
        rgb=center+(edge-center)*_smoothstep(rad,.12,.90)[...,None]
    # Scattering is an optical stage, so the existing R/B channel spread
    # also acts on bright halos; no artificial purple overlay is added.
    glow=highlight_glow
    rgb=highlight_diffusion(rgb,glow,scale)
    check_cancelled()
    rgb=fringe_pass(rgb,fringe,W55_OPTICAL_OFFSETS)
    if exposure: rgb=rgb*(2.**exposure)
    rgb=limited_headroom(rgb,iso,headroom)
    rgb=saturated_highlight_veil(rgb,glow,scale)
    rgb=highlight_charge_spill(rgb,glow,scale)
    check_cancelled()
    rgb=sensor_noise(rgb,iso,amount,seed,calibration,shadow_blue_scale)
    check_cancelled()
    rgb=noise_reduction(rgb,iso,nr,noise_amount=amount,calibration=calibration)
    return np.clip(rgb,0,1)


def compact_texture_pass(rgb,amount=.4,pixel_scale=None):
    """Optional weak mid-scale texture pooling after NR, before color/sharpen.
    Preserve strong boundaries and the finest residual noise. Not Sony firmware.
    """
    if amount<=0: return rgb
    scale=float(np.clip(sensor_pixel_scale(rgb.shape),.4,2.)) if pixel_scale is None else pixel_scale
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    fine=cv2.GaussianBlur(y,(0,0),max(.45,.75*scale))
    coarse=cv2.GaussianBlur(fine,(0,0),max(.7,2.25*scale))
    band=fine-coarse
    local=cv2.GaussianBlur(np.abs(band),(0,0),max(.7,2.2*scale))
    edge_x=cv2.Sobel(fine,cv2.CV_32F,1,0,ksize=3,scale=.125)
    edge_y=cv2.Sobel(fine,cv2.CV_32F,0,1,ksize=3,scale=.125)
    edge=cv2.dilate(np.hypot(edge_x,edge_y),np.ones((5,5),np.uint8))
    # Work on visible small texture, not flat-field noise or object boundaries.
    mask=_smoothstep(local,.0015,.008)*(1.-_smoothstep(edge,.012,.05))
    delta=np.clip(band*mask*min(.68,.42*amount),-.012,.012)
    return np.clip(rgb-delta[...,None],0,1)


def limited_headroom(rgb, iso, amount=1.):
    """Halfway blend of V2.9.2 and V2.9.3 linear-light DR responses.
    Preserves channel ratios before saturation; ISO 1000 has a fitted
    upper-midtone trim. Not measured RAW.
    """
    if amount<=0: return rgb
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    peak=np.maximum(np.maximum(rgb[:,:,0],rgb[:,:,1]),rgb[:,:,2])
    level=(iso-100)/900.
    # Average the actual response functions, not just their parameter values.
    old=(.22+.08*level)*_smoothstep(y,.22,.66)
    old+=(.065+.025*level)*_smoothstep(peak,.55,.88)*_smoothstep(y,.18,.43)
    old-=(.12+.10*level)*(1.-_smoothstep(y,.004,.065))
    new=(.15+.06*level)*_smoothstep(y,.34,.79)
    new+=(.040+.018*level)*_smoothstep(peak,.70,.95)*_smoothstep(y,.22,.52)
    new-=(.07+.05*level)*(1.-_smoothstep(y,.003,.050))
    out=rgb*(1.+amount*.5*(old+new))[...,None]
    # The controlled ISO series shows a small loss of upper-mid/highlight
    # brightness at nominal ISO 1000, not extra highlight gain. Keep the
    # deep-shadow noise calibration and the existing lower ISOs untouched.
    # Tie the correction to the existing DR slider (zero remains bypass).
    if iso==1000:
        lum=cv2.cvtColor(out,cv2.COLOR_RGB2GRAY)
        weight=_smoothstep(lum,.008,.085)*(1.-.45*_smoothstep(lum,.60,1.))
        out*= (1.-(.025/.9)*amount*weight)[...,None]
    return out


def contrast_pass(rgb, amount=0.):
    """Manual rendered-RGB tone trim, before final edge enhancement.

    Zero is an exact bypass. A bounded, monotonic S-curve pivots at 0.5
    luminance; negative values open shadows and soften highlights. Common
    channel scaling towards black or white preserves hue and avoids clipping.
    Not a measured Sony tone curve; deliberately independent of auto settings.
    """
    if amount==0: return rgb
    power=2.**(.5*amount)
    out=np.empty_like(rgb)
    for i in range(0,rgb.shape[0],128):
        block=rgb[i:i+128]
        y=np.clip(cv2.cvtColor(block,cv2.COLOR_RGB2GRAY),0.,1.)
        a=y**power; b=(1.-y)**power
        target=a/(a+b)
        delta=target-y
        dark=np.minimum(delta,0.)/np.maximum(y,1e-7)
        light=np.maximum(delta,0.)/np.maximum(1.-y,1e-7)
        out[i:i+128]=np.clip(block*(1.+dark[...,None])+(1.-block)*light[...,None],0.,1.)
    return out


def legacy_sharpen_pass(rgb,iso,amount=1.,pixel_scale=None):
    """Band-limited acutance: emphasize coherent edges of softened detail,
    not the finest noise. Finite correction allows small clipped edge halos.
    An estimated early digital edge enhancer, not Sony firmware.
    """
    if amount<=0: return rgb
    scale=float(np.clip(sensor_pixel_scale(rgb.shape),.4,2.)) if pixel_scale is None else pixel_scale
    level=(iso-100)/900.
    # Native ISO series shows progressively less coherent fine detail.
    # Keep ISO 100 and zero bypass exact; reduce acutance at high ISO.
    amount*=1.-.4*level
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    guide=cv2.GaussianBlur(y,(0,0),max(.4,.60*scale))
    surround=cv2.GaussianBlur(guide,(0,0),max(.55,1.30*scale))
    band=guide-surround
    # Smooth coring removes low-amplitude grain. ISO-dependent gain avoids
    # restoring the noise/fine detail deliberately removed by Clear RAW-like NR.
    mask=_smoothstep(np.abs(band),.004+.005*level,.020+.012*level)
    delta=(.85-.40*level)*amount*band*mask
    delta=np.clip(delta,-.038*amount,.038*amount)
    return np.clip(rgb+delta[...,None],0,1)


def skin_tone_pass(rgb, amount=.8, source=None, flash=False):
    """Source-aware warm-color guard. Preserve L* and varied skin colors.
    A color-only mask can also select similarly colored objects, not a face model.
    Use original color to guard against added red/orange, not a fixed skin hue.
    """
    if amount<=0: return rgb
    out=np.empty_like(rgb)
    for i in range(0,len(rgb),256):
        z=rgb[i:i+256]; lab=cv2.cvtColor(np.clip(z,0,1),cv2.COLOR_RGB2LAB)
        L,a,b=lab[:,:,0],lab[:,:,1],lab[:,:,2]
        c=np.hypot(a,b); h=np.degrees(np.arctan2(b,a))
        weight=_smoothstep(h,12.,28.)*(1.-_smoothstep(h,73.,88.))
        weight*=_smoothstep(c,8.,17.)*(1.-_smoothstep(c,60.,80.))
        weight*=_smoothstep(L,12.,26.)*(1.-_smoothstep(L,91.,99.))
        cap=34.-5.*_smoothstep(L,40.,78.)
        excess=np.maximum(c-cap,0)
        c2=c-weight*min(.80,.62*amount)*excess
        h2=h-weight*min(.70,.40*amount)*np.clip(h-60.,0.,16.)
        aa=c2*np.cos(np.radians(h2)); bb=c2*np.sin(np.radians(h2))
        if source is not None:
            src=source[i:i+256]
            if src.dtype==np.uint8: src=src.astype(np.float32)/255.
            ref=cv2.cvtColor(np.clip(src,0,1),cv2.COLOR_RGB2LAB)
            ra,rb=ref[:,:,1],ref[:,:,2]; rc=np.hypot(ra,rb); rh=np.degrees(np.arctan2(rb,ra))
            sw=_smoothstep(rh,10.,25.)*(1.-_smoothstep(rh,74.,90.))*_smoothstep(rc,7.,15.)
            sw*=weight*min(.95,amount*(1.15 if flash else .85))
            aa-=sw*np.maximum(aa-ra-1.0,0.)
            bb-=sw*np.maximum(bb-rb-1.0,0.)
        active=(np.abs(aa-a)+np.abs(bb-b))>.001
        lab[:,:,1]=aa; lab[:,:,2]=bb
        mapped=cv2.cvtColor(lab,cv2.COLOR_LAB2RGB)
        out[i:i+256]=np.where(active[...,None],np.clip(mapped,0,1),z)
    return out


def sharpen_pass(rgb,iso,amount,pixel_scale=None):
    if amount<=0: return rgb
    scale=float(np.clip(sensor_pixel_scale(rgb.shape),.4,2.)) if pixel_scale is None else pixel_scale
    sharp=TEXTURE[iso][3]
    y=cv2.cvtColor(rgb,cv2.COLOR_RGB2GRAY)
    detail=y-cv2.GaussianBlur(y,(0,0),max(.42,.72*scale))
    # Do not amplify the weak residual grain that NR just removed.
    mask=_smoothstep(np.abs(detail),.009,.035)
    return np.clip(rgb+(sharp*min(amount,1.)*detail*mask)[...,None],0,1)


def load_reference():
    path=ROOT/'w55_reference_profile.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}


def load_calibration():
    # User calibration is separate from the bundled measurements, and wins per scene/ISO.
    data=load_reference()
    path=ROOT/'w55_calibration.json'
    if path.exists():
        local=json.loads(path.read_text(encoding='utf-8'))
        if local.get('schema')!=1: raise ValueError('Unsupported W55 calibration schema')
        for k in ('noise','charts','pairs'):
            data.setdefault(k,{}).update(local.get(k,{}))
        data['sources']=data.get('sources',[])+local.get('sources',[])
        # Existing custom noise gains were fitted against the legacy model.
        # Preserve that behavior rather than silently invalidating user tuning.
        if local.get('noise'):
            data.pop('noise_shape',None)
            data.pop('fine_chroma',None)
            data.pop('chroma_tail_keep',None)
    for iso,rows in data.get('noise',{}).items():
        if int(iso) not in ISO_VALUES or not isinstance(rows,list): raise ValueError('Invalid calibration ISO')
        for row in rows:
            if not (0<=row['level']<=1 and .1<=row['gain']<=8): raise ValueError('Invalid noise calibration values')
    for iso,values in data.get('noise_shape',{}).items():
        if (int(iso) not in ISO_VALUES or len(values)!=3 or
                not np.isfinite(values).all() or not (.35<=values[0]<=1 and 0<=values[1]<=.4 and .35<=values[2]<=3.5)):
            raise ValueError('Invalid noise shape calibration')
    for iso,value in data.get('fine_chroma',{}).items():
        if int(iso) not in ISO_VALUES or not isinstance(value,(int,float)) or not np.isfinite(value) or not .3<=value<=2.:
            raise ValueError('Invalid fine chroma calibration')
    for iso,value in data.get('chroma_tail_keep',{}).items():
        if int(iso) not in ISO_VALUES or not isinstance(value,(int,float)) or not np.isfinite(value) or not 0<=value<=.24:
            raise ValueError('Invalid chroma tail retention calibration')
    for scene,rows in data.get('charts',{}).items():
        a=np.asarray(rows,dtype=float)
        if scene not in PROFILES or a.shape!=(24,3) or not np.isfinite(a).all() or a.min()<0 or a.max()>255: raise ValueError('Invalid chart calibration')
        if np.any(np.diff(a[18:].mean(axis=1))>=0): raise ValueError('Chart gray row must run white to black')
    for scene,rows in data.get('pairs',{}).items():
        if scene not in PROFILES or not isinstance(rows,list): raise ValueError('Invalid matched patch scene')
        for row in rows:
            for k in ('source_rgb','target_rgb'):
                x=np.asarray(row[k],float)
                if x.shape!=(3,) or not np.isfinite(x).all() or x.min()<0 or x.max()>255: raise ValueError('Invalid matched patch')
    return data


def _lab(x):
    x=np.asarray(x,np.float32)
    return cv2.cvtColor(x.reshape(-1,1,3),cv2.COLOR_RGB2LAB).reshape(x.shape)


def _kernel(x,y):
    # Smooth joint lightness/hue/chroma response, no green-specific masks.
    z=(x[:,None,:]-y[None,:,:])/np.array([35.,29.,29.],np.float32)
    return np.exp(-.5*np.sum(z*z,axis=2))


@lru_cache(maxsize=24)
def unified_lut(n,patches,strength,cast=(0.,0.),pairs=(),tone_weight=1.,natural_guard=False):
    v=np.linspace(0,1,n,dtype=np.float32)
    b,g,r=np.meshgrid(v,v,v,indexing='ij'); x=np.stack([r,g,b],axis=-1)
    ref=_lab(NOMINAL/255); target=_lab(np.asarray(patches,np.float32)/255)
    lab=_lab(x).reshape(-1,3); gray=ref[18:,0][::-1]; dest=target[18:,0][::-1]
    def baseline(z):
        q=z.copy(); q[:,0]=np.interp(z[:,0],np.r_[0,gray,100],np.r_[0,dest,100]); return q
    # Black/white endpoints stabilize extrapolation. Match all three Lab axes, including colored patch brightness.
    anchors=np.vstack([ref,[[0,0,0],[100,0,0]]]).astype(np.float32)
    desired=np.vstack([target,[[0,0,0],[100,0,0]]]).astype(np.float32)
    residual=desired-baseline(anchors)
    coeff=np.linalg.solve(_kernel(anchors,anchors)+np.eye(len(anchors),dtype=np.float32)*.055,residual)
    full=baseline(lab)+_kernel(lab,anchors)@coeff
    guard=_smoothstep(lab[:,0],0,18)*(1-_smoothstep(lab[:,0],96,100))
    full[:,1:]+=np.asarray(cast,np.float32)*guard[:,None]
    # Built-in chart lightness mixes camera response with unknown studio exposure.
    # Keep most source tone for ordinary processed inputs. Matched user profiles
    # can still define their full lightness transformation.
    full[:,0]=lab[:,0]+tone_weight*(full[:,0]-lab[:,0])
    if natural_guard:
        # Outside the chart's sampled gamut, extrapolate hue from the three
        # measured green patches instead of forcing grass toward low chroma.
        # Keep the normal chart fit around its anchors; vivid input greens
        # should not get an additional saturation boost or a desaturation cap.
        hue=np.degrees(np.arctan2(lab[:,2],lab[:,1]))%360
        chroma=np.hypot(lab[:,1],lab[:,2]); light=lab[:,0]
        weight=_smoothstep(hue,88,108)*(1-_smoothstep(hue,145,162))
        weight*=_smoothstep(chroma,42,62)*_smoothstep(light,15,32)*(1-_smoothstep(light,83,96))
        ids=[3,10,13]
        rh=np.degrees(np.arctan2(ref[ids,2],ref[ids,1]))%360
        th=np.degrees(np.arctan2(target[ids,2],target[ids,1]))%360
        shift=(th-rh+180)%360-180
        order=np.argsort(rh)
        dh=np.interp(hue,rh[order],shift[order])
        oldh=np.degrees(np.arctan2(full[:,2],full[:,1]))%360
        newh=oldh+weight*((hue+dh-oldh+180)%360-180)
        oldc=np.hypot(full[:,1],full[:,2])
        newc=oldc+weight*(chroma-oldc)
        full[:,1]=newc*np.cos(np.radians(newh)); full[:,2]=newc*np.sin(np.radians(newh))
    # Optional measured source-camera patches adjust any color, not just foliage.
    if pairs:
        src=_lab(np.asarray([p[0] for p in pairs],np.float32)/255); dst=_lab(np.asarray([p[1] for p in pairs],np.float32)/255)
        base=baseline(src)+_kernel(src,anchors)@coeff
        base[:,1:]+=np.asarray(cast,np.float32)*(_smoothstep(src[:,0],0,18)*(1-_smoothstep(src[:,0],96,100)))[:,None]
        base[:,0]=src[:,0]+tone_weight*(base[:,0]-src[:,0])
        d=dst-base; c=np.linalg.solve(_kernel(src,src)+np.eye(len(src),dtype=np.float32)*.10,d)
        full+=_kernel(lab,src)@c
    amount=strength
    # Exact zero and linear strength in rendered RGB; 2.0 exaggerates rather than saturating at 1.0.
    full[:,0]=np.clip(full[:,0],0,100)
    mapped=cv2.cvtColor(full.reshape(n*n,n,3).astype(np.float32),cv2.COLOR_LAB2RGB).reshape(x.shape)
    return np.clip(x+amount*(mapped-x),0,1).astype(np.float32)


def color_profile(calibration,scene,strength):
    direct=calibration.get('charts',{}).get(scene)
    patches=direct if direct is not None else calibration.get('base_chart',MEASURED.tolist())
    # Only the three labeled shots provide neutral references. The other scene casts
    # are deliberately restrained interpolations, not measured scene transforms.
    cast=(0.,0.)
    if direct is None:
        neutral=calibration.get('neutral_samples',{})
        keys={'Daylight':('W55OUTAP2_SUNLIGHT.jpg',1.),'Overcast':('W55OUTAP2_SUNLIGHT.jpg',.7),
              'Indoor daylight':('W55OUTAP2_SUNLIGHT.jpg',.5),'Tungsten':('W55INTP4_INDOORS.jpg',1.),
              'Flash-like':('W55INFPH_INDOORS-with-FLASH.jpg',1.),'Night':('W55INTP4_INDOORS.jpg',.4),
              'High Sensitivity':('W55INTP4_INDOORS.jpg',.3)}
        key,weight=keys[scene]
        if key in neutral:
            sample=neutral[key]['lab']; chart=_lab(np.asarray(patches,np.float32)/255)[18:]
            # Estimate residual neutral cast at the observed lightness, relative to base chart.
            ab=np.array([np.interp(sample[0],chart[::-1,0],chart[::-1,c]) for c in (1,2)])
            cast=tuple((np.asarray(sample[1:])-ab)*weight)
    pairs=tuple((tuple(p['source_rgb']),tuple(p['target_rgb'])) for p in calibration.get('pairs',{}).get(scene,[]))
    return unified_lut(33,tuple(tuple(row) for row in patches),strength,cast,pairs,1. if direct is not None else .35,direct is None and not pairs)

def process(im,scene='Auto',iso='Auto',strength=1.,texture=1.,nr=1.,optics=2.,fringe=1.5,source_soften=None,source_hdr=None,highlight_glow=.6,exposure=0.,size='7M',quality=94,seed=55,ai=False,gpu=False,preview=False,analysis=None,wide_mode='crop',crop_position=.5,jpeg_reference='',allow_upscale=False,headroom=.9,legacy_sharp=1.,skin_tone=.8,compact_texture=.4,render_cache=None,contrast=DEFAULT_CONTRAST,crop_view=None):
    if not (-2<=contrast<=2 and 0<=headroom<=2 and 0<=legacy_sharp<=2 and 0<=skin_tone<=2 and 0<=compact_texture<=2): raise ValueError('Settings out of range')
    if not (0<=strength<=2 and 0<=texture<=2 and 0<=nr<=2 and 0<=optics<=3 and 0<=fringe<=3 and (source_soften is None or 0<=source_soften<=2) and (source_hdr is None or 0<=source_hdr<=1.5) and 0<=highlight_glow<=2 and -2<=exposure<=2): raise ValueError('Settings out of range')
    size=SIZE_KEYS.get(size,size)
    fullres=im.info.get('w55_fullres_image', im)
    original_size=fullres.size
    final_size,source_box,input_box=input_output_geometry(original_size,size,wide_mode,crop_position,allow_upscale,crop_view)
    if render_cache is not None and (render_cache.get('source') is not fullres or render_cache.get('input_crop')!=input_box):
        render_cache.clear(); render_cache['source']=fullres; render_cache['input_crop']=input_box
    analysis_im=render_cache.get('crop_sensor') if render_cache is not None else None
    if analysis_im is None:
        working,_=cropped_input(im,size,wide_mode,crop_position,crop_view)
        analysis_im=import_sensor(working)
        if render_cache is not None: render_cache['crop_sensor']=analysis_im
    source_report=analysis_im.info.get('w55_source_analysis',{'amount':0.,'edges':0,'halo_edges':0,'skipped':True})
    tone_report=analysis_im.info.get('w55_source_tone',{'hdr_amount':0.,'auto_ev':0.,'skipped':True})
    if source_soften is None: source_soften=max(.4,source_report['amount'])
    if source_hdr is None: source_hdr=0.
    analysis_key=(scene,bool(ai))
    if analysis is None:
        previous=render_cache.get('analysis') if render_cache is not None else None
        if previous is not None and previous[0]==analysis_key:
            analysis=previous[1]
        else:
            analysis=scene_analysis(analysis_im,scene,ai)
            if render_cache is not None:
                render_cache['analysis']=(analysis_key,analysis)
    check_cancelled()
    choice,s,method,confidence=analysis
    iso=auto_iso(choice,s) if str(iso)=='Auto' else int(iso)
    if iso not in ISO_VALUES: raise ValueError('Unsupported ISO')
    sw,sh=analysis_im.size
    sensor_box=source_box
    calibration=load_calibration()
    # Opt-in cache for the GUI's immutable imported image. Never cache across
    # source changes; include all pre-crop settings and current calibration.
    # Keep one checkpoint per stage for this source. Settings are cumulative keys;
    # upstream changes invalidate downstream work without changing filter order.
    key=(choice,iso,strength,texture,nr,optics,fringe,source_soften,source_hdr,
         highlight_glow,exposure,seed,gpu,headroom,legacy_sharp,skin_tone,compact_texture,contrast)
    cached=render_cache.get('rendered') if render_cache is not None else None
    if cached is not None and cached[0]==key and cached[1]==calibration:
        rgb,backend=cached[2:]
    else:
        if render_cache is not None:
            render_cache.pop('rendered',None); render_cache.pop('final',None); render_cache.pop('jpeg',None); render_cache.pop('preview_frame',None); render_cache.pop('decoded_preview',None)
        prep=render_cache.get('prepared') if render_cache is not None else None
        if prep is not None and prep[0]==source_soften:
            rgb=prep[1]
        else:
            if render_cache is not None: render_cache.pop('prepared',None)
            rgb=prepare_source_softened_sensor(analysis_im,source_soften)
            if render_cache is not None: render_cache['prepared']=(source_soften,rgb)
        stages=render_cache.setdefault('stages',{}) if render_cache is not None else {}
        prefix=(source_soften,)
        def checkpoint(name,parameters,compute):
            nonlocal prefix
            check_cancelled()
            prefix=prefix+(parameters,)
            previous=stages.get(name)
            if previous is not None and previous[0]==prefix:
                return previous[1]
            stages.pop(name,None)
            value=compute()
            check_cancelled()
            if render_cache is not None: stages[name]=(prefix,value)
            return value
        def source_tone():
            out=srgb_to_linear(np.clip(linear_to_srgb(rgb),0,1))
            out=source_hdr_rollback(out,source_hdr)
            return midtone_exposure(out,exposure)
        rgb=checkpoint('input_tone',(source_hdr,exposure),source_tone)
        # Daylight ISO 1000 needs less of the empirical extra blue-shadow grain.
        # Other scene modes retain the previous calibrated behavior.
        shadow_blue_scale=.5 if iso==1000 and choice=='Daylight' else 1.
        rgb=checkpoint('capture',(iso,texture,optics,seed,fringe,nr,calibration,highlight_glow,headroom,shadow_blue_scale),
                       lambda:capture_pass(rgb,iso,texture,optics,seed,fringe,nr,0.,calibration,highlight_glow,headroom,shadow_blue_scale))
        rgb=checkpoint('texture',(compact_texture,),lambda:linear_to_srgb(compact_texture_pass(rgb,compact_texture)))
        def color_stage():
            if strength>0:
                lut=color_profile(calibration,choice,strength)
                return apply_lut(rgb,lut,gpu)
            return rgb,'CPU (color bypass)'
        rgb,backend=checkpoint('color',(choice,strength,gpu),color_stage)
        def skin_stage():
            if strength<=0 or skin_tone<=0: return rgb
            full=analysis_im.info.get('w55_fullres_image',analysis_im)
            if FLOAT_KEY in full.info:
                # No rounded analysis proxy in the actual color guard.
                reference=resample_float(encoded_rgb(full),analysis_im.size,(0.,0.,float(full.width),float(full.height)))
            else: reference=np.asarray(analysis_im)
            return skin_tone_pass(rgb,skin_tone*min(1.,strength),source=reference,flash=(choice=='Flash-like'))
        rgb=checkpoint('skin',(skin_tone,),skin_stage)
        check_cancelled()
        rgb=contrast_pass(rgb,round(BASE_CONTRAST+contrast,10))
        check_cancelled()
        rgb=legacy_sharpen_pass(rgb,iso,legacy_sharp)
        if render_cache is not None: render_cache['rendered']=(key,calibration,rgb,backend)
    # Keep one full-resolution final image, independent of display thumbnail
    # and JPEG options. A cache hit skips both the filters and final resampling.
    check_cancelled()
    final_key=(final_size,sensor_box)
    final=render_cache.get('final') if render_cache is not None else None
    if final is not None and final[0]==final_key:
        result=final[1].copy()
    else:
        rgb=resample_float(rgb,final_size,sensor_box)
        result=Image.fromarray(np.uint8(rgb*255+.5),'RGB')
        if render_cache is not None:
            render_cache.pop('jpeg',None); render_cache.pop('preview_frame',None); render_cache.pop('decoded_preview',None); render_cache['final']=(final_key,result.copy())
    if preview: result=photo_thumbnail(result,(1000,1000))
    return result,{'scene':choice,'iso':iso,'analysis':method,'confidence':confidence,'backend':backend,'size':result.size,'output_size':final_size,'sensor_size':(sw,sh),'original_size':original_size,'crop_box':input_box,'crop_size':(input_box[2]-input_box[0],input_box[3]-input_box[1]),'sensor_output_box':sensor_box,'source_analysis':source_report,'source_tone':tone_report,'source_soften':source_soften,'source_hdr':source_hdr,'highlight_glow':highlight_glow,'exposure':exposure,'headroom':headroom,'legacy_sharp':legacy_sharp,'skin_tone':skin_tone,'compact_texture':compact_texture,'contrast':contrast,'allow_upscale':allow_upscale,'pipeline':'original-resolution input crop → input soften → proportional sensor resize → HDR rollback / midtone EV → optics / headroom / highlight spill / noise / NR / texture pooling → color / skin tone → manual contrast → legacy edge enhancement','effective_noise_iso':effective_noise_iso(iso),'calibrated_noise':bool(calibration.get('noise_shape')) and texture>0,'calibrated_color':bool(calibration.get('base_chart') or calibration.get('charts',{}).get(choice)) and strength>0}

PICTURE_QUALITY_REFERENCES = {'Fine': 'bundled-adaptive', 'Standard': 'bundled-adaptive-standard'}

@lru_cache(maxsize=1)
def adaptive_jpeg_profile():
    with (ROOT/'w55_jpeg_profiles.json').open(encoding='utf-8') as f:
        return json.load(f)


def jpeg_detail_sample(im):
    # Sample actual output pixels, not a rescaled thumbnail: resizing hides noise
    # and fine detail. Align patch boundaries with 4:2:2 JPEG MCU dimensions.
    w,h=im.size
    if w*h<=262144 or w<128 or h<128: return im
    nx=min(4,w//128); ny=min(4,h//128)
    sample=Image.new('RGB',(128*nx,128*ny))
    for y in range(ny):
        top=int(round((h-128)*y/max(1,ny-1)/8))*8
        top=min(top,(h-128)//8*8)
        for x in range(nx):
            left=int(round((w-128)*x/max(1,nx-1)/16))*16
            left=min(left,(w-128)//16*16)
            sample.paste(im.crop((left,top,left+128,top+128)),(x*128,y*128))
    return sample


def adaptive_jpeg_settings(im, standard=False):
    profile=adaptive_jpeg_profile(); sample=jpeg_detail_sample(im)
    tables=[p['qtables'] for p in profile['fine_tables']]
    pixels=im.width*im.height
    medians=profile['fine_ratio_median_by_pixels']
    nearest=min(medians,key=lambda n:abs(np.log(max(1,pixels)/int(n))))
    fine_target=medians[nearest]
    def estimate(q):
        buf=io.BytesIO()
        sample.save(buf,format='JPEG',qtables=q,subsampling=1,progressive=False,optimize=False)
        # The sample is used only to estimate content complexity. No full-size
        # retry loop or padding to an exact byte budget is performed.
        return 3*sample.width*sample.height/max(1,buf.tell()-600)
    def choose(candidates,target):
        # Discrete tables, using a sampled soft compression target. Smooth
        # images may exceed it even at the finest table, busy images may not reach it.
        return min(candidates,key=lambda q:abs(np.log(estimate(q)/target)))
    fine=choose(tables,fine_target)
    if not standard: return {'qtables':fine,'subsampling':1}
    stronger=[[[min(255,2*v) for v in table] for table in q] for q in tables]
    # Standard must never choose weaker quantization than the Fine selection.
    # Use the measured bank's shape, not generic JPEG quality percentages.
    candidates=[q for q in stronger if all(a>=b for t,u in zip(q,fine) for a,b in zip(t,u)) and q!=fine]
    chosen=choose(candidates,profile['standard_target_ratio']) if candidates else stronger[-1]
    return {'qtables':chosen,'subsampling':1}


def reference_jpeg_settings(path):
    """Read only quantization tables and sampling; do not copy pixels/EXIF."""
    if str(path) in ('bundled', 'bundled-standard'):
        settings=load_reference().get('jpeg')
        if not settings: raise ValueError('Bundled JPEG profile missing')
        if str(path)=='bundled-standard':
            measured=adaptive_jpeg_profile().get('standard_tables',[])
            if measured:
                return {'qtables':measured[0]['qtables'],'subsampling':1}
            # Compatibility with older profiles lacking a measured Standard table.
            return {'qtables': [[min(255, 2*v) for v in table] for table in settings['qtables']],
                    'subsampling': settings['subsampling']}
        return settings
    with Image.open(path) as ref:
        if ref.format!='JPEG' or ref.mode!='RGB':
            raise ValueError('Reference must be an RGB JPEG from the camera')
        tables=ref.quantization
        sampling=JpegImagePlugin.get_sampling(ref)
        if set(tables)!={0,1} or sampling not in (0,1,2):
            raise ValueError('Unsupported reference JPEG table or sampling layout')
        layers=getattr(ref,'layer',[])
        if len(layers)!=3 or [layer[3] for layer in layers]!=[0,1,1]:
            raise ValueError('Unsupported reference JPEG component table assignment')
        return {'qtables':[tables[0],tables[1]],'subsampling':sampling}


def encode_jpeg(im,quality=94,jpeg_reference='bundled-adaptive'):
    if jpeg_reference in PICTURE_QUALITY_REFERENCES.values():
        settings=adaptive_jpeg_settings(im,jpeg_reference=='bundled-adaptive-standard')
    else:
        settings=reference_jpeg_settings(jpeg_reference) if jpeg_reference else {'quality':int(quality),'subsampling':2}
    exif=Image.Exif()
    exif[0x0131]=APP_NAME
    exif[0x8769]={0x9000:b'0221',0xA001:1,0xA002:int(im.width),0xA003:int(im.height)}
    out=io.BytesIO()
    im.save(out,format='JPEG',icc_profile=SRGB.tobytes(),exif=exif,progressive=False,optimize=False,**settings)
    return out.getvalue()


def cached_output_jpeg(render_cache,quality=94,jpeg_reference='bundled-adaptive'):
    # Only use the private immutable full-resolution image retained by process.
    # Identity changes whenever a new source, filter setting or geometry is rendered.
    image=render_cache['final'][1]
    key=(quality,jpeg_reference)
    previous=render_cache.get('jpeg')
    if previous is None or previous[0] is not image:
        previous=(image,{})
        render_cache['jpeg']=previous
    entries=previous[1]
    if key in entries:
        data=entries.pop(key); entries[key]=data
        return data
    data=encode_jpeg(image,quality,jpeg_reference)
    entries[key]=data
    if len(entries)>2: entries.pop(next(iter(entries)))
    return data


def decode_jpeg_preview(data,full=True):
    with Image.open(io.BytesIO(data)) as jpeg:
        result=jpeg.convert('RGB')
    if not full: result=photo_thumbnail(result,(1000,1000))
    return result


def render_preview_frame(im, opts, render_cache, frame_revision, *, full=True, analysis=None, force=False):
    """Reuse the last completed frame for quality-only changes, without entering process."""
    previous=render_cache.get('preview_frame')
    final=render_cache.get('final')
    if (not force and previous is not None and final is not None
            and previous[0]==frame_revision and previous[1] is im and previous[2] is final[1]):
        meta=previous[3]
    else:
        _,meta=process(im,preview=False,analysis=analysis,render_cache=render_cache,**opts)
        render_cache['preview_frame']=(frame_revision,im,render_cache['final'][1],meta)
    check_cancelled()
    data=cached_output_jpeg(render_cache,opts['quality'],opts['jpeg_reference'])
    # Keep decoded variants separate too; never use a decoded JPEG as encoder input.
    base=render_cache['final'][1]
    variants=render_cache.get('decoded_preview')
    if variants is None or variants[0] is not base:
        variants=(base,{})
        render_cache['decoded_preview']=variants
    entries=variants[1]; key=(opts['quality'],opts['jpeg_reference'],bool(full))
    if key in entries:
        result=entries.pop(key)
    else:
        result=decode_jpeg_preview(data,full)
    entries[key]=result
    if len(entries)>2: entries.pop(next(iter(entries)))
    return result,meta


def save(im,path,quality=94,jpeg_reference='bundled-adaptive',*,jpeg_data=None):
    p=Path(path); p.parent.mkdir(parents=True,exist_ok=True)
    if p.suffix.lower() in ('.jpg','.jpeg'):
        p.write_bytes(jpeg_data if jpeg_data is not None else encode_jpeg(im,quality,jpeg_reference))
    elif p.suffix.lower()=='.png': im.save(p,icc_profile=SRGB.tobytes())
    else: raise ValueError('Choose JPG or PNG output')

def convert(src,dst,**opts):
    if Path(src).resolve()==Path(dst).resolve(): raise ValueError('Cannot overwrite original')
    im=load_sensor(src); result,info=process(im,**opts); save(result,dst,opts.get('quality',94),opts.get('jpeg_reference','bundled-adaptive')); return info


# Installation-local preferences; upscaling is a session-only output choice.
PREFERENCE_KEYS=('p_quality','allow_upscale','size','ai','wide_mode')
PERSISTED_PREFERENCE_KEYS=tuple(k for k in PREFERENCE_KEYS if k!='allow_upscale')

def preferences_path():
    return ROOT/'preferences.json' 

def load_preferences(path):
    try:
        data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):
        return {}
    if not isinstance(data,dict): return {}
    allowed={'p_quality':tuple(PICTURE_QUALITY_REFERENCES),'size':tuple(SIZE_LABELS.values()),'wide_mode':('crop','stretch','preserve')}
    return {k:data[k] for k in PERSISTED_PREFERENCE_KEYS if k in data and
            (data[k] in allowed[k] if k in allowed else type(data[k]) is bool)}

def save_preferences(path,values):
    # Atomic replacement also protects the last valid settings if interrupted.
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
            temp=Path(f.name)
            json.dump({k:values[k] for k in PERSISTED_PREFERENCE_KEYS},f,indent=2)
            f.write('\n')
        os.replace(temp,path)
    finally:
        if temp is not None: temp.unlink(missing_ok=True)


def gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    root=tk.Tk(); root.title(APP_NAME); root.geometry('1250x870'); root.minsize(850,650)
    root.columnconfigure(1,weight=1); root.rowconfigure(0,weight=1)
    sidebar=ttk.Frame(root); sidebar.grid(row=0,column=0,sticky='ns')
    sidebar.rowconfigure(0,weight=1)
    side_canvas=tk.Canvas(sidebar,width=325,highlightthickness=0,borderwidth=0)
    side_scroll=ttk.Scrollbar(sidebar,orient='vertical',command=side_canvas.yview)
    side_canvas.configure(yscrollcommand=side_scroll.set); side_canvas.grid(row=0,column=0,sticky='ns')
    left=ttk.Frame(side_canvas,padding=12); side_id=side_canvas.create_window(0,0,anchor='nw',window=left)
    side_overflow=False
    def update_sidebar(e=None):
        nonlocal side_overflow
        width=side_canvas.winfo_width(); height=side_canvas.winfo_height()
        if width<=1 or height<=1: return
        if int(float(side_canvas.itemcget(side_id,'width')))!=width:
            side_canvas.itemconfigure(side_id,width=width)
        content=left.winfo_reqheight()
        side_overflow=content>height
        # Explicit origin and extent: a fitting panel has exactly one view.
        side_canvas.configure(scrollregion=(0,0,width,max(content,height)))
        if side_overflow:
            if not side_scroll.winfo_manager(): side_scroll.grid(row=0,column=1,sticky='ns')
        else:
            side_canvas.yview_moveto(0)
            if side_scroll.winfo_manager(): side_scroll.grid_remove()
    left.bind('<Configure>',update_sidebar)
    side_canvas.bind('<Configure>',update_sidebar)
    def sidebar_wheel(e):
        w=e.widget
        while w is not None:
            if w is left or w is side_canvas:
                if side_overflow:
                    steps=-1 if getattr(e,'num',0)==4 else 1 if getattr(e,'num',0)==5 else -int(e.delta/120 or (1 if e.delta>0 else -1))
                    side_canvas.yview_scroll(steps*3,'units')
                return 'break'
            w=getattr(w,'master',None)
    for event in ('<MouseWheel>','<Button-4>','<Button-5>'): root.bind(event,sidebar_wheel,add='+')
    def protect_value_wheel(widget):
        # Widget bindings run before Tk's class bindings, which can change
        # combobox/spinbox values before the root sees the wheel event.
        def on_wheel(e):
            sidebar_wheel(e)
            return 'break'
        for event in ('<MouseWheel>','<Button-4>','<Button-5>'):
            widget.bind(event,on_wheel)
        return widget
    right=ttk.Frame(root,padding=(5,3,5,3)); right.grid(row=0,column=1,sticky='nsew'); right.columnconfigure(0,weight=1,uniform='views'); right.columnconfigure(1,weight=1,uniform='views'); right.rowconfigure(2,weight=1)
    ttk.Label(left,text=APP_NAME,font=('Segoe UI',18,'bold')).pack(anchor='w')
    ttk.Label(left,text='Full-frame 7M processing • local',wraplength=280).pack(anchor='w',pady=(0,8))
    paths=[]; source=None; render_cache={}; busy=False; generation=0; events=queue.Queue()
    # One worker at a time keeps CLIP and large sensor arrays from running in
    # parallel. A replacement import cancels the old job at safe checkpoints.
    work_queue=queue.Queue(); job_cancel=threading.Event()
    def work_loop():
        while True:
            token,job=work_queue.get()
            _cancel_context.event=token
            try:
                check_cancelled(); job()
            except ImportCancelled:
                pass
            finally:
                _cancel_context.event=None
                del job,token
    threading.Thread(target=work_loop,daemon=True).start()
    def submit_job(job):
        work_queue.put((job_cancel,job))

    match_preview_size=tk.BooleanVar(value=True)
    allow_upscale=tk.BooleanVar(value=False)
    pending_preview=False; pending_auto=False; refresh_job=None; suppress_refresh=False; settings_revision=0; frame_revision=0
    auto_running=False; auto_base=None
    compare_mode=tk.StringVar(value='Side by side'); shown=1; drag_moved=False; last_auto_analysis=None
    fname=tk.StringVar(value='No photo selected'); status=tk.StringVar(value='Open a photo to begin.'); info=tk.StringVar(value='')
    try: backend_state=json.loads((ROOT/'ai_status.json').read_text(encoding='utf-8'))
    except Exception: backend_state={}
    if not isinstance(backend_state,dict): backend_state={}
    # A failed launcher setup overrides even a stale successful diagnostic.
    if os.environ.get('W55_AI_SETUP_FAILED')=='1':
        backend_state={**backend_state,'ai_ok':False,'ai_error':'Optional AI setup failed; see AI_Setup.log.'}
    ai_available=backend_state.get('ai_ok') is True
    vars={'scene':tk.StringVar(value='Auto'),'iso':tk.StringVar(value='Auto'),'strength':tk.DoubleVar(value=1.),'texture':tk.DoubleVar(value=1.),'nr':tk.DoubleVar(value=1.),'optics':tk.DoubleVar(value=2.),'fringe':tk.DoubleVar(value=1.5),'source_soften':tk.DoubleVar(value=0.),'source_hdr':tk.DoubleVar(value=0.),'highlight_glow':tk.DoubleVar(value=0.6),'exposure':tk.DoubleVar(value=0.),'headroom':tk.DoubleVar(value=0.9),'contrast':tk.DoubleVar(value=DEFAULT_CONTRAST),'legacy_sharp':tk.DoubleVar(value=1.),'skin_tone':tk.DoubleVar(value=.8),'compact_texture':tk.DoubleVar(value=.4),'size':tk.StringVar(value=SIZE_LABELS['7M']),'p_quality':tk.StringVar(value='Fine'),'ai':tk.BooleanVar(value=ai_available),'gpu':tk.BooleanVar(value=False),'wide_mode':tk.StringVar(value='preserve'),'crop_position':tk.DoubleVar(value=.5),'crop_view':tk.StringVar(value='[0.5, 0.5, 1.0]'),'allow_upscale':allow_upscale}
    preference_vars={k:vars[k] for k in PREFERENCE_KEYS}
    pref_path=preferences_path()
    saved_preferences=load_preferences(pref_path)
    # Keep the user's requested AI preference across temporary setup failures.
    requested_ai=saved_preferences.get('ai',True)
    for k,value in saved_preferences.items():
        if k!='ai' or ai_available: preference_vars[k].set(value)
    photo_defaults={k:v.get() for k,v in vars.items() if k not in preference_vars and k!='crop_view'}
    def preference_values():
        return {k:v.get() for k,v in preference_vars.items()}
    preference_warning=False
    def persist_preferences(*args):
        nonlocal preference_warning
        try:
            values=preference_values()
            if not ai_available: values['ai']=requested_ai
            save_preferences(pref_path,values)
            preference_warning=False
        except OSError as exc:
            if not preference_warning:
                preference_warning=True
                messagebox.showwarning('Preferences not saved',str(exc))
    for k in PERSISTED_PREFERENCE_KEYS: preference_vars[k].trace_add('write',persist_preferences)
    # Create the portable config on first launch, omitting session-only upscaling.
    persist_preferences()
    open_button=ttk.Button(left,text='Open photo(s)…',command=lambda:pick()); open_button.pack(fill='x')
    file_label=ttk.Label(left,textvariable=fname,anchor='w',justify='left',wraplength=295)
    file_label.pack(fill='x',pady=(2,6))
    def fit_file_label(e):
        width=max(1,e.width-4)
        if int(file_label.cget('wraplength'))!=width:
            file_label.configure(wraplength=width)
    file_label.bind('<Configure>',fit_file_label)
    def combo(label,key,values):
        f=ttk.Frame(left); f.pack(fill='x',pady=3); ttk.Label(f,text=label).pack(side='left'); control=ttk.Combobox(f,textvariable=vars[key],values=values,state='readonly',width=17); control.pack(side='right'); protect_value_wheel(control)
        if key=='scene':
            control.bind('<<ComboboxSelected>>',lambda e:vars['iso'].set('Auto') if vars['scene'].get()=='High Sensitivity' else None)
    ai_control=ttk.Checkbutton(left,text='AI scene detection (recommended)',variable=vars['ai'])
    ai_control.pack(anchor='w')
    if not ai_available: ai_control.state(['disabled'])
    ttk.Label(left,text='Always verify the selected Scene and ISO.',foreground='#555555').pack(anchor='w',pady=(0,4))
    ttk.Button(left,text='Analyze & apply auto settings',command=lambda:start_preview(auto=True)).pack(fill='x',pady=(0,5))
    combo('Scene','scene',['Auto',*PROFILES]); combo('ISO','iso',['Auto',*ISO_VALUES])
    combo('P.Quality','p_quality',tuple(PICTURE_QUALITY_REFERENCES))
    ttk.Label(left,text='Output size').pack(anchor='w',pady=(5,0))
    protect_value_wheel(ttk.Combobox(left,textvariable=vars['size'],values=list(SIZE_LABELS.values()),state='readonly',width=25)).pack(fill='x')
    size_info=tk.StringVar(value='Orientation is automatic.')
    ttk.Label(left,textvariable=size_info,foreground='#555555').pack(anchor='w',pady=(1,3))
    ttk.Checkbutton(left,text='Allow upscaling',variable=allow_upscale).pack(anchor='w')
    framing_labels={'crop':'Crop','stretch':'Stretch','preserve':'Preserve aspect ratio'}
    ttk.Label(left,text='Output framing').pack(anchor='w',pady=(3,0))
    framing_choice=tk.StringVar(value=framing_labels[vars['wide_mode'].get()])
    framing_combo=ttk.Combobox(left,textvariable=framing_choice,values=list(framing_labels.values()),state='readonly',width=25)
    protect_value_wheel(framing_combo).pack(fill='x')
    def select_framing(*args):
        mode=next(k for k,v in framing_labels.items() if v==framing_choice.get())
        if vars['wide_mode'].get()!=mode: vars['wide_mode'].set(mode)
    framing_choice.trace_add('write',select_framing)
    def sync_framing(*args):
        label=framing_labels[vars['wide_mode'].get()]
        if framing_choice.get()!=label: framing_choice.set(label)
    vars['wide_mode'].trace_add('write',sync_framing)
    wide_button=ttk.Button(left,text='Adjust crop…',command=lambda:configure_wide())
    wide_button.pack(fill='x',pady=2)
    def describe_size(*args):
        wide_button.configure(state='normal' if source is not None and not busy and vars['wide_mode'].get()=='crop' and not auto_running else 'disabled')
        if source is None:
            size_info.set('Orientation is automatic.'); return
        original_size=tuple(source.info.get('w55_original_size', source.size))
        try:
            mode=SIZE_KEYS.get(vars['size'].get(),vars['size'].get())
            framing=vars['wide_mode'].get()
            upscale=bool(allow_upscale.get())
            (w,h),_,box=input_output_geometry(original_size,mode,framing,vars['crop_position'].get(),upscale,json.loads(vars['crop_view'].get()))
        except (ValueError,tk.TclError):
            size_info.set('Invalid output settings.'); return
        size_info.set(f'{w} × {h} • {w*h/1e6:.2f} MP')
    for key in ('size','wide_mode','crop_position','crop_view','allow_upscale'): vars[key].trace_add('write',describe_size)
    def configure_wide():
        if busy or source is None or auto_running: return False
        dlg=tk.Toplevel(root); dlg.title('Adjust input crop'); dlg.transient(root); dlg.grab_set()
        frame=ttk.Frame(dlg,padding=14); frame.pack(fill='both',expand=True)
        output_mode=SIZE_KEYS[vars['size'].get()]
        full=source.info.get('w55_fullres_image',source)
        view=list(json.loads(vars['crop_view'].get())); accepted=[False]
        ttk.Label(frame,text='Adjust input crop — '+output_mode,font=('Segoe UI',14,'bold')).pack(anchor='w')
        ttk.Label(frame,text='Scroll to zoom in/out. Drag to move the crop. Aspect ratio is locked.',wraplength=680).pack(anchor='w',pady=(3,8))
        width=min(760,max(300,root.winfo_screenwidth()-100)); height=min(540,max(230,root.winfo_screenheight()-250))
        canvas=tk.Canvas(frame,width=width,height=height,bg='#202124',highlightthickness=0,cursor='fleur'); canvas.pack(fill='both',expand=True,pady=8)
        note=tk.StringVar(); ttk.Label(frame,textvariable=note).pack(anchor='w',pady=6)
        buttons=ttk.Frame(frame); buttons.pack(fill='x',pady=(5,0))
        state={'drag':None,'transform':None,'picture':None,'thumb':None,'bounds':None}
        def box(): return input_crop_box(full.size,output_mode,'crop',crop_view=view)
        def render(*args):
            w=max(1,canvas.winfo_width()); h=max(1,canvas.winfo_height())
            if w<=1 or h<=1: w,h=width,height
            bounds=(max(1,w-10),max(1,h-10))
            if bounds!=state['bounds']:
                state['thumb']=photo_thumbnail(full,bounds); state['picture']=ImageTk.PhotoImage(state['thumb']); state['bounds']=bounds
            thumb=state['thumb']; x=(w-thumb.width)/2; y=(h-thumb.height)/2
            sx=thumb.width/full.width; sy=thumb.height/full.height
            state['transform']=(x,y,sx,sy)
            canvas.delete('all'); canvas.create_image(x,y,anchor='nw',image=state['picture'])
            l,t,r,b=box(); bx0=x+l*sx; by0=y+t*sy; bx1=x+r*sx; by1=y+b*sy
            for rect in ((x,y,x+thumb.width,by0),(x,by1,x+thumb.width,y+thumb.height),(x,by0,bx0,by1),(bx1,by0,x+thumb.width,by1)):
                if rect[2]>rect[0] and rect[3]>rect[1]: canvas.create_rectangle(*rect,fill='black',stipple='gray50',outline='')
            canvas.create_rectangle(bx0,by0,bx1,by1,outline='white',width=2)
            note.set(f'{r-l} × {b-t} input pixels  •  {view[2]:.2f}× crop zoom')
        def zoom(event):
            direction=1 if getattr(event,'num',0)==4 or getattr(event,'delta',0)>0 else -1
            x,y,sx,sy=state['transform']; l,t,r,b=box()
            px=np.clip((event.x-x)/sx,l,r); py=np.clip((event.y-y)/sy,t,b)
            fx=(px-l)/max(1,r-l); fy=(py-t)/max(1,b-t)
            new=float(np.clip(view[2]*1.12**direction,1,16))
            if new!=view[2]:
                view[2]=new; nl,nt,nr,nb=box()
                view[0]=float(np.clip((px+(.5-fx)*(nr-nl))/full.width,0,1))
                view[1]=float(np.clip((py+(.5-fy)*(nb-nt))/full.height,0,1))
                render()
            return 'break'
        def press(event):
            x,y,sx,sy=state['transform']; l,t,r,b=box()
            state['drag']=(event.x,event.y,(l+r)/2,(t+b)/2)
        def drag(event):
            if state['drag'] is None: return
            ex,ey,cx,cy=state['drag']; x,y,sx,sy=state['transform']
            view[0]=float(np.clip((cx+(event.x-ex)/sx)/full.width,0,1))
            view[1]=float(np.clip((cy+(event.y-ey)/sy)/full.height,0,1)); render()
        def reset(): view[:]=[.5,.5,1.]; render()
        def accept():
            vars['crop_view'].set(json.dumps(view)); accepted[0]=True; dlg.destroy()
        ttk.Button(buttons,text='Reset crop',command=reset).pack(side='left')
        ttk.Button(buttons,text='Cancel',command=dlg.destroy).pack(side='right')
        ttk.Button(buttons,text='Use crop',command=accept).pack(side='right',padx=6)
        canvas.bind('<Configure>',render)
        for binding in ('<MouseWheel>','<Button-4>','<Button-5>'): canvas.bind(binding,zoom)
        canvas.bind('<ButtonPress-1>',press); canvas.bind('<B1-Motion>',drag)
        canvas.bind('<ButtonRelease-1>',lambda e:state.update(drag=None))
        dlg.bind('<Escape>',lambda e:dlg.destroy()); dlg.protocol('WM_DELETE_WINDOW',dlg.destroy)
        render(); root.wait_window(dlg); return accepted[0]
    describe_size()
    ranges=[('strength','Color strength',0,2),('texture','Noise / texture',0,2),('nr','W55 NR / smearing',0,2),('source_soften','Input de-sharpen',0,2),('source_hdr','HDR rollback',0,1.5),('highlight_glow','Highlight bloom',0,2),('compact_texture','Compact texture',0,2),('skin_tone','Skin tone protection',0,2),('optics','Corner softness',0,3),('fringe','Edge fringing / CA',0,3),('exposure','Midtone EV',-2,2),('contrast','Contrast',-2,2),('headroom','Dynamic range loss',0,2),('legacy_sharp','Legacy sharpening',0,2)]
    for key,label,lo,hi in ranges:
        f=ttk.Frame(left); f.pack(fill='x',pady=2)
        ttk.Label(f,text=label).pack(side='left')
        entry=ttk.Spinbox(f,from_=lo,to=hi,increment=.1,format='%.1f',textvariable=vars[key],width=5)
        protect_value_wheel(entry).pack(side='right')
        protect_value_wheel(tk.Scale(f,from_=lo,to=hi,resolution=.1,orient='horizontal',variable=vars[key],showvalue=False,length=100,highlightthickness=0,borderwidth=0)).pack(side='right',padx=4)
    ttk.Label(left,text='Profile: measured W55 chart + ISO 100; other ISO estimated',wraplength=275).pack(anchor='w')
    save_button=ttk.Button(left,text='Save converted photo(s)…',command=lambda:start_save(),state='disabled'); save_button.pack(fill='x',pady=4)
    # Status is outside the scrollable sidebar; all long diagnostics are on demand.
    footer=ttk.Frame(root,relief='sunken',padding=(6,1)); footer.grid(row=1,column=0,columnspan=2,sticky='ew')
    footer.columnconfigure(0,weight=1)
    state_label=ttk.Label(footer,textvariable=status,anchor='w',width=1); state_label.grid(row=0,column=0,sticky='ew')
    def backend_details():
        details=json.dumps(backend_state,indent=2) if backend_state else 'No startup diagnostic yet. Launch using Start_W55_Studio.bat.'
        quality=vars['p_quality'].get()
        picture_details='P.Quality: '+quality
        messagebox.showinfo('Render / setup details',status.get()+'\n\n'+info.get()+'\n\n'+picture_details+'\n\n'+details+'\n\nLog: '+str(ROOT/'AI_Setup.log'))
    backend_short=tk.StringVar()
    ttk.Label(footer,textvariable=backend_short,width=25,anchor='e').grid(row=0,column=1,sticky='e',padx=5)
    ttk.Button(footer,text='Details',command=backend_details).grid(row=0,column=2,sticky='e')
    def display_backends():
        def state(key,var): return ('on' if var.get() else 'off') if backend_state.get(key+'_ok',False) else 'not ready'
        backend_short.set('AI: '+state('ai',vars['ai'])+' | CPU')
    vars['ai'].trace_add('write',lambda *args:display_backends()); vars['gpu'].trace_add('write',lambda *args:display_backends()); display_backends()
    footer.update_idletasks(); footer.configure(height=footer.winfo_reqheight()); footer.grid_propagate(False)
    original_title=ttk.Label(right,text='Original image',font=('Segoe UI',10,'bold'),width=1); original_title.grid(row=0,column=0,sticky='ew')
    converted_title=ttk.Label(right,text='JPEG preview',font=('Segoe UI',10,'bold'),width=1); converted_title.grid(row=0,column=1,sticky='ew')
    toolbar=ttk.Frame(right); toolbar.grid(row=1,column=0,columnspan=2,sticky='ew',pady=(0,2))
    zoom_label=tk.StringVar(value='Fit')
    zoom_tools=ttk.Frame(toolbar); zoom_tools.grid(row=0,column=0,sticky='w')
    ttk.Button(zoom_tools,text='Fit',width=5,command=lambda:reset_zoom()).pack(side='left',padx=(0,3))
    ttk.Button(zoom_tools,text='100%',width=6,command=lambda:actual_size()).pack(side='left',padx=3)
    ttk.Label(zoom_tools,textvariable=zoom_label,width=12).pack(side='left',padx=4)
    protect_value_wheel(ttk.Combobox(zoom_tools,textvariable=compare_mode,values=['Side by side','Click to switch'],state='readonly',width=15)).pack(side='left',padx=3)
    match_preview_control=ttk.Checkbutton(toolbar,text='Match original preview size',variable=match_preview_size)
    match_preview_control.grid(row=0,column=1,sticky='w',padx=(6,0))
    toolbar.update_idletasks(); toolbar.configure(height=toolbar.winfo_reqheight()); toolbar.grid_propagate(False)
    def fit_preview_toolbar(event=None):
        # At minimum window size, keep the full checkbox visible on a second
        # toolbar row instead of clipping it or forcing the window wider.
        first=zoom_tools.winfo_reqwidth(); second=match_preview_control.winfo_reqwidth()
        narrow=toolbar.winfo_width()<first+second+6
        row=1 if narrow else 0
        if int(match_preview_control.grid_info()['row'])!=row:
            match_preview_control.grid_configure(row=row,column=0 if narrow else 1,padx=(0,0) if narrow else (6,0))
        a,b=zoom_tools.winfo_reqheight(),match_preview_control.winfo_reqheight()
        height=a+b if narrow else max(a,b)
        if int(toolbar.cget('height'))!=height: toolbar.configure(height=height)
    toolbar.bind('<Configure>',fit_preview_toolbar)
    canvases=[tk.Canvas(right,bg='#202124',highlightthickness=0),tk.Canvas(right,bg='#202124',highlightthickness=0)]
    for j,c in enumerate(canvases): c.grid(row=2,column=j,sticky='nsew',padx=2)
    view=[None,None]
    before_cropped=False
    preview_stretched=False
    def before_title():
        return 'Original image (cropped)' if before_cropped else 'Original image'
    # Keep one persistent image item per canvas. Replacing the item under a
    # stationary pointer can disturb Tk canvas mouse tracking on some platforms.
    preview_items=[c.create_image(0,0,anchor='nw',state='hidden') for c in canvases]
    photos=[None,None]
    zoom=1.; center=[.5,.5]; drag=None; redraw_job=None; last_click=None
    def displayed(j):
        return view[shown] if compare_mode.get()=='Click to switch' and j==0 and view[shown] is not None else view[j]
    def metrics(j, im=None):
        c=canvases[j]; im=displayed(j) if im is None else im
        if im is None: return None
        cw,ch=max(1,c.winfo_width()),max(1,c.winfo_height())
        w,h=im.size
        # Fit the original once, then fit either image into that same display
        # rectangle. Low-resolution exports fill it too, without stretching
        # different aspect ratios or changing the encoded/output pixels.
        if compare_mode.get()=='Side by side':
            available_w=min(max(1,canvas.winfo_width()-8) for canvas in canvases)
            available_h=min(max(1,canvas.winfo_height()-8) for canvas in canvases)
        else:
            available_w=max(1,cw-8); available_h=max(1,ch-8)
        reference=view[0] if view[0] is not None else im
        rw,rh=reference.size
        if not preview_stretched and (compare_mode.get()=='Click to switch' or match_preview_size.get()):
            # Match the crop in screen coordinates, even if integer output
            # dimensions differ slightly in aspect ratio.
            ow,oh=(view[1] if view[1] is not None else reference).size
            footprint=min(available_w/ow,available_h/oh,rw/ow,rh/oh)
            fit=ow*footprint/w; fit_y=oh*footprint/h
        elif match_preview_size.get():
            # Stretch comparisons keep the true aspect ratio of each image,
            # as in r18, so the shape change remains visible around the focus.
            ref_fit=min(1.,available_w/rw,available_h/rh)
            fit=min(rw*ref_fit/w,rh*ref_fit/h); fit_y=fit
        else:
            # Native-pixel comparison remains available.
            sizes=[photo.size for photo in view if photo is not None] or [im.size]
            fit=min(1.,available_w/max(a for a,b in sizes),available_h/max(b for a,b in sizes))
            fit_y=fit
        return cw,ch,w,h,fit,fit*zoom,fit_y,fit_y*zoom
    def zoom_reference():
        # 100% and the percentage label always refer to the displayed JPEG
        # pixels, even when clicking to switch back to the original.
        j=0 if compare_mode.get()=='Click to switch' else (1 if view[1] is not None else 0)
        im=view[1] if view[1] is not None else view[0]
        return j,metrics(j,im)
    def clamp_center(j):
        m=metrics(j)
        if m is None: return
        cw,ch,w,h,fit,scale,fit_y,scale_y=m
        for k,span in enumerate((cw/(w*scale),ch/(h*scale_y))):
            margin=min(.5,span/2)
            center[k]=max(margin,min(1-margin,center[k]))
    def redraw(event=None):
        nonlocal redraw_job
        if redraw_job is not None:
            root.after_cancel(redraw_job); redraw_job=None
        if compare_mode.get()=='Click to switch' and not preview_stretched: clamp_center(0)
        for j,c in enumerate(canvases):
            item=preview_items[j]
            m=None if j==1 and compare_mode.get()=='Click to switch' else metrics(j)
            if m is None:
                c.itemconfigure(item,state='hidden',image=''); photos[j]=None
                continue
            cw,ch,w,h,fit,scale,fit_y,scale_y=m; im=displayed(j)
            # Render only the visible area, so deep zoom never allocates a huge image.
            # Round screen geometry, not source pixels: identical footprints
            # must not differ by a screen pixel due to floating-point rounding.
            dw,dh=round(w*scale,9),round(h*scale_y,9)
            ox=round(cw/2-center[0]*dw,9); oy=round(ch/2-center[1]*dh,9)
            x0=max(0,int(np.ceil(ox))); y0=max(0,int(np.ceil(oy)))
            x1=min(cw,int(np.floor(round(ox+dw,9)))); y1=min(ch,int(np.floor(round(oy+dh,9))))
            if x1<=x0 or y1<=y0:
                c.itemconfigure(item,state='hidden',image=''); photos[j]=None
                continue
            bounds=(max(0,(x0-ox)/scale),max(0,(y0-oy)/scale_y),min(w,(x1-ox)/scale),min(h,(y1-oy)/scale_y))
            tile=resize_preview(im,(x1-x0,y1-y0),bounds)
            photo=ImageTk.PhotoImage(tile)
            c.coords(item,x0,y0); c.itemconfigure(item,image=photo,state='normal'); photos[j]=photo
            c.configure(cursor='fleur' if zoom>1.001 else '')
        _,m=zoom_reference()
        zoom_label.set(('Fit · ' if abs(zoom-1.)<.001 else '')+f'{m[5]*100:.0f}%' if m else 'Fit')
    def schedule_redraw(event=None):
        nonlocal redraw_job
        if redraw_job is None: redraw_job=root.after(15,redraw)
    def reset_zoom():
        nonlocal zoom
        zoom=1.; center[:]=[.5,.5]; redraw()
    def actual_size():
        nonlocal zoom
        j,m=zoom_reference()
        if m is None: return
        zoom=1/m[4]; clamp_center(j); redraw()
    def wheel(event,j):
        nonlocal zoom
        m=metrics(j)
        if m is None: return 'break'
        cw,ch,w,h,fit,scale,fit_y,scale_y=m
        button=getattr(event,'num',None)
        delta=getattr(event,'delta',0) or 0
        steps=1 if button==4 else -1 if button==5 else (delta/120 if abs(delta)>=120 else (1 if delta>0 else -1 if delta<0 else 0))
        _,reference=zoom_reference(); ref_fit=reference[4] if reference else fit
        new=max(min(1.,1./ref_fit),min(max(32.,2/ref_fit),zoom*1.25**max(-6,min(6,steps))))
        if new==zoom: return 'break'
        # Keep the pixel beneath the pointer in the same position while zooming.
        dx=event.x-cw/2; dy=event.y-ch/2
        center[0]+=dx/w*(1/scale-1/(fit*new)); center[1]+=dy/h*(1/scale_y-1/(fit_y*new))
        zoom=new; clamp_center(j); schedule_redraw(); return 'break'
    def begin_drag(event,j):
        nonlocal drag,drag_moved
        # All presses, including the second/third press at the same spot,
        # use this single binding. No Tk double-click binding competes with it.
        drag=(j,event.x,event.y); drag_moved=False
        return 'break'
    def move_drag(event,j):
        nonlocal drag,drag_moved
        if drag is None or drag[0]!=j: return 'break'
        if abs(event.x-drag[1])+abs(event.y-drag[2])>=3: drag_moved=True
        if not drag_moved: return 'break'
        m=metrics(j)
        if m is None or zoom<=1: return 'break'
        cw,ch,w,h,fit,scale,fit_y,scale_y=m
        center[0]-=(event.x-drag[1])/(w*scale); center[1]-=(event.y-drag[2])/(h*scale_y)
        drag=(j,event.x,event.y); clamp_center(j); schedule_redraw()
        return 'break'
    def end_drag(event,j):
        nonlocal drag,drag_moved,shown,last_click
        pressed=drag
        moved=drag_moved
        # Finish the gesture before redrawing or changing the display.
        drag=None; drag_moved=False
        if pressed is None or pressed[0]!=j or moved or abs(event.x-pressed[1])+abs(event.y-pressed[2])>=3:
            last_click=None
            return 'break'
        if compare_mode.get()=='Click to switch':
            last_click=None
            if view[1] is not None:
                shown=1-shown
                original_title.configure(text='Converted · click for before' if shown else before_title()+' · click for converted')
                redraw()
        else:
            # Retain the side-by-side double-click Fit shortcut without
            # consuming any presses in click-to-switch mode.
            previous=last_click; last_click=(j,event.x,event.y,event.time)
            if previous is not None and previous[0]==j and 0<=event.time-previous[3]<=500 and abs(event.x-previous[1])+abs(event.y-previous[2])<=4:
                last_click=None; reset_zoom()
        return 'break'
    def update_match_control():
        if compare_mode.get()=='Click to switch' and not preview_stretched:
            match_preview_control.configure(text='Matched preview size (required)')
            match_preview_control.state(['selected','disabled'])
        else:
            match_preview_control.configure(text='Match original preview size')
            match_preview_control.state(['!disabled','selected' if match_preview_size.get() else '!selected'])
    def change_comparison(*args):
        nonlocal shown,drag,drag_moved,last_click
        shown=1; drag=None; drag_moved=False; last_click=None
        if compare_mode.get()=='Click to switch':
            canvases[1].grid_remove(); converted_title.grid_remove(); canvases[0].grid_configure(columnspan=2)
            original_title.configure(text='Converted · click for before')
        else:
            canvases[0].grid_configure(columnspan=1); canvases[1].grid(); converted_title.grid(); original_title.configure(text=before_title())
        update_match_control()
        root.after_idle(schedule_redraw)
    compare_mode.trace_add('write',change_comparison)
    # Display preference only: don't invalidate the filtered frame or JPEG.
    match_preview_size.trace_add('write',lambda *args:reset_zoom())
    for j,c in enumerate(canvases):
        c.bind('<Configure>',schedule_redraw)
        for binding in ('<MouseWheel>','<Button-4>','<Button-5>'):
            c.bind(binding,lambda e,j=j:wheel(e,j))
        c.bind('<ButtonPress-1>',lambda e,j=j:begin_drag(e,j))
        c.bind('<B1-Motion>',lambda e,j=j:move_drag(e,j))
        c.bind('<ButtonRelease-1>',lambda e,j=j:end_drag(e,j))
    def options(values=None):
        opts={k:v.get() for k,v in vars.items()} if values is None else values.copy()
        opts['size']=SIZE_KEYS[opts['size']]
        opts['crop_view']=json.loads(opts.get('crop_view',vars['crop_view'].get()))
        opts['jpeg_reference']=PICTURE_QUALITY_REFERENCES[opts.pop('p_quality')]; opts['quality']=94
        for k,_,lo,hi in ranges:
            opts[k]=tenth(opts[k],lo,hi)
        return opts
    preference_control_vars={str(v) for v in preference_vars.values()} | {str(framing_choice)}
    def photo_controls(parent):
        for child in parent.winfo_children():
            if child not in (open_button,save_button,wide_button) and isinstance(child,(ttk.Combobox,ttk.Spinbox,ttk.Checkbutton,ttk.Button,tk.Scale)):
                variable=str(child.cget('textvariable')) if 'textvariable' in child.keys() else ''
                binding=str(child.cget('variable')) if 'variable' in child.keys() else ''
                if variable not in preference_control_vars and binding not in preference_control_vars:
                    yield child
            yield from photo_controls(child)
    auto_controls=(*photo_controls(left),match_preview_control)
    controls_locked=False
    def lock_photo_controls(active):
        nonlocal controls_locked,suppress_refresh
        if controls_locked==active: return
        controls_locked=active
        previous_suppression=suppress_refresh
        suppress_refresh=True
        try:
            if active and root.focus_get() in auto_controls: root.focus_set()
            for control in auto_controls:
                if isinstance(control,tk.Scale): control.configure(state='disabled' if active else 'normal')
                else: control.state(['disabled'] if active else ['!disabled'])
        finally:
            suppress_refresh=previous_suppression
    def set_auto_controls(active):
        """Lock the photo controls until the Auto preview has been displayed."""
        nonlocal auto_running
        auto_running=active
        lock_photo_controls(active)
        # Open photo(s) must remain available during analysis and rendering.
        open_button.configure(state='normal')
    def reset_photo_settings(adjustments=None):
        """Publish per-photo defaults plus automatic estimates; keep preferences."""
        nonlocal suppress_refresh
        values={**photo_defaults,**{k:v for k,v in (adjustments or {}).items() if k in photo_defaults}}
        suppress_refresh=True
        try:
            for k,value in values.items():
                # Also repair an incomplete/invalid numeric entry on reset.
                try: unchanged=vars[k].get()==value
                except (tk.TclError,ValueError): unchanged=False
                if not unchanged: vars[k].set(value)
        finally:
            suppress_refresh=False
        describe_size()
    def pick():
        names=filedialog.askopenfilenames(filetypes=[('Photos',' '.join('*'+x for x in PHOTO_EXTENSIONS)),('All files','*.*')])
        if names: accept_files(names)
    def accept_files(names):
        nonlocal paths,source,shown,last_auto_analysis,refresh_job,pending_preview,pending_auto,before_cropped,preview_stretched
        nonlocal busy,generation,auto_base,render_cache,job_cancel,settings_revision,frame_revision
        names=tuple(str(n) for n in names)
        if not names: return
        if not all(Path(n).is_file() for n in names):
            messagebox.showerror('Cannot open photo','Choose photo files, not folders.'); return
        # Invalidate every prior result before scheduling the replacement.
        job_cancel.set(); job_cancel=threading.Event(); generation+=1; tag=generation
        if refresh_job is not None: root.after_cancel(refresh_job); refresh_job=None
        pending_preview=False; pending_auto=False; auto_base=None; last_auto_analysis=None
        settings_revision+=1; frame_revision+=1
        render_cache={}; paths=list(names); source=None; shown=1; busy=True
        vars['crop_view'].set('[0.5, 0.5, 1.0]')
        set_auto_controls(True); save_button.configure(state='disabled')
        fname.set(Path(names[0]).name if len(names)==1 else f'{len(names)} photos • preview first')
        view[0]=None; view[1]=None; before_cropped=False; preview_stretched=False; update_match_control(); info.set(''); status.set('Opening photo…'); describe_size(); reset_zoom()
        def load_worker():
            try:
                incoming=load_rgb(names[0]); check_cancelled()
                dims=incoming.size; sensor=import_sensor(incoming,scan=False); check_cancelled()
                events.put(('loaded',tag,sensor,dims))
            except Exception as exc: events.put(('error',tag,str(exc)))
        submit_job(load_worker)
    def on_drop(event):
        # Tcl lists preserve spaces, Unicode and multi-file drops.
        try: names=root.tk.splitlist(event.data)
        except tk.TclError: return 'refuse_drop'
        if not names or not all(Path(n).is_file() and Path(n).suffix.lower() in PHOTO_EXTENSIONS for n in names):
            return 'refuse_drop'
        # Don't perform work inside the native drag-and-drop callback.
        root.after_idle(lambda:accept_files(names))
        return 'copy'
    try:
        from tkinterdnd2 import TkinterDnD, DND_FILES
        TkinterDnD.require(root)
        for target in (side_canvas,left,right,*canvases,open_button):
            target.drop_target_register(DND_FILES)
            target.dnd_bind('<<Drop>>',on_drop)
    except Exception as exc:
        # A missing optional native TkDND library must not block startup.
        warnings.warn(f'Drag and drop unavailable: {exc}')
    def current_crop_key():
        if source is None: return None
        original=source.info.get('w55_fullres_image',source)
        return input_crop_box(original.size,SIZE_KEYS[vars['size'].get()],vars['wide_mode'].get(),vars['crop_position'].get(),json.loads(vars['crop_view'].get()))
    def start_preview(auto=False, continuation=False):
        nonlocal busy,generation,last_auto_analysis,pending_preview,pending_auto,refresh_job,settings_revision,frame_revision,auto_base
        if source is None:
            if auto: reset_photo_settings()
            return
        if auto and not continuation:
            # A new explicit request replaces the old transaction.
            auto_base=None
            set_auto_controls(True)
            settings_revision+=1; frame_revision+=1
            last_auto_analysis=None
        if busy:
            if auto:
                pending_auto=True; pending_preview=False
                if refresh_job is not None: root.after_cancel(refresh_job); refresh_job=None
                save_button.configure(state='disabled'); status.set('Auto settings queued…')
            elif not auto_running: pending_preview=True
            return
        if auto:
            pending_auto=False
            if auto_base is not None and (auto_base[2]!=vars['ai'].get() or auto_base[3]!=current_crop_key()): auto_base=None
        if refresh_job is not None: root.after_cancel(refresh_job); refresh_job=None
        pending_preview=False
        if auto and auto_base is None:
            render_cache.pop('analysis',None)
            lock_photo_controls(True)
            # Analysis is its own job: changing a setting cannot invalidate it.
            busy=True; save_button.configure(state='disabled'); generation+=1; tag=generation; im=source; use_ai=vars['ai'].get()
            status.set('Analyzing…'); describe_size(); size_info.set('Analyzing…')
            crop_opts={'size':SIZE_KEYS[vars['size'].get()],'wide_mode':vars['wide_mode'].get(),'crop_position':vars['crop_position'].get(),'crop_view':json.loads(vars['crop_view'].get())}; crop_key=current_crop_key()
            def analyze_worker():
                try:
                    working,_=cropped_input(im,crop_opts['size'],crop_opts['wide_mode'],crop_opts['crop_position'],crop_opts['crop_view'])
                    analysis_input=import_sensor(working,scan=True)
                    check_cancelled()
                    adjustments,analysis=auto_settings(analysis_input,use_ai)
                    check_cancelled()
                    for k,_,lo,hi in ranges:
                        if k in adjustments: adjustments[k]=tenth(adjustments[k],lo,hi)
                    events.put(('analysis',tag,adjustments,analysis,use_ai,crop_key))
                except Exception as e: events.put(('error',tag,str(e)))
            submit_job(analyze_worker)
            return
        try:
            if auto:
                adjustments=auto_base[0].copy()
                opts=options({**photo_defaults,**adjustments,**preference_values()})
                # Keep the transaction locked until the matching preview is
                # displayed. Publish defaults and estimates only at that point.
            else:
                adjustments=None; opts=options()
        except Exception as exc:
            if auto: set_auto_controls(False)
            messagebox.showerror('Invalid settings',str(exc)); return
        busy=True; save_button.configure(state='disabled'); generation+=1; tag=generation; im=source
        full=True; rev=settings_revision; frame_rev=frame_revision
        status.set('Rendering auto settings…' if auto else 'Rendering preview…')
        describe_size()
        retained=auto_base[1] if auto else last_auto_analysis
        if retained is None or retained[0]!=opts['scene']: retained=None
        # All Tk values and this import's cache are captured on the UI thread.
        cache=render_cache
        def worker():
            try:
                result,meta=render_preview_frame(im,opts,cache,frame_rev,full=full,analysis=retained,force=False)
                check_cancelled()
                original=im.info.get('w55_fullres_image',im)
                box=tuple(meta['crop_box'])
                before=original if box==(0,0,*original.size) else original.crop(box)
                events.put(('preview',tag,result,meta,full,before,adjustments,retained,opts.copy(),rev))
            except Exception as e: events.put(('error',tag,str(e)))
        submit_job(worker)
    def start_save():
        nonlocal busy,generation
        if busy or not paths or pending_preview or refresh_job is not None: return
        try: opts=options()
        except Exception as exc: messagebox.showerror('Invalid settings',str(exc)); return
        batch=len(paths)>1
        if batch:
            if not messagebox.askokcancel('Batch auto settings','Use current controls for the first photo, then reset photo effects and analyze each remaining photo automatically? Output size, framing and quality stay the same for the batch.'): return
        if batch and opts['wide_mode']=='crop':
            if not messagebox.askokcancel('Batch framing','Apply the same relative crop center and zoom to all photos? Each original uses its own orientation and selected aspect ratio.'): return
        if batch:
            folder=filedialog.askdirectory(title='Choose output folder');
            if not folder:return
            jobs=[]; used=set()
            for name in paths:
                stem=Path(name).stem+OUTPUT_SUFFIX; dst=Path(folder)/(stem+'.jpg'); n=1
                while dst.exists() or dst in used: dst=Path(folder)/(f'{stem} ({n}).jpg'); n+=1
                used.add(dst); jobs.append((name,dst))
        else:
            p=Path(paths[0]); dst=filedialog.asksaveasfilename(initialdir=str(p.parent),initialfile=p.stem+OUTPUT_SUFFIX+'.jpg',defaultextension='.jpg',filetypes=[('JPEG','*.jpg'),('PNG','*.png')]);
            if not dst:return
            jobs=[(str(p),dst)]
        batch_defaults=options({**photo_defaults,**preference_values()})
        for k in ('size','wide_mode','crop_position','crop_view','quality','jpeg_reference','allow_upscale'):
            batch_defaults[k]=opts[k]
        retained=last_auto_analysis if last_auto_analysis is not None and last_auto_analysis[0]==opts['scene'] else None
        busy=True; save_button.configure(state='disabled'); generation+=1; tag=generation; status.set('Saving full-resolution output…')
        describe_size()
        save_source=source; cache=render_cache
        def worker():
            try:
                for i,(src,dst) in enumerate(jobs):
                    check_cancelled()
                    if Path(src).resolve()==Path(dst).resolve(): raise ValueError('Cannot overwrite original')
                    im=save_source if i==0 else load_sensor(src); local=opts.copy(); analysis=retained if i==0 else None
                    if i>0:
                        local=batch_defaults.copy()
                        working,_=cropped_input(im,local['size'],local['wide_mode'],local['crop_position'],local['crop_view'])
                        adjustments,analysis=auto_settings(import_sensor(working),local['ai'])
                        for k,_,lo,hi in ranges:
                            if k in adjustments: adjustments[k]=tenth(adjustments[k],lo,hi)
                        local.update(adjustments)
                    result,meta=process(im,analysis=analysis,render_cache=cache if i==0 else None,**local)
                    data=cached_output_jpeg(cache,local['quality'],local['jpeg_reference']) if i==0 and Path(dst).suffix.lower() in ('.jpg','.jpeg') else None
                    check_cancelled()
                    save(result,dst,local['quality'],local['jpeg_reference'],jpeg_data=data)
                    events.put(('progress',tag,f'Saved {i+1}/{len(jobs)} • {meta["scene"]}, ISO {meta["iso"]}'))
                events.put(('saved',tag,len(jobs)))
            except Exception as e: events.put(('error',tag,str(e)))
        submit_job(worker)
    def poll():
        nonlocal busy,last_auto_analysis,shown,suppress_refresh,pending_preview,pending_auto,auto_base,source,before_cropped,preview_stretched
        try:
            while True:
                msg=events.get_nowait(); kind,tag=msg[:2]
                if tag!=generation: continue
                if kind=='loaded':
                    source=msg[2]; dims=msg[3]; busy=False
                    fname.set((Path(paths[0]).name if len(paths)==1 else f'{len(paths)} photos • preview first')+f'\n{dims[0]}×{dims[1]}')
                    view[0]=source.info.get('w55_fullres_image',source); view[1]=None
                    describe_size(); reset_zoom(); start_preview(auto=True)
                elif kind=='analysis':
                    busy=False
                    if not pending_auto:
                        auto_base=(msg[2],msg[3],msg[4],msg[5])
                        pending_auto=True
                elif kind=='preview':
                    if pending_auto:
                        # Never publish a superseded preview or its controls.
                        busy=False; continue
                    if msg[9]!=settings_revision:
                        # Keep completed automatic estimates, but do not publish
                        # a preview or controls that omit a newer manual edit.
                        busy=False
                        if auto_running: pending_auto=True
                        else: pending_preview=True
                        describe_size(); continue
                    m=msg[3]
                    if msg[6] is not None:
                        reset_photo_settings(msg[6]); last_auto_analysis=msg[7]
                        auto_base=None
                    view[1]=msg[2]; view[0]=msg[5]
                    before_cropped=tuple(m['crop_box'])!=(0,0,*m['original_size'])
                    preview_stretched=msg[8]['wide_mode']=='stretch'
                    update_match_control()
                    if compare_mode.get()=='Click to switch':
                        shown=1; original_title.configure(text='Converted · click for before')
                    else:
                        original_title.configure(text=before_title())
                    if not preview_stretched: clamp_center(0 if compare_mode.get()=='Click to switch' else 1)
                    ow,oh=m['output_size']
                    info.set(f'{ow}×{oh} • {m["scene"]} • ISO {m["iso"]} • {m["backend"]} • soften {m['source_soften']:.1f}, HDR {m['source_hdr']:.1f}, EV {m['exposure']:+.1f}, DR {m['headroom']:.1f}, contrast {m['contrast']:+.1f}')
                    redraw(); busy=False
                    if msg[6] is not None: set_auto_controls(False)
                    save_button.configure(state='normal'); describe_size(); o=msg[8]
                    info.set(info.get()+f' • NR {o["nr"]:.1f} • noise {o["texture"]:.1f} • bloom {o["highlight_glow"]:.1f} • texture {o["compact_texture"]:.1f} • skin {o["skin_tone"]:.1f} • sharp {o["legacy_sharp"]:.1f}')
                    status.set(f'Preview ready • {ow}×{oh} • {m["scene"]}, ISO {m["iso"]}'+(' • pending changes' if msg[9]!=settings_revision else ''))
                elif kind=='progress': status.set(msg[2])
                elif kind=='saved': busy=False; save_button.configure(state='disabled' if pending_preview or refresh_job is not None else 'normal'); describe_size(); status.set(f'Saved {msg[2]} photo(s).'); messagebox.showinfo('Done',status.get())
                elif kind=='error':
                    busy=False
                    if pending_auto: continue
                    failed_auto=auto_running
                    if failed_auto: set_auto_controls(False)
                    save_button.configure(state='disabled'); describe_size(); status.set('Processing failed.'); messagebox.showerror('Error',msg[2])
        except queue.Empty: pass
        if pending_auto and not busy:
            start_preview(auto=True, continuation=True)
        elif pending_preview and not busy and refresh_job is None:
            pending_preview=False; start_preview()
        root.after(100,poll)
    traced_photo={str(v):k for k,v in vars.items()}
    def schedule_live(*args):
        nonlocal refresh_job,pending_preview,settings_revision,frame_revision,last_auto_analysis
        if suppress_refresh or source is None: return
        name=args[0] if args else ''
        key=traced_photo.get(name)
        if controls_locked and key not in preference_vars: return
        # AI changes invalidate the analysis, not merely the preview. If Auto
        # is already active, its next continuation checks the latest AI mode.
        if key in ('crop_view','crop_position','size','wide_mode'): last_auto_analysis=None
        if key=='ai' and not auto_running:
            start_preview(auto=True)
            return
        preview_only=key=='p_quality'
        if auto_running:
            settings_revision+=1
            if not preview_only: frame_revision+=1
            save_button.configure(state='disabled')
            return
        settings_revision+=1
        if not preview_only: frame_revision+=1
        save_button.configure(state='disabled')
        status.set('Settings changed — preview pending.')
        # Do not cancel an already scheduled filter refresh for a quality change.
        if preview_only and refresh_job is not None: return
        if refresh_job is not None: root.after_cancel(refresh_job); refresh_job=None
        def refresh():
            nonlocal refresh_job,pending_preview
            refresh_job=None
            try: options()
            except (ValueError,tk.TclError): return
            if busy: pending_preview=True
            else: start_preview()
        refresh_job=root.after_idle(refresh) if preview_only else root.after(650,refresh)
    for key,var in vars.items():
        var.trace_add('write',schedule_live)
    root.after(100,poll)
    try: root.mainloop()
    finally: job_cancel.set()


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('input',nargs='?'); p.add_argument('output',nargs='?'); p.add_argument('--scene',choices=['Auto',*PROFILES],default='Auto'); p.add_argument('--iso',choices=['Auto',*map(str,ISO_VALUES)],default='Auto')
    for k,d in [('strength',1.),('texture',1.),('nr',1.),('source-soften',None),('source-hdr',None),('highlight-glow',.6),('compact-texture',.4),('skin-tone',.8),('optics',2.),('fringe',1.5),('exposure',0.),('contrast',DEFAULT_CONTRAST),('headroom',0.9),('legacy-sharp',1.)]: p.add_argument('--'+k,type=float,default=d)
    p.add_argument('--size',choices=SIZE_CHOICES,default='7M'); p.add_argument('--wide-mode',choices=['crop','stretch','preserve'],default=None); p.add_argument('--crop-position',type=float,default=.5,help='Legacy 0=top/left, 1=bottom/right for input crop'); p.add_argument('--quality',type=int,default=94); p.add_argument('--seed',type=int,default=55); p.add_argument('--ai',action='store_true'); p.add_argument('--gpu',action='store_true')
    p.add_argument('--crop-view',nargs=3,type=float,metavar=('X','Y','ZOOM'),help='Normalized original-image crop center and zoom (1–16)')
    p.add_argument('--jpeg-reference',default='bundled-adaptive',help='Adaptive W55 profile by default; bundled for legacy fixed tables, or original JPEG path')
    p.add_argument('--p-quality',choices=tuple(PICTURE_QUALITY_REFERENCES),help='Fine (adaptive measured W55 tables) or Standard (adaptive estimated stronger compression); overrides --jpeg-reference')
    p.add_argument('--allow-upscale',action='store_true',help='Honor the selected output size even when it exceeds the imported image resolution')
    a=p.parse_args(); opts=vars(a).copy(); src=opts.pop('input'); dst=opts.pop('output')
    picture_quality=opts.pop('p_quality')
    if picture_quality is not None: opts['jpeg_reference']=PICTURE_QUALITY_REFERENCES[picture_quality]
    if src is None: gui(); return
    opts['wide_mode']=opts['wide_mode'] or 'crop'
    if dst is None: dst=str(Path(src).with_name(Path(src).stem+OUTPUT_SUFFIX+'.jpg'))
    print(json.dumps(convert(src,dst,**opts),indent=2))
if __name__=='__main__': main()
