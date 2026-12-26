"""Optional isolated Python runtime for CPU neural upscaling."""
import os
from pathlib import Path
import subprocess
import sys

def main():
    root = Path.home() / "VideoEditor" / "UpscaleAI" / "venv"
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        subprocess.check_call([sys.executable, "-m", "venv", str(root)])
    subprocess.check_call([str(python), "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([str(python), "-m", "pip", "install", "--only-binary=:all:", "opencv-contrib-python-headless==4.13.0.92", "numpy"])
    subprocess.check_call([str(python), "-c", "import cv2; assert cv2.__version__.startswith('4.') and hasattr(cv2,'dnn_superres') and hasattr(cv2.dnn,'readNetFromTensorflow'), 'TensorFlow .pb compatible OpenCV 4.x required'; print('AI runtime ready:', cv2.__version__)"])
    print("Installation complete. Open Video Upscaler and select AI Fast or AI Quality.")
    print("The first AI use downloads the selected pre-trained model.")

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Setup failed: {exc}\nTry running this setup with Python 3.11 or 3.12.", file=sys.stderr)
        sys.exit(1)
