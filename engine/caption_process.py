"""Speech-to-text subprocess for automatic captions."""
import sys
import json
import traceback
import subprocess
import numpy as np
import os
import shutil
import unicodedata

os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"

# Dedicated models for spoken Hindi, rather than translating to English.
HINDI_MODEL = "collabora/faster-whisper-small-hindi"
ROMAN_HINDI_MODEL = "MSpider3/whisper-hindi2hinglish-swift-ct2"


def send(event, value):
    print(json.dumps({"event": event, "value": value}), flush=True)


def normalize_language(language):
    value = str(language or "").strip().lower()
    if value in ("", "auto", "auto detect", "none"):
        return None
    if value in ("hindi", "हिंदी", "हिन्दी", "hin", "hi"):
        return "hi"
    if value in ("hi-roman", "hinglish", "roman hindi", "hi-latn"):
        return "hi-roman"
    if value == "english":
        return "en"
    return value


def model_spec(language, model_size):
    language = normalize_language(language)
    if language == "hi":
        return HINDI_MODEL, "Hindi-specialized Small", "hi", "~487 MB"
    if language == "hi-roman":
        # The Roman-language fine-tune uses the English language token as
        # its Roman-script mode. task must still be transcribe, not translate.
        return ROMAN_HINDI_MODEL, "Hinglish Swift (INT8)", "en", "~81 MB"
    model_size = model_size or "tiny"
    if model_size not in ("tiny", "base", "small"):
        raise ValueError(f"Unknown caption model: {model_size}")
    return model_size, model_size, language, None


def source_key(source):
    return (source["path"], int(source["in"]), int(source["out"]),
            max(0, int(source.get("audio_track", 0))))


def decode_audio_ffmpeg(path, source_in=0, source_out=None, audio_track=0):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is not installed or missing from PATH.")
    audio_track = max(0, int(audio_track))
    if source_out is not None and source_out <= source_in:
        return None
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", str(source_in / 1000), "-i", str(path),
        *(["-t", str((source_out - source_in) / 1000)]
          if source_out is not None else []),
        "-map", f"0:a:{audio_track}",
        "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1",
    ]
    result = subprocess.run(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode != 0:
        error = result.stderr.decode("utf-8", errors="replace")
        # Never substitute a different language track if selection is invalid.
        raise RuntimeError(
            f"Could not extract audio track {audio_track + 1} from "
            f"{os.path.basename(path)}. Select the correct audio track or "
            f"an audio-only clip. FFmpeg: {error.strip()}"
        )
    if not result.stdout:
        return None
    return np.frombuffer(result.stdout, dtype=np.float32).copy()


def has_script_letters(text, script):
    return any(script in unicodedata.name(ch, "")
               and unicodedata.category(ch).startswith("L")
               for ch in text)


def validate_hindi_script(text, language):
    if language not in ("hi", "hi-roman") or not text.strip():
        return
    if has_script_letters(text, "ARABIC"):
        raise RuntimeError(
            "The AI returned Urdu/Arabic script, not the requested Hindi "
            "output. Verify the selected audio track contains Hindi speech. "
            "No new captions were added."
        )
    if language == "hi" and not has_script_letters(text, "DEVANAGARI"):
        # Mixed Hindi and English is valid, but an entirely Latin result
        # is not a Devanagari caption.
        raise RuntimeError(
            "No Devanagari words were recognized. Verify the selected audio "
            "track contains Hindi speech, or choose Hinglish (Roman Hindi). "
            "No new captions were added."
        )
    if language == "hi-roman" and has_script_letters(text, "DEVANAGARI"):
        raise RuntimeError(
            "The Roman Hindi model returned Devanagari instead of Roman "
            "script. Try Hindi (Devanagari) or update faster-whisper. "
            "No new captions were added."
        )


def recognize(model, audio, requested_language, source_in, progress):
    language = normalize_language(requested_language)
    decode_language = "en" if language == "hi-roman" else language
    options = dict(
        language=decode_language, task="transcribe", word_timestamps=True,
        vad_filter=False, beam_size=5, best_of=5,
        condition_on_previous_text=True,
    )
    if language in ("hi", "hi-roman"):
        options.update(
            vad_filter=True,
            vad_parameters={
                "threshold": 0.35,
                "min_speech_duration_ms": 100,
                "min_silence_duration_ms": 600,
                "speech_pad_ms": 400,
            },
            condition_on_previous_text=False,
            temperature=0.0,
            initial_prompt=None,
            suppress_tokens=[-1],
        )
        send("status", "Recognizing spoken Hindi in " +
             ("Roman script..." if language == "hi-roman" else "Devanagari..."))
    else:
        send("status", "Recognizing speech...")

    segments, info = model.transcribe(audio, **options)
    detected = getattr(info, "language", None)
    if language in ("hi", "hi-roman") and detected not in (decode_language, None):
        raise RuntimeError(
            "The AI model did not accept the requested caption mode. "
            "Update faster-whisper and try again."
        )
    if language is None and detected:
        send("status", f"Detected language: {detected}. Recognizing speech...")

    duration = max(float(info.duration), 0.001)
    words = []
    for segment in segments:
        timed_words = []
        for word in segment.words or []:
            word_text = word.word.strip()
            if not word_text or word.start is None or word.end is None:
                continue
            start = source_in + round(word.start * 1000)
            end = source_in + round(word.end * 1000)
            if end > start:
                timed_words.append({"text": word_text, "start": start, "end": end})

        # Fine-tuned models may not provide reliable word timestamps.
        # Keep the actual recognized phrase using its segment timing if
        # the timestamps omit speech; do not invent word timings.
        if language in ("hi", "hi-roman"):
            segment_text = segment.text.strip()
            def compact(value):
                return "".join(value.split())
            if segment_text and compact(segment_text) != compact(
                "".join(word["text"] for word in timed_words)
            ):
                start = source_in + round(segment.start * 1000)
                end = source_in + round(segment.end * 1000)
                if end > start:
                    timed_words = [{"text": segment_text, "start": start, "end": end}]
        words.extend(timed_words)
        progress(min(1.0, max(0.0, segment.end / duration)))

    validate_hindi_script(" ".join(word["text"] for word in words), language)
    progress(1.0)
    return words


def main():
    options = json.loads(sys.argv[1])
    sources = options["sources"]
    language = normalize_language(options["language"])
    model_id, label, _, download_size = model_spec(language, options["model"])

    send("status", "Importing AI libraries...")
    send("progress", -1)
    try:
        from faster_whisper import WhisperModel
    except ImportError as error:
        raise RuntimeError(
            "faster-whisper is unavailable. Install it in the editor's "
            "Python environment: python -m pip install -U faster-whisper"
        ) from error

    note = f" (first use may download {download_size})" if download_size else ""
    send("status", f"Loading {label} AI model{note}...")
    try:
        model = WhisperModel(
            model_id, device="cpu", compute_type="int8",
            cpu_threads=2, num_workers=1,
        )
    except Exception as error:
        raise RuntimeError(
            f"Could not load {label} ({model_id}). Check the internet "
            f"connection on first use and available disk space. If needed, "
            f"update faster-whisper: python -m pip install -U faster-whisper. "
            f"Details: {error}"
        ) from error

    send("progress", 5)
    keys = list(dict.fromkeys(source_key(source) for source in sources))
    total = max(1, len(keys))
    cache = {}
    for index, key in enumerate(keys):
        path, source_in, source_out, audio_track = key
        send("status", f"Extracting audio track {audio_track + 1}: "
             f"{os.path.basename(path)} ({index + 1}/{total})")
        audio = decode_audio_ffmpeg(path, source_in, source_out, audio_track)
        if audio is None or audio.size == 0 or not np.any(audio):
            cache[key] = []
            send("status", "Skipping media without audible samples...")
            send("progress", 5 + int((index + 1) / total * 90))
            continue

        last_progress = [5 + int(index / total * 90)]
        def report_fraction(fraction):
            percent = min(95, 5 + int((index + fraction) / total * 90))
            if percent > last_progress[0]:
                last_progress[0] = percent
                send("progress", percent)

        cache[key] = recognize(model, audio, language, source_in, report_fraction)
        send("progress", 5 + int((index + 1) / total * 90))

    send("status", "Preparing captions...")
    send("progress", 97)
    result = []
    for source in sources:
        key = source_key(source)
        _, source_in, source_out, _ = key
        timeline_start = int(source["start"])
        for word in cache[key]:
            start = max(source_in, word["start"])
            end = min(source_out, word["end"])
            if end > start:
                result.append({
                    "text": word["text"],
                    "start": timeline_start + start - source_in,
                    "end": timeline_start + end - source_in,
                })
    result.sort(key=lambda word: word["start"])
    send("progress", 99)
    send("completed", result)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        traceback.print_exc()
        send("failed", str(error))
        sys.exit(1)
