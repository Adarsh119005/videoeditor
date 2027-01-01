"""Prepare optional local anime-analysis dependencies.

Run in the editor environment:
    python setup_anime_analysis.py --install-scenes
    python setup_anime_analysis.py --check

For X3D, use a separate CPU MMAction2 environment (see README), then:
    python setup_anime_analysis.py --export-x3d --mmaction-repo PATH
    python setup_anime_analysis.py --check

The editor itself needs only ONNX Runtime for X3D. No PyTorch at render time.
"""
import argparse
import inspect
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

MODEL_DIR=Path.home()/'.videomate'/'x3d'
CONFIG='configs/recognition/x3d/x3d_s_13x6x1_facebook-kinetics400-rgb.py'
CHECKPOINT='https://download.openmmlab.com/mmaction/v1.0/recognition/x3d/facebook/x3d_s_13x6x1_facebook-kinetics400-rgb_20201027-623825a0.pth'

def check():
    from engine.badass_director import scene_backend, model_identity
    print('Scene detector:',scene_backend()[0])
    if not model_identity():
        print('X3D-S: not installed. Export the model first (optional).')
        return
    try:
        from engine.badass_director import X3DVerifier
        model=X3DVerifier()
        print(f'X3D-S: CPU ONNX model loaded, {len(model.labels)} labels, {model.size}px input.')
    except Exception as exc:
        print('X3D-S: cannot load:',exc)
        raise SystemExit(1)

def export_x3d(repo, checkpoint):
    import numpy as np
    import torch
    import onnxruntime as ort
    from mmaction.apis import init_recognizer
    torch.set_num_threads(2)
    repo=Path(repo).expanduser().resolve()
    config=repo/CONFIG
    labels_file=repo/'tools/data/kinetics/label_map_k400.txt'
    if not config.is_file() or not labels_file.is_file():
        raise SystemExit('Expected official MMAction2 repository/config and Kinetics-400 labels. Check --mmaction-repo.')
    labels=[s.strip() for s in labels_file.read_text(encoding='utf8').splitlines() if s.strip()]
    if len(labels)!=400:raise SystemExit('Expected exactly 400 official labels.')
    print('Loading official MMAction2 X3D-S weights (CPU)…',flush=True)
    model=init_recognizer(str(config),checkpoint,device='cpu').eval()
    prep=model.cfg.model.data_preprocessor
    mean=list(map(float,prep['mean']));std=list(map(float,prep['std']))
    class Wrapper(torch.nn.Module):
        def __init__(self, model):
            super().__init__();self.backbone=model.backbone;self.head=model.cls_head
        def forward(self, x):
            return self.head(self.backbone(x))
    wrapper=Wrapper(model).eval()
    MODEL_DIR.mkdir(parents=True,exist_ok=True)
    # 160 is the low-cost single-crop input; some MMAction2 versions may
    # expect 182, so verify model output explicitly before export.
    for size in (160,182):
        try:
            x=torch.rand(1,3,13,size,size)
            with torch.no_grad():expected=wrapper(x).cpu().numpy()
            if expected.shape==(1,400):break
        except (RuntimeError,ValueError):continue
    else:raise RuntimeError('X3D-S wrapper cannot produce 400 logits. Verify official config/checkpoint version.')
    with tempfile.TemporaryDirectory(dir=MODEL_DIR) as temp:
        path=Path(temp)/'x3d_s.onnx'
        opt={}
        if 'dynamo' in inspect.signature(torch.onnx.export).parameters:opt['dynamo']=False
        print('Exporting fixed input ONNX and validating against PyTorch…',flush=True)
        with torch.no_grad():
            torch.onnx.export(wrapper,x,str(path),input_names=['video'],output_names=['logits'],
                              opset_version=17,do_constant_folding=True,**opt)
        options=ort.SessionOptions();options.intra_op_num_threads=2;options.inter_op_num_threads=1
        session=ort.InferenceSession(str(path),sess_options=options,providers=['CPUExecutionProvider'])
        actual=session.run(None,{'video':x.numpy()})[0]
        np.testing.assert_allclose(actual,expected,rtol=.003,atol=.003)
        del session
        metadata=dict(format='mmaction2-x3d-s-v1',labels=labels,size=size,frames=13,
                      mean=mean,std=std,checkpoint=checkpoint,config=CONFIG)
        meta=Path(temp)/'model.json';meta.write_text(json.dumps(metadata,indent=2),encoding='utf8')
        os.replace(path,MODEL_DIR/path.name)
        os.replace(meta,MODEL_DIR/meta.name)
    print('Validated X3D-S ONNX saved in',MODEL_DIR)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--install-scenes',action='store_true')
    p.add_argument('--check',action='store_true')
    p.add_argument('--export-x3d',action='store_true')
    p.add_argument('--mmaction-repo')
    p.add_argument('--checkpoint',default=CHECKPOINT,help='Official checkpoint URL or local .pth path.')
    a=p.parse_args()
    if a.install_scenes:
        subprocess.check_call([sys.executable,'-m','pip','install','scenedetect>=0.6.4,<0.7'])
    if a.export_x3d:
        if not a.mmaction_repo:p.error('--mmaction-repo is required for --export-x3d')
        export_x3d(a.mmaction_repo,a.checkpoint)
    if a.check or not (a.install_scenes or a.export_x3d):check()

if __name__=='__main__':main()
