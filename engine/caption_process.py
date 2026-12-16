import sys
import json
import traceback
import subprocess
import numpy as np
import os
import shutil

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

def send(event, value):

    print(
        json.dumps({
            "event": event,
            "value": value
        }),
        flush=True
    )

def decode_audio_ffmpeg(path, source_in=0, source_out=None):

    ffmpeg = shutil.which("ffmpeg")

    if not ffmpeg:
        raise RuntimeError(
            "FFmpeg is not installed or missing from PATH."
        )

    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel", "error",
        "-nostdin",
        "-ss", str(source_in / 1000),
        "-i", str(path),
        *(["-t", str((source_out - source_in) / 1000)] if source_out is not None else []),
        "-map", "0:a:0",
        "-vn",
        "-ac", "1",
        "-ar", "16000",
        "-f", "f32le",
        "pipe:1"
    ]

    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(
            subprocess,
            "CREATE_NO_WINDOW",
            0
        )
    )

    if result.returncode != 0:

        error = result.stderr.decode(
            "utf-8",
            errors="replace"
        )

        if "matches no streams" in error:
            return None

        raise RuntimeError(error)

    if not result.stdout:
        return None

    return np.frombuffer(
        result.stdout,
        dtype=np.float32
    ).copy()


def main():

    options = json.loads(sys.argv[1])

    sources = options["sources"]
    language = options["language"]
    model_size = options["model"]

    send("status", "Importing AI libraries...")
    send("progress", -1)

    from faster_whisper import WhisperModel

    send(
        "status",
        f"Loading {model_size} AI model..."
    )

    model = WhisperModel(
        model_size,
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        num_workers=1
    )

    send("progress", 5)

    paths = list(dict.fromkeys(
        (source["path"], source["in"], source["out"])
        for source in sources
    ))

    total = max(1, len(paths))

    cache = {}

    for index, (path, source_in, source_out) in enumerate(paths):
        cache_key = (path, source_in, source_out)

        send(
            "status",
            f"Recognizing speech ({index + 1}/{total})..."
        )

        send("status", "Extracting audio...")

        audio = decode_audio_ffmpeg(path, source_in, source_out)

        if audio is None or audio.size == 0:

            cache[cache_key] = []

            send(
                "status",
                "Skipping media without audio..."
            )

            send(
                "progress",
                5 + int((index + 1) / total * 90)
            )

            continue

        send("status", "Recognizing speech...")

        segments, info = model.transcribe(
            audio,
            language=language,
            task="transcribe",
            word_timestamps=True,
            vad_filter=False,
            beam_size=5,
            best_of=5,
            condition_on_previous_text=True
        )

        duration = max(info.duration, 0.001)

        words = []

        for segment in segments:

            for word in segment.words or []:

                text = word.word.strip()

                if not text:
                    continue

                words.append({
                    "text": text,
                    "start": source_in + round(word.start * 1000),
                    "end": source_in + round(word.end * 1000)
                })

            fraction = min(
                1,
                segment.end / duration
            )

            progress = 5 + int(
                (index + fraction)
                / total * 90
            )

            send(
                "progress",
                min(95, progress)
            )

        cache[cache_key] = words

        send(
            "progress",
            5 + int((index + 1) / total * 90)
        )

    send("status", "Preparing captions...")
    send("progress", 97)

    result = []

    for source in sources:

        words = cache[(source["path"], source["in"], source["out"])]

        source_in = source["in"]
        source_out = source["out"]
        timeline_start = source["start"]

        for word in words:

            start = max(
                source_in,
                word["start"]
            )

            end = min(
                source_out,
                word["end"]
            )

            if end <= start:
                continue

            result.append({
                "text": word["text"],

                "start": (
                    timeline_start
                    + start - source_in
                ),

                "end": (
                    timeline_start
                    + end - source_in
                )
            })

    result.sort(
        key=lambda word: word["start"]
    )

    send("progress", 99)
    send("completed", result)


if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        traceback.print_exc()

        send("failed", str(error))

        sys.exit(1)