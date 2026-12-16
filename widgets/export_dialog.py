from pathlib import Path
from copy import deepcopy
import shutil
import os
import json
import sys
import subprocess
from uuid import uuid4

from PySide6.QtCore import QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QCheckBox, QComboBox, QProgressBar, QFileDialog, QMessageBox,
)
from engine.export_video import validate, duration_ms, layers
try:
    from core.text_styles import LOADED_FONTS
except ImportError:
    # Compatibility with the original project, before custom-font tracking.
    LOADED_FONTS = []


class ExportDialog(QDialog):
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = deepcopy(project)
        self.setWindowTitle('Export video')
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        title = QLabel('EXPORT VIDEO')
        title.setStyleSheet('color:#EBC451;font-size:18px;font-weight:bold;')
        layout.addWidget(title)
        layout.addWidget(QLabel('Full HD • 60 FPS • MP4 / H.264'))
        layout.addWidget(QLabel('Output file'))
        row = QHBoxLayout()
        layout.addLayout(row)
        self.path = QLineEdit(str(Path.home() / 'Videos' / 'export.mp4'))
        row.addWidget(self.path)
        self.browse_button = QPushButton('Browse')
        row.addWidget(self.browse_button)
        self.browse_button.clicked.connect(self.browse)

        self.optical = QCheckBox('Optical Flow')
        self.optical.setChecked(False)
        layout.addWidget(self.optical)
        self.flow_quality = QComboBox()
        self.flow_quality.addItem('Fast (recommended)', 'fast')
        self.flow_quality.addItem('Fastest (up to 540p motion processing)', 'fastest')
        self.flow_quality.addItem('High Quality (slow)', 'quality')
        self.flow_quality.setEnabled(False)
        layout.addWidget(self.flow_quality)
        self.optical.toggled.connect(self.flow_quality.setEnabled)
        note = QLabel(
            'Optical Flow creates intermediate frames on the CPU. '
            'Fast reduces motion-search cost; Fastest also reduces processing resolution '
            'and may lose detail. High Quality is slower. Disable Optical Flow for quickest export.'
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        self.status = QLabel('Ready')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        layout.addWidget(self.progress)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.cancel = QPushButton('Close')
        row.addWidget(self.cancel)
        self.cancel.clicked.connect(self.stop)
        self.go = QPushButton('Export Video')
        self.go.setStyleSheet('QPushButton {background:#EBC451;color:#171717;font-weight:bold;padding:9px;border-radius:5px;}')
        row.addWidget(self.go)
        self.go.clicked.connect(self.start_or_open)

        self.proc = QProcess(self)
        self.proc.readyReadStandardOutput.connect(self.read)
        self.proc.readyReadStandardError.connect(self.errors)
        self.proc.finished.connect(self.export_finished)
        self.proc.errorOccurred.connect(self.error)
        self.buffer = ''
        self.err = ''
        self.temp = None
        self.job = None
        self.target = None
        self.cancelled = False
        self.phase = 'idle'

    def set_phase(self, phase):
        self.phase = phase
        idle = phase == 'idle'
        running = phase == 'rendering'
        self.path.setEnabled(idle)
        self.browse_button.setVisible(idle)
        self.browse_button.setEnabled(idle)
        self.optical.setEnabled(idle)
        self.flow_quality.setEnabled(idle and self.optical.isChecked())
        self.go.setVisible(not running)
        self.go.setEnabled(not running)
        self.go.setText('Open Folder' if phase == 'done' else 'Export Video')
        self.cancel.setText('Cancel' if running else 'Close')
        self.cancel.setEnabled(True)
        self.cancel.setDefault(running)
        self.go.setDefault(not running)

    def browse(self):
        if self.phase != 'idle':
            return
        path, _ = QFileDialog.getSaveFileName(
            self, 'Export video', self.path.text(), 'MP4 (*.mp4)')
        if path:
            self.path.setText(path)

    def start_or_open(self):
        if self.phase == 'done':
            self.open_folder()
        elif self.phase == 'idle':
            self.start()

    def open_folder(self):
        if self.target and self.target.is_file():
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.target.parent))):
                QMessageBox.warning(self, 'Open Folder', 'Could not open ' + str(self.target.parent))
        else:
            QMessageBox.warning(self, 'Open Folder', 'The exported file has moved or been deleted.')

    def start(self):
        if self.phase != 'idle' or self.proc.state() != QProcess.ProcessState.NotRunning:
            return
        self.temp = self.job = None
        try:
            validate(self.project)
            ffmpeg = shutil.which('ffmpeg')
            ffprobe = shutil.which('ffprobe')
            if not ffmpeg or not ffprobe:
                raise ValueError('Install FFmpeg and FFprobe and add them to PATH.')
            if not self.path.text().strip():
                raise ValueError('Choose an output file.')
            self.target = Path(self.path.text().strip()).expanduser().resolve().with_suffix('.mp4')
            sources = (list(self.project.get('clips', [])) +
                       [i for _, i in layers(self.project) if i.get('path')] +
                       self.project.get('media', []))
            if any(Path(c['path']).resolve() == self.target for c in sources if c.get('path')):
                raise ValueError('Choose a different file from the source video.')
            if self.target.exists() and QMessageBox.question(
                    self, 'Overwrite?', str(self.target)) != QMessageBox.StandardButton.Yes:
                return
            self.target.parent.mkdir(parents=True, exist_ok=True)
            self.temp = self.target.with_name('.export-' + uuid4().hex + '.mp4')
            self.job = self.temp.with_suffix('.json')
            optical = self.flow_quality.currentData() if self.optical.isChecked() else False
            self.job.write_text(json.dumps(dict(
                project=self.project, output=str(self.temp),
                ffmpeg=ffmpeg, ffprobe=ffprobe, optical=optical,
                fonts=list(LOADED_FONTS)), ensure_ascii=False), encoding='utf-8')
            cmd = [sys.executable,
                   str(Path(__file__).resolve().parents[1] / 'engine' / 'export_worker.py'),
                   str(self.job)]
            self.total = duration_ms(self.project) * 1000
        except Exception as e:
            self.cleanup()
            QMessageBox.warning(self, 'Export', str(e))
            return

        self.cancelled = False
        self.err = ''
        self.buffer = ''
        self.progress.setValue(0)
        self.set_phase('rendering')
        self.status.setText('Rendering video with Optical Flow…' if optical else 'Rendering video…')
        self.proc.start(cmd[0], cmd[1:])

    def read(self):
        self.buffer += bytes(self.proc.readAllStandardOutput()).decode(errors='replace')
        while '\n' in self.buffer:
            line, self.buffer = self.buffer.split('\n', 1)
            if line.startswith('out_time_us='):
                try:
                    progress = int(int(line.split('=')[1]) / self.total * 100)
                    self.progress.setValue(max(self.progress.value(), max(0, min(99, progress))))
                except (ValueError, ZeroDivisionError):
                    pass

    def errors(self):
        self.err = (self.err + bytes(self.proc.readAllStandardError()).decode(errors='replace'))[-5000:]

    def stop(self):
        if self.phase != 'rendering':
            self.reject()
            return
        if self.cancelled:
            return
        self.cancelled = True
        self.cancel.setEnabled(False)
        self.status.setText('Cancelling…')
        if self.proc.state() != QProcess.ProcessState.NotRunning:
            pid = self.proc.processId()
            if os.name == 'nt' and pid:
                # Kill the whole worker/FFmpeg tree so that rendering really stops.
                try:
                    subprocess.run(
                        ['taskkill', '/PID', str(pid), '/T', '/F'],
                        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                        timeout=5,
                    )
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self.proc.kill()
        else:
            self.export_finished(-1, QProcess.ExitStatus.CrashExit)

    def error(self, error):
        if error == QProcess.ProcessError.FailedToStart:
            self.export_finished(-1, QProcess.ExitStatus.CrashExit)

    def cleanup(self):
        for p in (self.job, self.temp):
            if p:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass

    def export_finished(self, code, status):
        if self.phase != 'rendering':
            return
        self.read()
        self.errors()
        try:
            if not self.cancelled and code == 0 and status == QProcess.ExitStatus.NormalExit:
                if not self.temp.is_file() or self.temp.stat().st_size == 0:
                    raise OSError('FFmpeg did not create a video file.')
                os.replace(self.temp, self.target)
                self.cleanup()
                self.progress.setValue(100)
                self.status.setText('Export completed: ' + str(self.target))
                self.set_phase('done')
                return
            self.status.setText(
                'Cancelled' if self.cancelled else
                'Export failed: ' + (self.err or self.proc.errorString()))
        except OSError as e:
            self.status.setText('Export failed: ' + str(e))
        self.cleanup()
        self.set_phase('idle')

    def closeEvent(self, event):
        if self.phase == 'rendering':
            self.stop()
            event.ignore()
        else:
            super().closeEvent(event)

    def reject(self):
        if self.phase == 'rendering':
            self.stop()
        else:
            super().reject()
