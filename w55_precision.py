# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
"""High-precision color normalization and immutable display-proxy storage."""
import ctypes
import ctypes.util
import sys
import numpy as np
from PIL import Image

FLOAT_KEY = 'w55_srgb_float'


def encoded_rgb(im):
    """Use the retained float source, never its rounded display proxy."""
    data = im.info.get(FLOAT_KEY)
    if data is not None:
        if data.shape != (im.height, im.width, 3) or data.dtype != np.float32:
            raise ValueError('High-precision source does not match image geometry')
        return data
    return np.asarray(im, dtype=np.float32) / np.float32(255)


def float_proxy(rgb):
    rgb = np.ascontiguousarray(rgb, dtype=np.float32)
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError('Invalid high-precision RGB image')
    # Bounded scratch space for large source files; don't copy the float
    # source simply to create the byte display proxy.
    if not rgb.flags.writeable: rgb=rgb.copy()
    display=np.empty(rgb.shape,np.uint8)
    for i in range(0,len(rgb),256):
        block=rgb[i:i+256]
        if not np.isfinite(block).all(): raise ValueError('Non-finite RGB samples')
        np.clip(block,0.,1.,out=block)
        display[i:i+256]=np.uint8(block*255+.5)
    proxy = Image.fromarray(display, 'RGB')
    rgb.setflags(write=False)
    proxy.info[FLOAT_KEY] = rgb
    return proxy


def encode_linear(rgb):
    rgb = np.clip(rgb, 0., 1.).astype(np.float32, copy=False)
    return np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * np.power(rgb, 1/2.4) - .055).astype(np.float32)


def normalize_samples(samples, max_value=None):
    a = np.asarray(samples)
    if a.dtype.kind == 'u':
        return a.astype(np.float32) / float(max_value if max_value is not None else np.iinfo(a.dtype).max)
    if a.dtype.kind == 'f':
        if not np.isfinite(a).all(): raise ValueError('Non-finite floating point source samples')
        return a.astype(np.float32)
    raise ValueError(f'Unsupported high-precision sample type: {a.dtype}')


def orient_array(a, orientation):
    # EXIF transforms applied to original samples and alpha together.
    if orientation == 2: return a[:, ::-1]
    if orientation == 3: return a[::-1, ::-1]
    if orientation == 4: return a[::-1]
    if orientation == 5: return np.swapaxes(a, 0, 1)
    if orientation == 6: return np.rot90(a, -1, axes=(0, 1))
    if orientation == 7: return np.swapaxes(a, 0, 1)[::-1, ::-1]
    if orientation == 8: return np.rot90(a, 1, axes=(0, 1))
    return a


class PrecisionBackendUnavailable(ValueError):
    pass


def _system_lcms(samples, profile, destination, space):
    """Use the native LittleCMS library on Unix when imagecodecs is absent.

    Windows uses the imagecodecs wheel, rather than loading arbitrary DLLs.
    Formats follow the public lcms2.h pixel-format macros.
    """
    if sys.platform == 'win32':
        raise PrecisionBackendUnavailable('High-precision ICC needs imagecodecs; run Start_W55_Studio.bat --repair.')
    libname = ctypes.util.find_library('lcms2')
    if not libname: raise PrecisionBackendUnavailable('Install imagecodecs or system LittleCMS 2 for high-precision ICC.')
    lib = ctypes.CDLL(libname)
    ptr, u32 = ctypes.c_void_p, ctypes.c_uint32
    lib.cmsOpenProfileFromMem.argtypes = [ptr, u32]; lib.cmsOpenProfileFromMem.restype = ptr
    lib.cmsCloseProfile.argtypes = [ptr]; lib.cmsCloseProfile.restype = ctypes.c_int
    lib.cmsCreateTransform.argtypes = [ptr,u32,ptr,u32,u32,u32]; lib.cmsCreateTransform.restype = ptr
    lib.cmsDeleteTransform.argtypes = [ptr]; lib.cmsDeleteTransform.restype = None
    lib.cmsDoTransform.argtypes = [ptr,ptr,ptr,u32]; lib.cmsDoTransform.restype = None
    pt, channels = {'gray':(3,1),'rgb':(4,3),'cmyk':(6,4),'lab':(10,3)}[space]
    a = np.ascontiguousarray(samples)
    if a.dtype not in (np.uint8,np.uint16,np.float32): raise ValueError('Unsupported LittleCMS input dtype')
    fmt = (pt<<16) | (channels<<3) | a.dtype.itemsize | ((1<<22) if a.dtype==np.float32 else 0)
    rgb_float = (1<<22)|(4<<16)|(3<<3)|4
    p = ctypes.create_string_buffer(profile); d = ctypes.create_string_buffer(destination)
    h1 = h2 = transform = None
    try:
        h1 = lib.cmsOpenProfileFromMem(p,len(profile)); h2 = lib.cmsOpenProfileFromMem(d,len(destination))
        if not h1 or not h2: raise ValueError('LittleCMS could not open ICC profile')
        transform = lib.cmsCreateTransform(h1,fmt,h2,rgb_float,0,0) # Perceptual intent
        if not transform: raise ValueError('LittleCMS could not create high-precision transform')
        out = np.empty((*a.shape[:2],3),np.float32)
        for start in range(0,a.shape[0],256):
            end = min(start+256,a.shape[0]); n = (end-start)*a.shape[1]
            lib.cmsDoTransform(transform,a[start:end].ctypes.data,out[start:end].ctypes.data,n)
        return out
    finally:
        if transform: lib.cmsDeleteTransform(transform)
        if h2: lib.cmsCloseProfile(h2)
        if h1: lib.cmsCloseProfile(h1)


def transform_float(samples, profile, destination, space):
    a = np.asarray(samples)
    # LittleCMS floating CMYK/Lab use special units; feed original integers
    # instead. RGB/gray float samples use the ordinary 0..1 convention.
    if a.dtype.kind == 'f' and space not in ('rgb','gray'):
        raise ValueError('Floating CMYK/Lab TIFF requires a defined sample encoding')
    if a.dtype.kind == 'u': a = a.astype(np.uint8 if a.dtype.itemsize==1 else np.uint16,copy=False)
    else: a = a.astype(np.float32,copy=False)
    a = np.ascontiguousarray(a)
    try:
        from imagecodecs import cms_transform
    except (ImportError,AttributeError):
        return _system_lcms(a,profile,destination,space)
    try:
        return cms_transform(a,profile,destination,colorspace=space,planar=False,
                             outcolorspace='rgb',outplanar=False,outdtype=np.float32,intent=0)
    except (RuntimeError,ValueError,TypeError) as exc:
        raise ValueError(f'High-precision ICC conversion failed: {exc}') from exc
