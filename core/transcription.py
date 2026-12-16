from faster_whisper import WhisperModel


class TranscriptionEngine:

    def __init__(self, model_size="base"):

        self.model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            cpu_threads=2,
            num_workers=1
        )

    def transcribe(
        self,
        path,
        language=None,
        progress=None,
        cancelled=None
    ):

        segments, info = self.model.transcribe(
            path,
            language=language,
            task="transcribe",
            word_timestamps=True,
            vad_filter=True,
            beam_size=3,
            condition_on_previous_text=False
        )

        duration = max(info.duration, 0.001)

        words = []

        for segment in segments:

            if cancelled and cancelled():
                return None

            for word in segment.words or []:

                text = word.word.strip()

                if not text:
                    continue

                words.append({
                    "text": text,
                    "start": round(word.start * 1000),
                    "end": round(word.end * 1000)
                })

            if progress:

                progress(
                    min(100, int(
                        segment.end / duration * 100
                    ))
                )

        return {
            "language": info.language,
            "duration": round(info.duration * 1000),
            "words": words
        }