"""会议记录的编排：录音 -> 识别人物 -> 转文字 -> 做总结。

Each step owns its own work — including the technical helper it needs — so
this module only decides the order, feeds one step's output to the next, and
writes the results out.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from datetime import datetime

from component.common.formatting import format_timestamp
from component.common.types import Utterance
from component.note_taking.identification import SpeakerIdentification
from component.note_taking.summary import MeetingSummarizer
from component.note_taking.transcription import MeetingTranscription
from component.speaker_annotation.service import SpeakerAnnotationService
from config.settings import OpenAIConfig, PathConfig, use_utf8_output
from util.audio_helper import AudioHelper


class NoteTakingService:
    """Run the four steps. Audio and transcription stay local; only the
    finished transcript is sent to OpenAI."""

    def __init__(self, **kwargs) -> None:
        self.cache_dir = Path(kwargs.get("cache_dir", PathConfig.CACHE_DIR))
        self.output_dir = Path(kwargs.get("output_dir", PathConfig.OUTPUT_DIR))
        # Shared input prep: both step 2 and step 3 read the same 16k wav.
        self.audio = AudioHelper(cache_dir=self.cache_dir)

        # --- step 2, 识别人物 ---
        # The caller passes its directory in when it also shows it in a UI —
        # two instances would drift, with samples filed here invisible there
        # until a reload.
        self.directory = kwargs.get("directory") or SpeakerAnnotationService(**kwargs)
        self.identification = SpeakerIdentification(
            self.directory, **{k: v for k, v in kwargs.items() if k != "directory"}
        )

        # --- step 3, 转文字 ---
        self.transcription = MeetingTranscription(cache_dir=self.cache_dir, **kwargs)

        # --- step 4, 做总结 ---
        # Built on demand: the transcript-only path must not need an API key.
        self.summarizer = None
        self.summarizer_kwargs = {
            "model": kwargs.get("llm_model", OpenAIConfig.MODEL),
            **{k: v for k, v in kwargs.items()
               if k in {"api_key", "base_url", "chunk_token_limit"}},
        }

    def _summarizer(self) -> MeetingSummarizer:
        if self.summarizer is None:
            self.summarizer = MeetingSummarizer(**self.summarizer_kwargs)
        return self.summarizer

    def build_meta(self, source: Path, duration: float, utterances: list[Utterance],
                   **kwargs) -> str:
        """Context the model gets alongside the transcript."""
        transcription = self.transcription
        lines = []
        if kwargs.get("title"):
            lines.append(f"- 会议主题（用户提供）：{kwargs['title']}")
        lines += [
            f"- 文件：{source.name}",
            f"- 时长：{format_timestamp(duration)}",
            f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}",
        ]
        stats = transcription.speaker_stats(utterances)
        if len(stats) > 1:
            lines.append("- 发言分布：" + "；".join(
                f"{name} {format_timestamp(seconds)}（{count} 次）"
                for name, seconds, count in stats
            ))
        return "\n".join(lines)

    def run(self, source: str | Path, **kwargs) -> dict:
        """Return {'transcript': Path, 'notes': Path | None}."""
        source = Path(source)
        out_dir = Path(kwargs.get("out") or self.output_dir / source.stem)
        transcription = self.transcription

        wav, duration = self.audio.prepare(source, overwrite=kwargs.get("overwrite", False))
        print(f"[audio] {wav.name}  时长 {format_timestamp(duration)}", flush=True)

        # step 2 -> who spoke when, and which of them we know
        turns, names = self.identification.run(wav, meeting=source.stem, **kwargs)

        # step 3 -> the transcript those names land in
        utterances, transcript_path = transcription.run(
            wav, source.stem, duration, turns, out_dir, **{**kwargs, "names": names}
        )
        print(f"[out] 文字稿 -> {transcript_path}", flush=True)
        for name, seconds, count in transcription.speaker_stats(utterances):
            print(f"       {name}: {format_timestamp(seconds)} / {count} 次发言")

        if kwargs.get("transcript_only"):
            return {"transcript": transcript_path, "notes": None}

        # step 4 -> the notes
        meta = self.build_meta(source, duration, utterances, **kwargs)
        notes = self._summarizer().summarize(transcription.to_markdown(utterances), meta)
        notes_path = out_dir / "notes.md"
        notes_path.write_text(notes, encoding="utf-8")
        print(f"[out] 会议纪要 -> {notes_path}", flush=True)
        return {"transcript": transcript_path, "notes": notes_path}

    def rerun_notes(self, transcript_path: str | Path, **kwargs) -> Path:
        """Regenerate notes from an edited transcript, skipping steps 2 and 3.

        Used after fixing recognition errors or renaming speakers by hand.
        """
        transcript_path = Path(transcript_path)
        meta_lines = []
        if kwargs.get("title"):
            meta_lines.append(f"- 会议主题（用户提供）：{kwargs['title']}")
        meta_lines += [
            f"- 来源文字稿：{transcript_path.name}",
            f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}",
        ]

        notes = self._summarizer().summarize(
            transcript_path.read_text(encoding="utf-8"), "\n".join(meta_lines)
        )
        notes_path = Path(kwargs.get("out") or transcript_path.with_name("notes.md"))
        notes_path.write_text(notes, encoding="utf-8")
        print(f"[out] 会议纪要 -> {notes_path}", flush=True)
        return notes_path


def demo_run(source: str | None = None) -> None:
    service = NoteTakingService()
    if not source:
        print("用法: uv run python -m component.note_taking.service <录音文件> [说话人数]")
        print(f"缓存: {service.cache_dir}")
        print(f"输出: {service.output_dir}")
        # Each step must own its technical helper — the orchestrator holds none.
        assert service.identification.diarizer is not None, "识别人物应自带说话人分离"
        assert service.transcription.recogniser is not None, "转文字应自带语音识别"
        assert not hasattr(service, "whisper") and not hasattr(service, "diarizer"), \
            "编排层不该直接持有技术封装"
        print("四步归属 OK")
        return

    speakers = int(sys.argv[2]) if len(sys.argv) > 2 else None
    print(NoteTakingService().run(source, num_speakers=speakers))


def main() -> None:
    use_utf8_output()
    demo_run(sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
