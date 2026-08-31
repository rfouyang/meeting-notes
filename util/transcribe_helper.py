"""Local speech-to-text with faster-whisper. Audio never leaves the machine."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from typing import TypedDict
import time

from config.settings import PathConfig, TranscribeConfig, use_utf8_output


class Segment(TypedDict):
    """One chunk of recognised speech — what transcribe() hands back.

    Defined here rather than in a shared types module so a caller that uses
    this helper gets the shape from the same import.
    """

    start: float
    end: float
    text: str


class TranscribeHelper:
    """Transcribe a wav into timestamped segments."""

    def __init__(
        self,
        model: str = TranscribeConfig.MODEL,
        language: str | None = TranscribeConfig.LANGUAGE,
        **kwargs,
    ) -> None:
        self.model_size = model
        self.language = language
        self.device, self.compute_type = self._resolve_device(
            kwargs.get("device", TranscribeConfig.DEVICE),
            kwargs.get("compute_type", TranscribeConfig.COMPUTE_TYPE),
        )
        self.beam_size = kwargs.get("beam_size", TranscribeConfig.BEAM_SIZE)
        self.vad_silence_ms = kwargs.get("vad_silence_ms", TranscribeConfig.VAD_SILENCE_MS)
        # Text shown to the model before it starts, to bias it towards names
        # it would otherwise never produce. The caller decides the content —
        # this layer only knows whisper takes such a hint.
        self.initial_prompt = kwargs.get("initial_prompt") or None
        self.model_dir = Path(kwargs.get("model_dir", PathConfig.MODEL_DIR)) / "whisper"
        # Loading weights costs ~10s, so hold the model across calls.
        self.model = None
        self.detected_language = None

    @staticmethod
    def _resolve_device(device: str, compute_type: str) -> tuple[str, str]:
        if device == "auto":
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"
        if not compute_type:
            compute_type = "float16" if device == "cuda" else "int8"
        return device, compute_type

    def load(self) -> None:
        if self.model is not None:
            return
        try:
            from faster_whisper import WhisperModel
        except ImportError as error:
            raise ImportError("缺少 faster-whisper，执行 uv sync 安装依赖") from error

        self.model_dir.mkdir(parents=True, exist_ok=True)
        print(
            f"[whisper] 加载模型 {self.model_size} "
            f"({self.device}/{self.compute_type}) <- {self.model_dir}…",
            flush=True,
        )
        self.model = WhisperModel(
            self.model_size,
            device=self.device,
            compute_type=self.compute_type,
            download_root=str(self.model_dir),
        )

    def transcribe(self, wav: Path, **kwargs) -> list[Segment]:
        """duration= enables the progress line."""
        self.load()
        started = time.time()
        segment_iter, info = self.model.transcribe(
            str(wav),
            language=self.language,
            beam_size=self.beam_size,
            initial_prompt=self.initial_prompt,
            vad_filter=True,                                    # skip silence; big speedup
            vad_parameters={"min_silence_duration_ms": self.vad_silence_ms},
            condition_on_previous_text=False,                   # curbs the repetition loop
        )
        self.detected_language = info.language
        print(
            f"[whisper] 语言={info.language} (置信度 {info.language_probability:.2f})",
            flush=True,
        )

        total = kwargs.get("duration", 0.0) or getattr(info, "duration", 0.0) or 0.0
        segments: list[Segment] = []
        for segment in segment_iter:
            text = segment.text.strip()
            if not text:
                continue
            segments.append({"start": segment.start, "end": segment.end, "text": text})
            if total:
                percent = min(segment.end / total * 100, 100)
                sys.stdout.write(
                    f"\r[whisper] {percent:5.1f}%  已用时 {time.time() - started:5.0f}s"
                    f"  段数 {len(segments)}"
                )
                sys.stdout.flush()

        if total:
            sys.stdout.write("\n")
        print(f"[whisper] 完成：{len(segments)} 段，耗时 {time.time() - started:.0f}s", flush=True)
        return segments


def demo_transcribe(source: str | None = None) -> None:
    from util.audio_helper import AudioHelper

    if not source:
        helper = TranscribeHelper()
        print("用法: uv run python -m util.transcribe_helper <录音文件>")
        print(f"当前设置: {helper.model_size} on {helper.device}/{helper.compute_type}")
        return

    wav, seconds = AudioHelper().prepare(source)
    segments = TranscribeHelper().transcribe(wav, duration=seconds)
    for segment in segments[:10]:
        stamp = AudioHelper.format_timestamp(segment["start"])
        print(f"[{stamp}] {segment['text']}")


def main() -> None:
    use_utf8_output()
    demo_transcribe(sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
