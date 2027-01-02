import sys
import json

from pathlib import Path

from PySide6.QtCore import (
    QObject,
    Signal,
    QProcess
)


class TranscriptionWorker(QObject):

    progress = Signal(int)
    status = Signal(str)

    completed = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    finished = Signal()

    def __init__(
        self,
        sources,
        language=None,
        model_size="tiny",
        parent=None
    ):

        super().__init__(parent)

        self.options = {
            "sources": sources,
            "language": language,
            "model": model_size
        }

        self.buffer = ""
        self.error_buffer = ""

        self.is_cancelled = False
        self.has_result = False
        self.has_finished = False

        self.process = QProcess(self)

        self.process.setProcessChannelMode(
            QProcess.ProcessChannelMode.SeparateChannels
        )

        self.process.readyReadStandardOutput.connect(
            self.read_output
        )

        self.process.readyReadStandardError.connect(
            self.read_error
        )

        self.process.finished.connect(
            self.process_finished
        )

        self.process.errorOccurred.connect(
            self.process_error
        )

    def start(self):

        script = Path(
            __file__
        ).resolve().parent / "caption_process.py"

        self.status.emit(
            "Starting transcription..."
        )

        self.progress.emit(-1)

        self.process.setProgram(
            sys.executable
        )

        self.process.setArguments([
            "-u",
            str(script),
            json.dumps(self.options)
        ])

        self.process.start()

    def read_output(self):

        data = bytes(
            self.process.readAllStandardOutput()
        ).decode(
            "utf-8",
            errors="replace"
        )

        self.buffer += data

        while "\n" in self.buffer:

            line, self.buffer = (
                self.buffer.split("\n", 1)
            )

            line = line.strip()

            if not line:
                continue

            try:

                message = json.loads(line)

            except json.JSONDecodeError:

                print(line)
                continue

            if self.is_cancelled:
                continue

            event = message.get("event")
            value = message.get("value")

            if event == "progress":

                self.progress.emit(
                    int(value)
                )

            elif event == "status":

                self.status.emit(
                    str(value)
                )

            elif event == "completed":

                self.has_result = True
                self.completed.emit(value)

            elif event == "failed":

                self.has_result = True
                self.failed.emit(str(value))

    def read_error(self):

        data = bytes(
            self.process.readAllStandardError()
        ).decode(
            "utf-8",
            errors="replace"
        )

        self.error_buffer += data

        self.error_buffer = (
            self.error_buffer[-8000:]
        )

        print(data, end="")

    def isRunning(self):

        return (
            self.process.state()
            != QProcess.ProcessState.NotRunning
        )

    def cancel(self):

        if self.has_finished:
            return

        self.is_cancelled = True

        self.status.emit(
            "Stopping transcription..."
        )

        if self.isRunning():

            self.process.kill()

        else:

            self.finish_once()

    def process_finished(
        self,
        exit_code,
        exit_status
    ):

        self.read_output()
        self.read_error()

        self.finish_once()

    def process_error(self, error):

        if (
            error
            == QProcess.ProcessError.FailedToStart
        ):

            self.error_buffer = (
                self.process.errorString()
            )

            self.finish_once()

    def finish_once(self):

        if self.has_finished:
            return

        self.has_finished = True

        if self.is_cancelled:

            self.cancelled.emit()

        elif not self.has_result:

            self.failed.emit(
                self.error_buffer
                or "Transcription process stopped unexpectedly."
            )

        self.finished.emit()