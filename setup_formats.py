# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Install optional photo readers without making core conversion depend on them."""
import importlib, subprocess, sys
from pathlib import Path
marker=Path(__file__).parent/'.venv'/'photo_formats_v2.ok'
repair='--repair' in sys.argv
if marker.exists() and not repair: sys.exit(0)
failed=[]
for package,module in [('Pillow>=11.3,<13','PIL'),('pillow-heif','pillow_heif'),('pillow-jxl-plugin','pillow_jxl'),('rawpy','rawpy'),('tifffile','tifffile'),('imagecodecs>=2026.1.14','imagecodecs')]:
    try:
        m=importlib.import_module(module)
        if module=='PIL' and tuple(map(int,m.__version__.split('.')[:2]))<(11,3): raise ImportError('AVIF requires newer Pillow')
        if module=='imagecodecs':
            if tuple(map(int,m.__version__.split('.')[:3]))<(2026,1,14) or not callable(getattr(m,'cms_transform',None)): raise ImportError('High-precision ICC backend required')
        continue
    except Exception: pass
    print('Installing optional photo format:',package,flush=True)
    result=subprocess.run([sys.executable,'-m','pip','install','--no-cache-dir','--only-binary=:all:',package])
    if result.returncode: failed.append(package)
if failed: print('Optional decoders unavailable: '+', '.join(failed)+'. Retry with --repair.')
marker.parent.mkdir(exist_ok=True); marker.write_text('Optional format installation attempted.\n')
