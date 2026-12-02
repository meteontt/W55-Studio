#!/usr/bin/env python3
# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Image decoding, color management and shared constants for W55 Studio."""
import io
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
            pixels=raw.postprocess(use_camera_wb=True, output_color=rawpy.ColorSpace.sRGB, output_bps=8)
    except Exception as exc:
        raise ValueError(f'RAW decoder could not open {Path(path).name}: {exc}. This camera or RAW variant may not be supported.') from exc
    im=Image.fromarray(pixels,'RGB')
    im.info['w55_capture_hints']={}
    im.info['w55_original_size']=im.size
    return im


def _rgb_from_pillow(src):
    # Pillow reads the primary/first frame. No animation or layer export.
    hints={}
    try:
        exif=src.getexif(); model=exif.get(272)
        if isinstance(model,str): hints['model']=model.strip()
        sub=exif.get_ifd(34665)
        for name,tag in (('flash',37385),('light_source',37384)):
            value=sub.get(tag,exif.get(tag))
            if isinstance(value,int) and 0<=value<=65535: hints[name]=value
    except (OSError,ValueError,TypeError,KeyError,AttributeError,OverflowError,SyntaxError): pass
    src=ImageOps.exif_transpose(src)
    original_size=src.size; profile=src.info.get('icc_profile')
    if src.mode.startswith('I;16') or src.mode=='I':
        data=np.asarray(src,dtype=np.float32)
        # Integer grayscale PNG/TIFF samples normally occupy 0..65535.
        src=Image.fromarray(np.uint8(np.clip(data/257.,0,255)+.5),'L')
    elif src.mode=='F':
        data=np.maximum(np.nan_to_num(np.asarray(src),nan=0.,posinf=1.,neginf=0.),0)
        src=Image.fromarray(np.uint8(np.clip(data/(1.+data),0,1)*255+.5),'L')
    alpha=src.convert('RGBA').getchannel('A') if 'A' in src.getbands() or 'transparency' in src.info else None
    rgb=src.convert('RGB')
    if profile:
        try:
            cms_src=src if src.mode in ('RGB','CMYK','L','LAB') else rgb
            rgb=ImageCms.profileToProfile(cms_src,ImageCms.ImageCmsProfile(io.BytesIO(profile)),SRGB,outputMode='RGB')
        except (OSError,ValueError,ImageCms.PyCMSError):
            warnings.warn('Could not convert embedded color profile; treating input as sRGB.')
    if alpha is not None:
        bg=Image.new('RGB',rgb.size,'white'); bg.paste(rgb,mask=alpha); rgb=bg
    rgb.info['w55_capture_hints']=hints
    rgb.info['w55_original_size']=original_size
    return rgb.copy()


def _load_hdr(path):
    # OpenCV support for HDR/PFM/EXR depends on its build and codec availability.
    # Use imdecode to support non-ASCII Windows filenames.
    arr=cv2.imdecode(np.fromfile(path,dtype=np.uint8),cv2.IMREAD_UNCHANGED)
    if arr is None or arr.ndim not in (2,3): raise ValueError('HDR decoder unavailable or invalid image')
    if arr.ndim==2: arr=np.repeat(arr[...,None],3,axis=2)
    elif arr.shape[2]>=3: arr=arr[:,:,:3][:,:,::-1]
    else: raise ValueError('Unsupported HDR channels')
    if arr.dtype.kind=='f':
        arr=np.maximum(np.nan_to_num(arr,nan=0.,posinf=1.,neginf=0.),0.)
        arr=arr/(1.+arr)
        arr=np.where(arr<=.0031308,12.92*arr,1.055*np.power(arr,1/2.4)-.055)
    else: arr=arr.astype(np.float32)/np.iinfo(arr.dtype).max
    im=Image.fromarray(np.uint8(np.clip(arr,0,1)*255+.5),'RGB')
    im.info['w55_original_size']=im.size
    return im


def load_rgb(path):
    ext=Path(path).suffix.lower()
    if ext in RAW_EXTENSIONS: return _load_raw(path)
    register_photo_codecs()
    if ext in ('.hdr','.exr','.pfm'):
        try: return _load_hdr(path)
        except Exception as exc: raise ValueError(f'Cannot decode {Path(path).name}: {exc}') from exc
    try:
        with Image.open(path) as src: return _rgb_from_pillow(src)
    except (OSError,ValueError) as exc:
        hint=' Run Start_W55_Studio.bat --repair to retry optional codecs.' if ext in ('.heic','.heif','.hif','.jxl','.avif','.avifs') else ''
        raise ValueError(f'Cannot decode {Path(path).name}: {exc}.{hint}') from exc
