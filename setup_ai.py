# Copyright (C) 2026 W55 Studio contributors
# SPDX-License-Identifier: GPL-3.0-only
# This program is distributed WITHOUT ANY WARRANTY; see LICENSE for details.
"""Automatic optional backend installation and actual execution probes."""
import argparse, json, os, subprocess, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parent
STATE=ROOT/'ai_status.json'
LOG=ROOT/'AI_Setup.log'

def probe():
    result={'cuda_ok':False,'ai_ok':False,'ai_device':'','gpu_name':'','torch_cuda_build':False,'torch_ok':False,'cuda_error':'','ai_error':''}
    result['cuda_error']='CPU edition: CUDA intentionally not installed'
    try:
        import torch
        result['torch_ok']=True
        result['torch_cuda_build']=bool(torch.version.cuda)
        result['torch_version']=str(torch.__version__)
        import torchvision
        result['torchvision_version']=str(torchvision.__version__)
        result['cpu_runtime_ok']=(torch.version.cuda is None and not torch.cuda.is_available()
            and result['torch_version']=='2.9.1+cpu' and result['torchvision_version']=='0.24.1+cpu')
    except Exception as exc:
        result['runtime_error']=str(exc)
    if not result.get('cpu_runtime_ok'):
        result['ai_error']='Expected official CPU-only PyTorch 2.9.1 and torchvision 0.24.1'
        return result
    try:
        import torch
        from PIL import Image
        from w55_studio import clip_model, SCENE_LABELS
        model,processor,device=clip_model()
        if device!='cpu': raise RuntimeError('CPU edition unexpectedly selected '+device)
        x=processor(text=list(SCENE_LABELS.values()),images=Image.new('RGB',(224,224),(130,150,180)),return_tensors='pt',padding=True).to(device)
        with torch.inference_mode(): y=model(**x).logits_per_image
        if y.shape!=(1,len(SCENE_LABELS)) or not torch.isfinite(y).all().item(): raise RuntimeError('Invalid CLIP output')
        result.update(ai_ok=True,ai_device=device)
    except Exception as exc: result['ai_error']=str(exc)
    return result

def write_state(result):
    tmp=STATE.with_suffix('.tmp'); tmp.write_text(json.dumps(result,indent=2),encoding='utf-8'); tmp.replace(STATE)

def run_logged(args):
    print('> '+subprocess.list2cmdline(args),flush=True)
    env=os.environ.copy(); env['PYTHONIOENCODING']='utf-8'; env['PYTHONUNBUFFERED']='1'
    with LOG.open('a',encoding='utf-8') as log:
        log.write('\n> '+subprocess.list2cmdline(args)+'\n'); log.flush()
        with subprocess.Popen(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env=env) as proc:
            for line in proc.stdout:
                print(line.rstrip(),flush=True); log.write(line); log.flush()
            return proc.wait()==0

def run_probe():
    ok=run_logged([sys.executable,str(__file__),'--probe'])
    if not ok:
        result={'cuda_ok':False,'ai_ok':False,'cuda_error':'Backend probe crashed; see AI_Setup.log','ai_error':'Backend probe crashed; see AI_Setup.log'}
        write_state(result); return result
    return json.loads(STATE.read_text(encoding='utf-8'))

def download():
    # The official CLIP main branch publishes PyTorch weights, not safetensors.
    # Load only tensors with PyTorch's restricted unpickler, then convert locally.
    # Keep only the installed local model, not an extra Xet download chunk cache.
    os.environ['HF_XET_CHUNK_CACHE_SIZE_BYTES']='0'
    from huggingface_hub import snapshot_download, hf_hub_download
    import torch
    from safetensors.torch import save_file
    path=ROOT/'ai_model'
    repo='openai/clip-vit-base-patch32'
    revision='3d74acf'  # official main revision, includes corrected tokenizer configuration
    snapshot_download(repo_id=repo,revision=revision,local_dir=path,allow_patterns=['config.json','preprocessor_config.json','tokenizer.json','tokenizer_config.json','special_tokens_map.json','vocab.json','merges.txt'])
    target=path/'model.safetensors'
    if target.is_file(): return
    print('Downloading official CLIP model weights (approximately 605 MB)...',flush=True)
    source=Path(hf_hub_download(repo_id=repo,revision=revision,filename='pytorch_model.bin',local_dir=path))
    print('Converting weights to safetensors locally...',flush=True)
    state=torch.load(str(source),map_location='cpu',weights_only=True)
    if not isinstance(state,dict) or not state or not all(isinstance(k,str) and isinstance(v,torch.Tensor) for k,v in state.items()):
        raise RuntimeError('Unexpected CLIP checkpoint structure')
    tensors={k:v.detach().contiguous().clone() for k,v in state.items()}
    tmp=target.with_suffix('.safetensors.tmp')
    save_file(tensors,str(tmp),metadata={'format':'pt'})
    tmp.replace(target)
    source.unlink(missing_ok=True)
    print('CLIP weights ready.',flush=True)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--probe',action='store_true'); p.add_argument('--download',action='store_true'); p.add_argument('--repair',action='store_true'); p.add_argument('--test',action='store_true'); p.add_argument('--skip',action='store_true'); a=p.parse_args()
    if a.probe:
        result=probe(); write_state(result); print(json.dumps(result,indent=2)); return 0
    if a.download: download(); return 0
    if a.skip:
        write_state({'cuda_ok':False,'ai_ok':False,'cuda_error':'CPU edition','ai_error':'AI explicitly skipped'}); return 0
    LOG.write_text('W55 Studio CPU-only AI setup and diagnostics\n',encoding='utf-8')
    print('Checking CPU AI with real operations...',flush=True)
    result=run_probe()
    if result.get('torch_cuda_build'):
        print('CUDA installation detected. Use a fresh CPU edition folder; original environment left untouched.')
        return 2
    if a.test: return 0 if result.get('cpu_runtime_ok') and result.get('ai_ok') and result.get('ai_device')=='cpu' else 1
    if result.get('ai_ok') and result.get('ai_device')=='cpu' and result.get('cpu_runtime_ok') and not a.repair:
        print('CPU AI is working. No download needed.'); return 0
    pip=[sys.executable,'-m','pip','install','--no-cache-dir','--disable-pip-version-check']
    if not result.get('cpu_runtime_ok'):
        print('Installing compact official CPU-only PyTorch and torchvision...',flush=True)
        if not run_logged(pip+['--upgrade','torch==2.9.1+cpu','torchvision==0.24.1+cpu','--index-url','https://download.pytorch.org/whl/cpu']):
            print('CPU PyTorch install failed. See AI_Setup.log.'); return 1
        result=run_probe()
        if not result.get('cpu_runtime_ok'):
            print('CPU runtime verification failed. See AI_Setup.log.'); return 1
    if not result.get('ai_ok') or a.repair:
        print('Checking/installing original CLIP dependencies...',flush=True)
        if not run_logged(pip+['transformers==4.57.1','huggingface_hub>=0.34,<1','safetensors>=0.4.3']): return 1
        result=run_probe()
        if not result.get('ai_ok'):
            print('Checking/downloading original CLIP files...',flush=True)
            if not run_logged([sys.executable,str(__file__),'--download']): return 1
            result=run_probe()
    print('AI:', 'OK on '+result.get('ai_device','') if result.get('ai_ok') else 'FAILED: '+result.get('ai_error','unknown'))
    print('CUDA: not installed by design. Full details: '+str(LOG))
    return 0 if result.get('ai_ok') and result.get('ai_device')=='cpu' and result.get('cpu_runtime_ok') else 1

if __name__=='__main__': sys.exit(main())
