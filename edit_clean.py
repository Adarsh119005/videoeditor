"""VideoMate Badass Auto Edit launcher. Worker logic lives in engine/."""
import os
import sys

# Only the GUI-owned Auto Edit child runs at background priority. Keep
# command-line use and the editor process itself untouched.
if __name__ == "__main__" and os.environ.get("VIDEOMATE_BACKGROUND_EXPORT") == "1":
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.SetPriorityClass.argtypes = (wintypes.HANDLE, wintypes.DWORD)
            kernel.SetPriorityClass.restype = wintypes.BOOL
            kernel.SetPriorityClass(kernel.GetCurrentProcess(), 0x00004000)  # BELOW_NORMAL_PRIORITY_CLASS
        else:
            os.nice(5)
    except (OSError, AttributeError):
        pass  # Export still works when the OS refuses priority adjustment.

from engine import badass_runtime as _worker

if __name__ == "__main__":
    result = _worker.main()
    if "--cancel-file" in sys.argv:
        sys.stdout.flush(); sys.stderr.flush(); os._exit(result)
    sys.exit(result)
else:
    # Preserve imports used by existing UI, tests and integrations.
    sys.modules[__name__] = _worker
