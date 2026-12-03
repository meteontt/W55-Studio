#!/usr/bin/env python3
# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Image decoding, color management and shared constants for W55 Studio."""
import io
import struct
import zlib
from functools import lru_cache
from pathlib import Path
import sys
import warnings

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageCms, ImageOps
except ImportError as exc:
    print('Install dependencies: python -m pip install numpy pillow opencv-python', file=sys.stderr)
    raise SystemExit(str(exc))

ISO_VALUES = (100, 200, 400, 800, 1000)
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB'))
SRGB_BYTES = SRGB.tobytes()
PERCEPTUAL = ImageCms.Intent.PERCEPTUAL
from w55_precision import (FLOAT_KEY, float_proxy, normalize_samples, encode_linear,
                           orient_array, transform_float, PrecisionBackendUnavailable)


# Decode actual RAW data rather than a small embedded JPEG preview.
RAW_EXTENSIONS = frozenset('.dng .arw .srf .sr2 .nef .nrw .cr2 .cr3 .crw .raf .rw2 .rwl .raw .orf .ori .pef .ptx .srw .x3f .3fr .fff .iiq .erf .kdc .dcr .mrw .mos .mef .mdc .cap .bay .gpr'.split())
PHOTO_EXTENSIONS = tuple(sorted(RAW_EXTENSIONS | set('.jpg .jpeg .jpe .jfif .png .apng .webp .tif .tiff .bmp .dib .heic .heif .hif .avif .avifs .jxl .jp2 .j2k .j2c .jpc .jpf .jpx .jpm .mj2 .gif .ico .icns .tga .pcx .psd .ppm .pgm .pbm .pnm .pam .pfm .hdr .pic .exr .qoi .dds .sgi .rgb .rgba .ras .fits .fit .mpo .xbm .xpm'.split())))
_plugins_ready = False


def register_photo_codecs():
    global _plugins_ready
    if _plugins_ready: return
    for name in ('pillow_heif','pillow_jxl'):
        try:
            mod=__import__(name)
            if name=='pillow_heif': mod.register_heif_opener()
        except Exception as exc:
            warnings.warn(f'Optional {name} decoder unavailable: {exc}')
    _plugins_ready=True


def _load_raw(path):
    try:
        import rawpy
    except ImportError as exc:
        raise ValueError('RAW decoding needs rawpy. Run Start_W55_Studio.bat --repair.') from exc
    try:
        with rawpy.imread(str(path)) as raw:
            pixels=raw.postprocess(use_camera_wb=True, output_color=rawpy.ColorSpace.sRGB,
                                   output_bps=16, gamma=(1,1), no_auto_bright=True,
                                   highlight_mode=rawpy.HighlightMode.Blend)
    except Exception as exc:
        raise ValueError(f'RAW decoder could not open {Path(path).name}: {exc}. This camera or RAW variant may not be supported.') from exc
    if pixels.dtype != np.uint16 or pixels.ndim != 3 or pixels.shape[2] != 3:
        raise ValueError('RAW decoder did not return 16-bit RGB samples')
    # LibRaw gives linear, white-balanced, demosaiced RGB in sRGB primaries.
    # Sensor white level is normalized by LibRaw; do not normalize to image max.
    return _finish_rgb(float_proxy(encode_linear(normalize_samples(pixels))))


# Matrix/TRC profiles synthesized only from explicit, recognized color metadata.
# Embedded ICC profiles take priority except PNG cICP (PNG Third Edition).
_D65 = (.3127, .3290)
_SRGB_PRIMARIES = (.64,.33,.30,.60,.15,.06)
_P3_PRIMARIES = (.68,.32,.265,.69,.15,.06)
_ADOBE_PRIMARIES = (.64,.33,.21,.71,.15,.06)
_REC2020_PRIMARIES = (.708,.292,.170,.797,.131,.046)
_SRGB_CURVE = (2.4,1/1.055,.055/1.055,1/12.92,.04045)
_BT709_CURVE = (1/.45,1/1.099,.099/1.099,1/4.5,.081)


def _xy_xyz(xy):
    x,y=map(float,xy)
    if not (0<x<1 and 0<y<1 and x+y<=1.00001): raise ValueError('Invalid chromaticity')
    return np.array([x/y,1.,(1.-x-y)/y],np.float64)


def _fixed(*values):
    return struct.pack('>'+str(len(values))+'i',*(round(float(v)*65536) for v in values))


def _icc_tags(blob):
    count=struct.unpack_from('>I',blob,128)[0]
    tags={}
    for i in range(count):
        name,off,size=struct.unpack_from('>4sII',blob,132+12*i)
        tags[name]=blob[off:off+size]
    return tags


@lru_cache(maxsize=32)
def _matrix_profile(white, primaries, curve):
    """Build an RGB matrix/TRC ICC profile with a D50-adapted PCS.

    Use the installed LittleCMS sRGB profile as the header/tag template;
    replace all color-dependent tags, including description and adaptation.
    No third-party profile file or new dependency is required.
    """
    white_xyz=_xy_xyz(white)
    xyz=np.column_stack([_xy_xyz(primaries[i:i+2]) for i in (0,2,4)])
    matrix=xyz*np.linalg.solve(xyz,white_xyz)[None,:]
    bradford=np.array([[.8951,.2664,-.1614],[-.7502,1.7135,.0367],[.0389,-.0685,1.0296]])
    d50=np.array([.9642,1.,.8249])
    adapt=np.linalg.inv(bradford)@np.diag((bradford@d50)/(bradford@white_xyz))@bradford
    matrix=adapt@matrix
    tags=_icc_tags(SRGB_BYTES)
    tags.pop(b'chrm',None)
    title='W55 metadata RGB input'.encode('utf-16-be')
    tags[b'desc']=b'mluc'+b'\0'*4+struct.pack('>II4sII',1,12,b'enUS',len(title),28)+title
    tags[b'chad']=b'sf32'+b'\0'*4+_fixed(*adapt.ravel())
    trc=b'para'+b'\0'*4+struct.pack('>HH',0 if len(curve)==1 else 3,0)+_fixed(*curve)
    for i,c in enumerate((b'r',b'g',b'b')):
        tags[c+b'XYZ']=b'XYZ '+b'\0'*4+_fixed(*matrix[:,i])
        tags[c+b'TRC']=trc
    header=bytearray(SRGB_BYTES[:128]); header[84:100]=b'\0'*16
    records=[]; data=bytearray(); start=132+12*len(tags)
    for name,value in tags.items():
        records.append(struct.pack('>4sII',name,start+len(data),len(value)))
        data.extend(value); data.extend(b'\0'*((-len(data))%4))
    struct.pack_into('>I',header,0,start+len(data))
    return ImageCms.ImageCmsProfile(io.BytesIO(bytes(header)+struct.pack('>I',len(tags))+b''.join(records)+data))


def _metadata_profile(info, color_space=None, interop=None):
    """Return an ICC profile inferred from declared SDR metadata, or None.

    Never guess a wide gamut from a camera model or filename. Decoders have
    already converted YCbCr to RGB; don't apply the YCbCr matrix again.
    """
    nclx=info.get('nclx_profile')
    if isinstance(nclx,dict):
        prim=int(nclx.get('color_primaries',2))
        transfer=int(nclx.get('transfer_characteristics',nclx.get('transfer_characteristic',2)))
        if transfer in (16,18):
            raise ValueError('PQ/HLG HDR input needs an SDR sRGB export first; HDR transfer conversion is not supported.')
        if prim==2 and transfer==2: return None
        primaries={1:_SRGB_PRIMARIES,9:_REC2020_PRIMARIES,12:_P3_PRIMARIES}.get(prim)
        curve={1:_BT709_CURVE,4:(2.2,),5:(2.8,),6:_BT709_CURVE,8:(1.,),13:_SRGB_CURVE,14:_BT709_CURVE,15:_BT709_CURVE}.get(transfer)
        if primaries is None or curve is None:
            raise ValueError('Unsupported or incomplete NCLX color metadata; export a tagged SDR image first.')
        if prim==1 and transfer==13: return SRGB
        return _matrix_profile(_D65,primaries,curve)
    # PNG sRGB chunk takes precedence over its accompanying gAMA/cHRM chunks.
    if 'srgb' in info: return SRGB
    if 'gamma' in info or 'chromaticity' in info:
        ch=info.get('chromaticity',(*_D65,*_SRGB_PRIMARIES))
        gamma=info.get('gamma')
        if len(ch)!=8 or (gamma is not None and not .05<=float(gamma)<=10.):
            raise ValueError('Invalid PNG gamma/chromaticity metadata')
        curve=_SRGB_CURVE if gamma is None else (1./float(gamma),)
        return _matrix_profile(tuple(ch[:2]),tuple(ch[2:]),curve)
    if color_space==2 or interop in ('R03',b'R03'):
        return _matrix_profile(_D65,_ADOBE_PRIMARIES,(563/256.,))
    return None


def _finish_rgb(rgb, hints=None):
    # Never carry a stale source ICC, EXIF color-space tag or other color
    # metadata into the simulator. Pixels now use the sRGB working encoding.
    retained=rgb.info.get(FLOAT_KEY)
    rgb.info.clear()
    if retained is not None: rgb.info[FLOAT_KEY]=retained
    rgb.info['icc_profile']=SRGB_BYTES
    rgb.info['w55_capture_hints']=hints or {}
    rgb.info['w55_original_size']=rgb.size
    return rgb


def _capture_metadata(src):
    hints={}; color_space=None; interop=None; orientation=1
    try:
        exif=src.getexif(); model=exif.get(272); orientation=exif.get(274,1)
        if isinstance(model,str): hints['model']=model.strip()
        sub=exif.get_ifd(34665)
        color_space=sub.get(40961,exif.get(40961))
        interop=exif.get_ifd(40965).get(1)
        for name,tag in (('flash',37385),('light_source',37384)):
            value=sub.get(tag,exif.get(tag))
            if isinstance(value,int) and 0<=value<=65535: hints[name]=value
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,SyntaxError): pass
    return hints,color_space,interop,orientation


def _is_srgb_profile(cms):
    # Compare color-defining tags, not names or profile creation timestamps.
    # LUT profiles must never be treated as identity merely from matrix tags.
    try:
        a,b=_icc_tags(cms.tobytes()),_icc_tags(SRGB_BYTES)
        keys=(b'rXYZ',b'gXYZ',b'bXYZ',b'rTRC',b'gTRC',b'bTRC',b'wtpt',b'chad')
        return not any(k.startswith((b'A2B',b'B2A',b'D2B',b'B2D')) for k in a) and all(a.get(k)==b.get(k) for k in keys)
    except (ValueError,struct.error): return False


def _normalize_high(samples,space,info,hints,color_space=None,interop=None,source_format=None,alpha=None,cms=None):
    """Normalize actual samples to float32 encoded sRGB, before a GUI proxy."""
    nclx=info.get('nclx_profile')
    if isinstance(nclx,dict) and int(nclx.get('transfer_characteristics',nclx.get('transfer_characteristic',2))) in (16,18):
        raise ValueError('PQ/HLG HDR requires an SDR rendering; unsupported HDR transfer')
    if cms is None:
        if source_format=='PNG' and isinstance(nclx,dict):
            cms=_metadata_profile(info,color_space,interop)
            if cms is None: raise ValueError('Unspecified PNG cICP color space')
        elif info.get('icc_profile') is not None:
            cms=ImageCms.ImageCmsProfile(io.BytesIO(info['icc_profile']))
        else: cms=_metadata_profile(info,color_space,interop)
    a=np.asarray(samples)
    if cms is not None:
        expected=cms.profile.xcolor_space.strip().lower()
        if expected=='rgb' and space=='gray':
            a=np.repeat(a[...,None],3,axis=2); space='rgb'
        if expected!=space: raise ValueError(f'ICC {expected} does not match decoded {space} samples')
        if space=='rgb' and _is_srgb_profile(cms): rgb=normalize_samples(a)
        else: rgb=transform_float(a,cms.tobytes(),SRGB_BYTES,space)
    else:
        if space not in ('rgb','gray'): raise ValueError('High-precision CMYK/Lab needs an embedded ICC profile')
        rgb=normalize_samples(a)
        if space=='gray': rgb=np.repeat(rgb[...,None],3,axis=2)
    rgb=np.clip(rgb,0.,1.).astype(np.float32,copy=False)
    if alpha is not None:
        alpha=np.clip(np.asarray(alpha,dtype=np.float32),0.,1.)
        if alpha.shape!=rgb.shape[:2]: raise ValueError('Alpha dimensions do not match samples')
        rgb=rgb*alpha[...,None]+(1.-alpha[...,None])
    return _finish_rgb(float_proxy(rgb),hints)


def _high_png(path,src,depth,color_type):
    hints,cs,interop,orientation=_capture_metadata(src)
    info=src.info.copy()
    data=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
    if data is None or data.dtype!=np.uint16 or data.shape[:2]!=(src.height,src.width):
        raise ValueError('16-bit PNG decoder did not preserve original samples')
    alpha=None
    if color_type in (0,4):
        samples=data if data.ndim==2 else data[...,0]
        if data.ndim==3 and data.shape[2]==4: alpha=normalize_samples(data[...,3])
        elif color_type==4: raise ValueError('16-bit PNG alpha was not decoded')
        elif isinstance(info.get('transparency'),int): alpha=(samples!=info['transparency']).astype(np.float32)
        space='gray'
    elif color_type in (2,6):
        if data.ndim!=3 or data.shape[2] not in (3,4): raise ValueError('Unexpected 16-bit PNG RGB channels')
        samples=data[...,:3][...,::-1]; space='rgb'
        if data.shape[2]==4: alpha=normalize_samples(data[...,3])
        elif color_type==6: raise ValueError('16-bit PNG alpha was not decoded')
        elif isinstance(info.get('transparency'),tuple): alpha=np.any(samples!=info['transparency'],axis=2).astype(np.float32)
    else: raise ValueError('Unsupported 16-bit PNG color type')
    return _normalize_high(orient_array(samples,orientation),space,info,hints,cs,interop,'PNG',
                           None if alpha is None else orient_array(alpha,orientation))


def _high_tiff(path):
    """Return None for ordinary byte TIFF, otherwise decode native samples."""
    try: import tifffile
    except ImportError:
        with Image.open(path) as src:
            bits=src.tag_v2.get(258,8)
            if max(bits if isinstance(bits,tuple) else (bits,))>8 or src.mode in ('F','I'):
                raise ValueError('High-depth TIFF requires tifffile; run Start_W55_Studio.bat --repair')
        return None
    with tifffile.TiffFile(path) as tf:
        page=tf.pages[0]
        if page.bitspersample<=8 and page.dtype.kind!='f': return None
        if page.bitspersample not in (16,32,64) or page.dtype.kind not in ('u','f') or (page.dtype.kind=='u' and page.bitspersample!=16):
            raise ValueError('Unsupported TIFF high-depth sample encoding')
        if Image.MAX_IMAGE_PIXELS is not None and page.imagewidth*page.imagelength>Image.MAX_IMAGE_PIXELS*2: raise ValueError('TIFF dimensions too large')
        photo=int(page.photometric); samples=page.asarray()
        if page.planarconfig==2 and samples.ndim==3: samples=np.moveaxis(samples,0,-1)
        if photo in (0,1): space='gray'; base=1
        elif photo==2: space='rgb'; base=3
        elif photo==5: space='cmyk'; base=4
        else: raise ValueError('High-depth TIFF photometric interpretation not supported; export tagged RGB TIFF')
        alpha=None
        if samples.ndim==3 and samples.shape[2]>base:
            extra=tuple(int(x) for x in page.extrasamples)
            if len(extra)!=1 or extra[0] not in (1,2) or samples.shape[2]!=base+1: raise ValueError('Unsupported TIFF extra samples')
            alpha=normalize_samples(samples[...,base]); samples=samples[...,:base]
            if extra[0]==1:
                if space=='cmyk': raise ValueError('Premultiplied CMYK not supported')
                norm=normalize_samples(samples)
                samples=np.divide(norm,alpha[...,None],out=np.zeros_like(norm),where=alpha[...,None]>0)
        if base==1 and samples.ndim==3: samples=samples[...,0]
        if photo==0: samples=(np.iinfo(samples.dtype).max-samples) if samples.dtype.kind=='u' else 1.-samples
        if samples.dtype.kind=='f' and (not np.isfinite(samples).all() or samples.min()<0 or samples.max()>1.00001):
            raise ValueError('Float TIFF must contain normalized SDR samples; export tagged SDR or a supported linear HDR format')
        info={}; tag=page.tags.get(34675)
        if tag is not None: info['icc_profile']=bytes(tag.value)
        orientation=int(page.tags[274].value) if 274 in page.tags else 1
    hints={}; cs=interop=None
    try:
        with Image.open(path) as src: hints,cs,interop,_=_capture_metadata(src)
    except (OSError,ValueError): pass
    return _normalize_high(orient_array(samples,orientation),space,info,hints,cs,interop,'TIFF',
                           None if alpha is None else orient_array(alpha,orientation))


def _rgb_from_pillow(src):
    # Primary frame only.
    hints,color_space,interop,_=_capture_metadata(src)
    source_format=src.format
    src=ImageOps.exif_transpose(src)
    info=src.info.copy(); profile=info.get('icc_profile')
    nclx=info.get('nclx_profile')
    if isinstance(nclx,dict) and nclx.get('transfer_characteristics',nclx.get('transfer_characteristic')) in (16,18):
        raise ValueError('PQ/HLG HDR input needs an SDR sRGB export first.')
    if src.mode.startswith('I;16') or src.mode=='I':
        raw=np.asarray(src)
        if raw.min()<0 or raw.max()>65535: raise ValueError('Unsupported integer grayscale range; export tagged 16-bit PNG/TIFF')
        data=raw.astype(np.uint16)
        alpha=None
        if isinstance(info.get('transparency'),int): alpha=(data!=info['transparency']).astype(np.float32)
        return _normalize_high(data,'gray',info,hints,color_space,interop,source_format,alpha)
    elif src.mode=='F':
        data=np.asarray(src,dtype=np.float32)
        if not np.isfinite(data).all(): raise ValueError('Non-finite grayscale input')
        if data.min()<0 or data.max()>1: raise ValueError('Floating grayscale outside SDR range; use a documented HDR format')
        return _normalize_high(data,'gray',info,hints,color_space,interop,source_format)
    # Unpremultiply before transforming, and keep grayscale as grayscale
    # for GRAY ICC profiles. Alpha is coverage, not a color channel.
    if src.mode=='RGBa': src=src.convert('RGBA')
    if src.mode=='La': src=src.convert('LA')
    alpha=src.convert('RGBA').getchannel('A') if 'A' in src.getbands() or 'transparency' in src.info else None
    if src.mode=='LA': samples=src.getchannel('L')
    elif src.mode in ('RGB','CMYK','L','LAB'): samples=src
    elif src.mode=='1': samples=src.convert('L')
    else: samples=src.convert('RGB')
    try:
        if source_format=='PNG' and isinstance(nclx,dict):
            # PNG Third Edition: cICP > iCCP > sRGB > cHRM/gAMA.
            cms=_metadata_profile(info,color_space,interop)
            if cms is None: raise ValueError('Unspecified PNG cICP color space')
        elif profile is not None:
            cms=ImageCms.ImageCmsProfile(io.BytesIO(profile))
        elif samples.mode=='LAB':
            cms=ImageCms.ImageCmsProfile(ImageCms.createProfile('LAB'))
        else:
            cms=_metadata_profile(info,color_space,interop)
        if cms is not None:
            space=cms.profile.xcolor_space.strip()
            if space=='RGB' and samples.mode=='L':
                # A declared RGB encoding can describe equal RGB components.
                samples=samples.convert('RGB')
            expected={'RGB':'RGB','GRAY':'L','CMYK':'CMYK','Lab':'LAB','LAB':'LAB'}.get(space)
            if expected!=samples.mode:
                raise ValueError(f'Color profile {space} does not match decoded {samples.mode} samples')
            # Preserve release 1.0's 8-bit SDR ICC conversion. Native higher
            # depth decoders enter _normalize_high separately. Do not change
            # ordinary JPEG rendering by introducing fractional ICC samples.
            rgb=ImageCms.profileToProfile(samples,cms,SRGB,renderingIntent=PERCEPTUAL,outputMode='RGB')
        else:
            if samples.mode=='CMYK':
                warnings.warn('Untagged CMYK: approximate conversion only; supply an embedded CMYK ICC profile for accurate color.')
            rgb=samples.convert('RGB')
    except (OSError,ValueError,TypeError,OverflowError,struct.error,ImageCms.PyCMSError,np.linalg.LinAlgError) as exc:
        raise ValueError(f'Cannot normalize source color to sRGB: {exc}. Export a valid tagged SDR sRGB image and try again.') from exc
    if alpha is not None:
        bg=Image.new('RGB',rgb.size,'white'); bg.paste(rgb,mask=alpha); rgb=bg
    return _finish_rgb(rgb,hints)


def _load_hdr(path):
    # OpenCV support for HDR/PFM/EXR depends on its build and codec availability.
    # Use imdecode to support non-ASCII Windows filenames.
    arr=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
    if arr is None or arr.ndim not in (2,3): raise ValueError('HDR decoder unavailable or invalid image')
    if arr.ndim==2: arr=np.repeat(arr[...,None],3,axis=2)
    elif arr.shape[2]>=3: arr=arr[:,:,:3][:,:,::-1]
    else: raise ValueError('Unsupported HDR channels')
    if arr.dtype.kind=='f':
        if not np.isfinite(arr).all(): raise ValueError('HDR source contains non-finite samples')
        arr=np.maximum(arr.astype(np.float32,copy=False),0.)
        # Smooth global SDR shoulder, keep the same per-pixel RGB ratios.
        # HDR values above SDR white are not simply clipped at import.
        arr=arr/(1.+np.max(arr,axis=2,keepdims=True))
        arr=np.where(arr<=.0031308,12.92*arr,1.055*np.power(arr,1/2.4)-.055)
    else: arr=arr.astype(np.float32)/np.iinfo(arr.dtype).max
    return _finish_rgb(float_proxy(np.clip(arr,0,1)))


def _bmff_boxes(stream, start, end):
    """Iterate bounded ISO BMFF box headers without loading image payloads."""
    while start+8<=end:
        stream.seek(start)
        size,kind=struct.unpack('>I4s',stream.read(8))
        header=8
        if size==1:
            size=struct.unpack('>Q',stream.read(8))[0]; header=16
        elif size==0: size=end-start
        if size<header or start+size>end: raise ValueError('Invalid image container box')
        yield kind,start+header,start+size
        start+=size


def _avif_properties(path):
    """Read the primary still item's associated colr/nclx property.

    Pillow's AVIF reader exposes ICC but not NCLX in some versions. Do not
    take a thumbnail/auxiliary item's color properties or infer from a name.
    Animated AVIF track metadata is outside this still-image parser.
    """
    result={}
    with open(path,'rb') as f:
        meta=next((x for x in _bmff_boxes(f,0,Path(path).stat().st_size) if x[0]==b'meta'),None)
        if meta is None: return result
        children=list(_bmff_boxes(f,meta[1]+4,meta[2]))
        pitm=next((x for x in children if x[0]==b'pitm'),None)
        iprp=next((x for x in children if x[0]==b'iprp'),None)
        if pitm is None or iprp is None: return result
        f.seek(pitm[1]); version=f.read(4)[0]; width=2 if version==0 else 4
        if pitm[2]-pitm[1]<4+width: raise ValueError('Invalid AVIF primary item')
        primary=int.from_bytes(f.read(width),'big')
        props=list(_bmff_boxes(f,iprp[1],iprp[2]))
        ipco=next((x for x in props if x[0]==b'ipco'),None)
        if ipco is None: return result
        indexed=list(_bmff_boxes(f,ipco[1],ipco[2]))
        for kind,start,end in props:
            if kind!=b'ipma': continue
            if end-start>8*1024*1024: raise ValueError('AVIF property table too large')
            f.seek(start); table=f.read(end-start)
            if len(table)<8: raise ValueError('Invalid AVIF property table')
            version=table[0]; wide=int.from_bytes(table[1:4],'big')&1
            width=2 if version==0 else 4; pos=8
            count=int.from_bytes(table[4:8],'big')
            if count>(len(table)-8)//(width+1): raise ValueError('Invalid AVIF property count')
            for _ in range(count):
                if pos+width+1>len(table): raise ValueError('Truncated AVIF property table')
                item=int.from_bytes(table[pos:pos+width],'big'); pos+=width
                n=table[pos]; pos+=1; step=2 if wide else 1
                if pos+n*step>len(table): raise ValueError('Truncated AVIF associations')
                for _ in range(n):
                    index=int.from_bytes(table[pos:pos+step],'big')& (0x7fff if wide else 0x7f); pos+=step
                    if item!=primary or not 1<=index<=len(indexed): continue
                    typ,a,b=indexed[index-1]
                    if typ==b'colr' and b-a>=11:
                        f.seek(a); data=f.read(11)
                        if data[:4]==b'nclx':
                            p,t,m,r=struct.unpack('>HHHB',data[4:])
                            result['nclx_profile']={'color_primaries':p,'transfer_characteristics':t,'matrix_coefficients':m,'full_range_flag':bool(r&128)}
                    elif typ==b'pixi' and b-a>=6:
                        f.seek(a+4); n=f.read(1)[0]
                        if n and b-a>=5+n: result['bit_depth']=max(f.read(n))
                    elif typ==b'av1C' and b-a>=3:
                        f.seek(a+2); v=f.read(1)[0]
                        result['av1_depth']=12 if v&0x20 else 10 if v&0x40 else 8
                    elif typ in (b'irot',b'imir'):
                        result['container_transform']=True
    return result


def _png_cicp(path):
    """Read a valid pre-IDAT cICP chunk when Pillow doesn't expose it."""
    with open(path,'rb') as f:
        if f.read(8)!=b'\x89PNG\r\n\x1a\n': return None
        end=Path(path).stat().st_size
        while f.tell()+12<=end:
            n,kind=struct.unpack('>I4s',f.read(8))
            if f.tell()+n+4>end: raise ValueError('Invalid PNG chunk length')
            if kind in (b'IDAT',b'IEND'): return None
            if kind==b'cICP':
                if n!=4: raise ValueError('Invalid PNG cICP chunk')
                data=f.read(4); crc=struct.unpack('>I',f.read(4))[0]
                if zlib.crc32(kind+data)!=crc: raise ValueError('Invalid PNG cICP checksum')
                p,t,m,r=data
                if m!=0 or r!=1: raise ValueError('Unsupported PNG cICP matrix or range')
                return {'color_primaries':p,'transfer_characteristics':t,'matrix_coefficients':m,'full_range_flag':True}
            f.seek(n+4,1)
    return None


def _high_avif(path,src,properties,depth):
    if properties.get('container_transform'): raise ValueError('Rotated/mirrored high-depth AVIF requires a tagged 16-bit TIFF/PNG export')
    hints,cs,interop,orientation=_capture_metadata(src)
    arr=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
    if arr is None or arr.dtype!=np.uint16 or arr.shape[:2]!=(src.height,src.width):
        raise ValueError('High-depth AVIF requires a compatible OpenCV decoder; export tagged 16-bit PNG/TIFF')
    maxcode=(1<<depth)-1
    if arr.max()>maxcode: raise ValueError('Unexpected AVIF sample alignment')
    norm=normalize_samples(arr,maxcode); alpha=None
    if norm.ndim==2: space='gray'; samples=norm
    elif norm.ndim==3 and norm.shape[2] in (3,4):
        space='rgb'; samples=norm[...,:3][...,::-1]
        if norm.shape[2]==4: alpha=norm[...,3]
    else: raise ValueError('Unsupported AVIF samples')
    if 'A' in src.getbands() and alpha is None: raise ValueError('AVIF alpha was not decoded')
    return _normalize_high(orient_array(samples,orientation),space,src.info.copy(),hints,cs,interop,'AVIF',None if alpha is None else orient_array(alpha,orientation))


def _high_heif(path,src,depth):
    import pillow_heif
    # HEIF container transformations are applied by libheif; EXIF orientation
    # is informational (same behavior as the existing Pillow-HEIF plugin).
    decoded=pillow_heif.open_heif(path,convert_hdr_to_8bit=False,hdr_to_16bit=False)
    arr=np.asarray(decoded)
    if arr.dtype!=np.uint16 or arr.shape[:2]!=(src.height,src.width): raise ValueError('HEIF decoder did not preserve the original high-depth samples')
    maxcode=(1<<depth)-1
    if arr.max()>maxcode: raise ValueError('Unexpected HEIF sample alignment')
    norm=normalize_samples(arr,maxcode); alpha=None
    if norm.ndim==2: samples=norm; space='gray'
    elif norm.ndim==3 and norm.shape[2] in (1,2):
        samples=norm[...,0]; space='gray'
        if norm.shape[2]==2: alpha=norm[...,1]
    elif norm.ndim==3 and norm.shape[2] in (3,4):
        samples=norm[...,:3]; space='rgb'
        if norm.shape[2]==4: alpha=norm[...,3]
    else: raise ValueError('Unsupported HEIF samples')
    if 'A' in src.getbands() and alpha is None: raise ValueError('HEIF alpha was not decoded')
    hints,cs,interop,_=_capture_metadata(src)
    return _normalize_high(samples,space,src.info.copy(),hints,cs,interop,'HEIF',alpha)


def load_rgb(path):
    ext=Path(path).suffix.lower()
    if ext in RAW_EXTENSIONS: return _load_raw(path)
    register_photo_codecs()
    if ext in ('.tif','.tiff'):
        try:
            high=_high_tiff(path)
            if high is not None: return high
        except Exception as exc: raise ValueError(f'Cannot decode high-depth TIFF: {exc}') from exc
    if ext in ('.hdr','.exr','.pfm'):
        try: return _load_hdr(path)
        except Exception as exc: raise ValueError(f'Cannot decode {Path(path).name}: {exc}') from exc
    try:
        with Image.open(path) as src:
            properties=_avif_properties(path) if src.format=='AVIF' else {}
            if not src.info.get('nclx_profile'):
                declared=properties.get('nclx_profile')
                if src.format=='PNG': declared=_png_cicp(path)
                if declared is not None: src.info['nclx_profile']=declared
            if src.format=='AVIF':
                depth=max(int(src.info.get('bit_depth',8) or 8),properties.get('bit_depth',8),properties.get('av1_depth',8))
                if depth>8: return _high_avif(path,src,properties,depth)
            if src.format in ('HEIF','HEIC') and int(src.info.get('bit_depth',8) or 8)>8:
                return _high_heif(path,src,int(src.info['bit_depth']))
            if src.format=='PNG':
                with open(path,'rb') as f: header=f.read(26)
                if len(header)==26 and header[24]==16: return _high_png(path,src,header[24],header[25])
            if src.format in ('HEIF','HEIC','AVIF','JPEGXL','JPEG2000') and int(src.info.get('bit_depth',8) or 8)>8:
                raise ValueError('This decoder cannot yet guarantee high-depth samples; export a tagged 16-bit TIFF or PNG')
            return _rgb_from_pillow(src)
    except (OSError,ValueError,struct.error,IndexError,ImageCms.PyCMSError,cv2.error) as exc:
        hint=' Run Start_W55_Studio.bat --repair to retry optional codecs.' if ext in ('.heic','.heif','.hif','.jxl','.avif','.avifs') else ''
        raise ValueError(f'Cannot decode {Path(path).name}: {exc}.{hint}') from exc
