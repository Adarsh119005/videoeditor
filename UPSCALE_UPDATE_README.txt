VIDEO EDITOR - MULTI-MODE VIDEO UPSCALER
======================================

INSTALL
1. Close the editor. Back up your existing project source folder.
2. Extract the update ZIP into the folder that contains main.py, replacing
   existing matching files. This patch also works if the prior upscaler
   patch was not installed. It adds the Home > Video Upscaler button.
3. Start normally: python -X faulthandler main.py

The complete ZIP is based on the previously uploaded video(1).zip and
Caption Font Update. Prefer the small patch if you have newer local edits.

METHODS
- Normal / Fastest: GPU scaling + hardware encoding where supported;
  bicubic or CPU fallback. Best for quick 4K output.
- Normal / Balanced: bicubic, better encoding quality.
- Enhanced / Sharp detail: Lanczos with mild sharpening.
- Restore / Denoise + sharpen: FFmpeg hqdn3d, Lanczos, mild sharpening.
  The four above use conventional processing (not neural AI).
- AI Fast / FSRCNN: learned super-resolution via OpenCV DNN on CPU.
- AI Quality / EDSR: deeper learned super-resolution on CPU, much slower.
- AI Anime / Real-ESRGAN: anime video model (Vulkan portable tool).
- AI Realistic / Real-ESRGAN: x4plus model (Vulkan portable tool).
  AI methods process each frame. They may generate imperfect details,
  flicker, seams or artifacts; no technique can reconstruct all lost detail.
  AI uses CPU H.264 output encoding. This keeps the neural job from needing
  a complete restart because of GPU encoder/driver failures.

ONE-TIME CPU AI SETUP (optional)
In the Video Upscaler click AI setup / models > Install CPU AI, or run
Setup_AI_Upscaler.bat from the project folder on Windows.
It creates ~/VideoEditor/UpscaleAI/venv and installs OpenCV contrib and NumPy
there, without uninstalling or changing the editor's existing OpenCV.
If your Python version is not supported, use Python 3.11/3.12, e.g.
  py -3.12 setup_ai_upscaler.py
CPU AI is not dependent on CUDA/NVIDIA. If contrib is already installed in
your editor environment, the model can run using that environment too.
On the first CPU AI job, the chosen FSRCNN or EDSR .pb weights are downloaded
from the model author's GitHub repo into ~/VideoEditor/UpscaleModels.
The first model download requires internet. No video is uploaded.
Model repos:
  https://github.com/Saafke/FSRCNN_Tensorflow/tree/master/models
  https://github.com/Saafke/EDSR_Tensorflow/tree/master/models
You can also manually put FSRCNN_x2.pb, FSRCNN_x3.pb, FSRCNN_x4.pb and
EDSR_x2.pb / EDSR_x3.pb / EDSR_x4.pb into that folder. Download only the model
needed for your chosen scale. The app uses the actual trained weights.
After setup and download, CPU AI works offline.

ONE-TIME VULKAN AI SETUP (optional)
Use AI setup / models > Download Real-ESRGAN to open the official release:
https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0
Download/extract the official portable Windows ZIP
(realesrgan-ncnn-vulkan-20220424-windows.zip), not just the executable.
Select AI Anime or AI Realistic, then Browse and locate the extracted
realesrgan-ncnn-vulkan.exe. The package's models folder must remain next to
the executable. The path is saved. This works offline after setup.
Requires working Vulkan support and appropriate GPU drivers; Intel HD 520
support/performance is not guaranteed. If Vulkan fails use AI Fast on CPU,
not a fake normal-resize fallback. NVIDIA/CUDA is not required by NCNN.

USAGE
Home > Video Upscaler (below Trash).
Import video, select 1080p / 1440p / 2160p, choose method and destination.
Click Start upscaling. The app shows speed, percent, ETA and processed time
as frames complete. AI model loading and small Vulkan batches can take time
before the first progress update. Cancel leaves the original intact.
After completion, use Open folder. Existing output is replaced only after
the conversion succeeds and you have confirmed replacing it.

OUTPUT
16:9 1920x1080 / 2560x1440 / 3840x2160.
9:16 1080x1920 / 1440x2560 / 2160x3840.
Other aspect ratios retain the picture shape; very wide/tall inputs are
black padded to keep the selected minimum edge. Normal processing preserves
frame timing; AI normalizes variable-FPS videos to the detected average FPS
and retains audio (AAC). Output is 8-bit SDR H.264 MP4; HDR appearance may
not be preserved. Neural models use a native 2x/3x/4x scale (general Vulkan
x4), then resize to the exact chosen output. The intermediate resolution is
capped at approximately 4K to bound memory. Very large sources can be
pre-resized. Tile overlap and bounded 4-frame batches limit RAM/disk use.
Low-resolution input may require additional ordinary resizing after 4x AI.

PERFORMANCE
Normal Fast is the fastest; AI Fast is the first AI mode to try on the
Intel HD Graphics 520 / low-RAM laptop. EDSR and Real-ESRGAN quality modes
can be much slower than video playback speed. No processing-time promise.
Start with a 3-5 second clip and 1080p before attempting a long 4K video.

VALIDATION
All four conventional modes rendered actual FFmpeg outputs with audio.
AI frame streaming, bounded Vulkan batch integration, MP4/audio output,
progress, source protection and cancellation were tested with deterministic
test doubles instead of actual neural models. The physical AI inference,
first-time model downloads, Windows Vulkan GPU and Windows PySide6 were not
available for real testing. Qt dialog layout/selection checked with Qt 5
compatibility on Linux and all Python source syntax checked. The ZIP contains
no fake models or test doubles; actual models must be installed/downloaded.
Existing timeline rendering and editing/export pipeline unchanged.
