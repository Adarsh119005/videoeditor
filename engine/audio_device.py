"""One preview audio route for every QAudioOutput in the editor.

Qt reports both hot-plug and system-default audio changes through
QMediaDevices.audioOutputsChanged. Bind the selected concrete device to
all existing and future outputs; never restart or seek a media player.
"""
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtMultimedia import QAudioDevice, QMediaDevices


def device_id(device):
    return bytes(device.id()) if not device.isNull() else None


class AudioDeviceRouter(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._monitor = QMediaDevices(self)
        self._outputs = {}
        self._closed = False
        self._preferred = None  # None = follow Windows/system default
        self._devices = []
        self._device = QAudioDevice()
        self._system_default = QAudioDevice()
        self._signature = None
        # Device events can arrive in bursts during Bluetooth connection.
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(120)
        self._debounce.timeout.connect(self.refresh)
        self._monitor.audioOutputsChanged.connect(self._schedule)
        # Also re-read the device list periodically in case an OS/backend
        # delivers an incomplete notification. No audio decoding or seeking.
        self._poll = QTimer(self)
        self._poll.setInterval(2000)
        self._poll.timeout.connect(self.refresh)
        self.refresh()
        self._poll.start()

    @property
    def devices(self):
        return tuple(self._devices)

    @property
    def preferred(self):
        return self._preferred

    @property
    def current(self):
        return self._device

    @property
    def system_default(self):
        return self._system_default

    def _schedule(self):
        if not self._closed:
            self._debounce.start()

    def select_device(self, key):
        """Manual device id, or None to follow the OS default again."""
        self._preferred = key
        self.refresh()

    def register(self, output):
        """Register a freshly created QAudioOutput before its source loads."""
        if self._closed:
            return
        if output not in self._outputs:
            self._outputs[output] = object()  # not yet assigned a route
        self._apply(output)

    def unregister(self, output):
        self._outputs.pop(output, None)

    def _apply(self, output):
        key = device_id(self._device)
        if self._outputs.get(output) == key:
            return
        try:
            # setDevice changes the endpoint on the existing audio channel.
            # Volume and mute are independent properties: do not alter them.
            output.setDevice(self._device)
        except RuntimeError:
            # A layer may already have been destroyed by Qt during shutdown.
            self._outputs.pop(output, None)
            return
        self._outputs[output] = key

    def refresh(self):
        if self._closed:
            return
        devices = [d for d in self._monitor.audioOutputs() if not d.isNull()]
        available = {device_id(d): d for d in devices}
        default = self._monitor.defaultAudioOutput()
        if default.isNull() or device_id(default) not in available:
            default = devices[0] if devices else QAudioDevice()
        # A disconnected explicit device must not keep audio stuck on a
        # nonexistent endpoint. Return to following the current OS default.
        if self._preferred is not None and self._preferred not in available:
            self._preferred = None
        self._devices = devices
        self._system_default = default
        self._device = available.get(self._preferred, default)
        for output in tuple(self._outputs):
            self._apply(output)
        signature = (
            tuple((device_id(d), d.description()) for d in devices),
            device_id(default), default.description(),
            self._preferred, device_id(self._device), self._device.description(),
        )
        if signature != self._signature:
            self._signature = signature
            self.changed.emit()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._debounce.stop()
        self._poll.stop()
        self._monitor.audioOutputsChanged.disconnect(self._schedule)
        self._outputs.clear()
