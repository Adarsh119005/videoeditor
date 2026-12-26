"""Persistent neural frame processing, isolated from the editor's OpenCV.
Run as a child process. stdin/stdout are raw RGB frames; stderr is diagnostics.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import tempfile
import time
import math
from urllib.request import Request, urlopen

MODEL_DIR = Path.home() / "VideoEditor" / "UpscaleModels"
MODEL_REPOS = {"fsrcnn": "FSRCNN_Tensorflow", "fsrcnn_small": "FSRCNN_Tensorflow", "edsr": "EDSR_Tensorflow"}


def announce(message):
    print("AI STATUS: " + message, file=sys.stderr, flush=True)


def get_model(algorithm, factor):
    model_name = "FSRCNN-small" if algorithm == "fsrcnn_small" else algorithm.upper()
    name = f"{model_name}_x{factor}.pb"
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    path = MODEL_DIR / name
    if path.is_file() and path.stat().st_size > 1024:
        announce(f"Using cached model: {name}")
        return path
    url = f"https://raw.githubusercontent.com/Saafke/{MODEL_REPOS[algorithm]}/master/models/{name}"
    announce(f"Downloading {name} (first use)…")
    fd, temp = tempfile.mkstemp(prefix="model-", suffix=".part", dir=MODEL_DIR)
    try:
        with os.fdopen(fd, "wb") as out, urlopen(Request(url, headers={"User-Agent":"VideoEditor-AI/1.0"}), timeout=30) as response:
            size = 0
            total = int(response.headers.get("Content-Length") or 0)
            last_update = 0.0
            while True:
                block = response.read(256 * 1024)
                if not block:
                    break
                size += len(block)
                if size > 100 * 1024 * 1024:
                    raise RuntimeError("Unexpected model download size.")
                out.write(block)
                now=time.monotonic()
                if now-last_update >= 0.5:
                    amount=f"{size/1024**2:.1f} MB"
                    if total:
                        amount+=f" / {total/1024**2:.1f} MB"
                    announce(f"Downloading {name} · {amount}")
                    last_update=now
            if size < 1024:
                raise RuntimeError("Model download is incomplete.")
        os.replace(temp, path)
        return path
    except Exception as exc:
        raise RuntimeError(f"Could not download {name}. Download it from {url} and place it in {MODEL_DIR}. {exc}") from exc
    finally:
        Path(temp).unlink(missing_ok=True)


def read_exact(stream, size):
    data = stream.read(size)
    if not data:
        return b""
    if len(data) != size:
        raise EOFError("Truncated frame from video decoder.")
    return data


def tiled_upsample(sr, img, factor, tile, overlap, np, report=lambda *_:None):
    """Overlap tiles to lower working RAM and reduce edge seams."""
    h, w = img.shape[:2]
    total=math.ceil(h/tile)*math.ceil(w/tile)
    if h <= tile and w <= tile:
        report(1,1)
        return sr.upsample(img)
    index=0
    result = np.empty((h * factor, w * factor, 3), dtype=np.uint8)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            y1, x1 = min(h, y + tile), min(w, x + tile)
            top, left = max(0, y - overlap), max(0, x - overlap)
            bottom, right = min(h, y1 + overlap), min(w, x1 + overlap)
            index+=1
            report(index,total)
            enlarged = sr.upsample(img[top:bottom, left:right])
            ay, ax = (y-top)*factor, (x-left)*factor
            result[y*factor:y1*factor, x*factor:x1*factor] = enlarged[
                ay:ay+(y1-y)*factor, ax:ax+(x1-x)*factor]
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--algorithm", choices=MODEL_REPOS, required=True)
    parser.add_argument("--factor", type=int, choices=(2,3,4), required=True)
    parser.add_argument("--input-size", nargs=2, type=int, required=True)
    parser.add_argument("--content-size", nargs=2, type=int, required=True)
    parser.add_argument("--output-size", nargs=2, type=int, required=True)
    args = parser.parse_args()
    import cv2
    import numpy as np
    if not (cv2.__version__.startswith("4.") and hasattr(cv2, "dnn_superres") and hasattr(cv2.dnn, "readNetFromTensorflow")):
        raise RuntimeError(f"OpenCV {cv2.__version__} is incompatible with the TensorFlow .pb models. Run the updated Setup_AI_Upscaler.bat (OpenCV 4.x).")
    cv2.setNumThreads(max(1,min(2 if args.algorithm=="fsrcnn_small" else 4,os.cpu_count() or 2)))
    sr = cv2.dnn_superres.DnnSuperResImpl_create()
    model = get_model(args.algorithm,args.factor)
    try:
        with model.open("rb") as file:
            header = file.read(1024).lstrip().lower()
        if header.startswith((b"<!doctype", b"<html", b"version https://git-lfs")):
            raise ValueError("This is a webpage or Git LFS pointer instead of trained weights.")
        announce(f"Loading model into memory: {model.name}")
        sr.readModel(str(model))
        sr.setModel("fsrcnn" if args.algorithm=="fsrcnn_small" else args.algorithm,args.factor)
    except (cv2.error, ValueError) as exc:
        raise RuntimeError(f"Cannot load {model.name}. Check that it is the original binary .pb model, not an HTML download. If invalid, replace only this model in {MODEL_DIR}. Details: {exc}") from exc
    # CPU is deliberately selected for this backend. Vulkan is available via
    # the separate Real-ESRGAN modes; no unreliable OpenCL claim.
    sr.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    sr.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    iw, ih = args.input_size
    cw, ch = args.content_size
    ow, oh = args.output_size
    tile, overlap = (192, 12) if args.algorithm.startswith("fsrcnn") else (80, 32)
    stream_in, stream_out = sys.stdin.buffer, sys.stdout.buffer
    announce(f"Model loaded: {model.name} · waiting for first frame")
    frame_number=0
    last_update=0.0
    while True:
        raw = read_exact(stream_in, iw*ih*3)
        if not raw:
            break
        frame_number+=1
        rgb = np.frombuffer(raw,dtype=np.uint8).reshape(ih,iw,3)
        bgr = cv2.cvtColor(rgb,cv2.COLOR_RGB2BGR)
        def report(index,total):
            nonlocal last_update
            now=time.monotonic()
            if (frame_number==1 and index==1) or now-last_update>=0.4:
                announce(f"AI processing frame {frame_number} · tile {index}/{total}")
                last_update=now
        upscale = tiled_upsample(sr,bgr,args.factor,tile,overlap,np,report)
        if upscale.shape[:2] != (ch,cw):
            interp = cv2.INTER_AREA if upscale.shape[0] >= ch and upscale.shape[1] >= cw else cv2.INTER_CUBIC
            upscale = cv2.resize(upscale,(cw,ch),interpolation=interp)
        if (cw,ch) != (ow,oh):
            canvas = np.zeros((oh,ow,3),dtype=np.uint8)
            top,left=(oh-ch)//2,(ow-cw)//2
            canvas[top:top+ch,left:left+cw] = upscale
            upscale=canvas
        stream_out.write(cv2.cvtColor(upscale,cv2.COLOR_BGR2RGB).tobytes())
        stream_out.flush()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"AI ERROR: {exc}",file=sys.stderr,flush=True)
        sys.exit(1)
