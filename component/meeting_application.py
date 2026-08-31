"""会议助手：一场会从录制到纪要的完整业务接口，也是命令行入口。

The one object that owns a meeting end to end — recording it, running it
through the pipeline, and the people library that names its speakers. Both
the web UI and the command line drive this same object, so neither surface
carries business rules of its own.

    uv run python -m component.meeting_application run 会议录音.m4a --speakers 4
    uv run python -m component.meeting_application notes output/xxx/transcript.md
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import argparse

from component.common import formatting
from component.common.naming import meeting_folder_name, parse_speaker_names
from component.note_taking.service import NoteTakingService
from component.note_taking.recording import MeetingRecording
from component.speaker_annotation.service import SpeakerAnnotationService
from config.settings import (
    AudioConfig, OpenAIConfig, PathConfig, TranscribeConfig, use_utf8_output,
)


class MeetingApplication:
    """会议助手对外的全部能力。

    Everything a caller can ask for lives here — the UI holds one of these
    and calls it, so no business decision has to be repeated in the
    interface layer.
    """

    def __init__(self, **kwargs) -> None:
        # One library, shared with note taking. Two instances would drift:
        # the run would file new samples that the UI could not see until it
        # reloaded from disk.
        self.directory = SpeakerAnnotationService(**kwargs)
        self.recorder = MeetingRecording(**kwargs)
        self.note_taking = NoteTakingService(directory=self.directory, **kwargs)

    # ---- recording --------------------------------------------------------

    @property
    def recording(self) -> bool:
        return self.recorder.recording

    @property
    def meeting_dir(self) -> Path:
        """录音存这里。不可再生，任何清理都不许碰。"""
        return self.recorder.meeting_dir

    @property
    def speaker_dir(self) -> Path:
        """人员库与声纹样本。同上。"""
        return PathConfig.SPEAKER_DIR

    @property
    def output_dir(self) -> Path:
        """文字稿与纪要。"""
        return self.note_taking.output_dir

    def microphones(self) -> list[str]:
        return self.recorder.list_microphones()

    def speakers(self) -> list[str]:
        return self.recorder.list_speakers()

    def default_microphone(self) -> str:
        return self.recorder.default_microphone()

    def default_speaker(self) -> str:
        return self.recorder.default_speaker()

    def start_recording(self, **kwargs) -> str:
        return self.recorder.start(**kwargs)

    def stop_recording(self, **kwargs) -> dict:
        return self.recorder.stop(**kwargs)

    # ---- processing -------------------------------------------------------

    def process(self, source: str | Path, **kwargs) -> dict:
        """Recording -> transcript (-> notes). Returns both paths."""
        return self.note_taking.run(source, **kwargs)

    def rerun_notes(self, transcript: str | Path, **kwargs) -> Path:
        """Regenerate notes from an edited transcript, skipping transcription."""
        return self.note_taking.rerun_notes(transcript, **kwargs)

    # ---- presentation rules the UI needs ----------------------------------

    @staticmethod
    def format_timestamp(seconds: float) -> str:
        return formatting.format_timestamp(seconds)

    @staticmethod
    def folder_name(title: str | None) -> str:
        return meeting_folder_name(title)

    @staticmethod
    def supported_audio_suffixes() -> set[str]:
        """Formats an existing recording may be handed to us in."""
        return set(AudioConfig.SUPPORTED_SUFFIXES)

    # ---- command line -----------------------------------------------------

    @staticmethod
    def build_parser() -> argparse.ArgumentParser:
        parser = argparse.ArgumentParser(
            prog="meeting-notes", description="会议录音 -> 文字稿 -> 会议纪要"
        )
        commands = parser.add_subparsers(dest="command", required=True)

        run = commands.add_parser("run", help="完整流程：转码 -> 转写 -> 说话人分离 -> 纪要")
        run.add_argument("audio", help="会议录音文件（mp3/m4a/wav/mp4…）")
        run.add_argument("--out", help="输出目录，默认 output/<文件名>/")
        run.add_argument("--title", help="会议主题，会作为上下文给到模型")
        run.add_argument("--language", help="音频语言，如 zh / en。默认自动检测")
        run.add_argument("--whisper-model", help=f"转写模型，默认 {TranscribeConfig.MODEL}")
        run.add_argument("--speakers", type=int, help="确切的说话人数（知道就填，准确率明显更高）")
        run.add_argument("--min-speakers", type=int, help="说话人数下限")
        run.add_argument("--max-speakers", type=int, help="说话人数上限")
        run.add_argument("--names", help="SPEAKER_00=张三,SPEAKER_01=李四 或一个 JSON 文件路径")
        run.add_argument("--no-diarize", action="store_true", help="跳过说话人分离")
        run.add_argument("--transcript-only", action="store_true", help="只出文字稿，不调大模型")
        run.add_argument("--llm-model", help=f"总结用的模型，默认 {OpenAIConfig.MODEL}")
        run.add_argument("--no-cache", action="store_true", help="忽略转码/转写缓存，全部重跑")

        notes = commands.add_parser("notes", help="基于已有文字稿重新生成纪要")
        notes.add_argument("transcript", help="transcript.md 路径")
        notes.add_argument("--out", help="输出文件，默认与文字稿同目录的 notes.md")
        notes.add_argument("--title", help="会议主题")
        notes.add_argument("--llm-model", help=f"默认 {OpenAIConfig.MODEL}")
        return parser

    @staticmethod
    def application_kwargs(args: argparse.Namespace) -> dict:
        """Only what was actually set, so config defaults still apply.

        The two model flags stay distinct — one picks the local whisper
        weights, the other the OpenAI model.
        """
        mapping = {
            "title": args.title,
            "llm_model": getattr(args, "llm_model", None),
            "whisper_model": getattr(args, "whisper_model", None),
            "language": getattr(args, "language", None),
        }
        return {key: value for key, value in mapping.items() if value}

    @classmethod
    def run_cli(cls, argv: list[str] | None = None) -> int:
        args = cls.build_parser().parse_args(argv)
        kwargs = cls.application_kwargs(args)
        application = cls(**kwargs)

        if args.command == "notes":
            application.rerun_notes(args.transcript, out=args.out, **kwargs)
            return 0

        result = application.process(
            args.audio,
            out=args.out,
            names=parse_speaker_names(args.names),
            num_speakers=args.speakers,
            min_speakers=args.min_speakers,
            max_speakers=args.max_speakers,
            no_diarize=args.no_diarize,
            transcript_only=args.transcript_only,
            overwrite=args.no_cache,
            **kwargs,
        )
        if result["notes"] is None:
            print("\n下一步：确认说话人对应关系后用 --names 重跑，或直接执行：")
            print(f'  uv run python -m component.meeting_application '
                  f'notes "{result["transcript"]}"')
        return 0


def demo_application() -> None:
    """Offline checks: argument wiring and shared state. No audio, no API."""
    parser = MeetingApplication.build_parser()

    args = parser.parse_args(
        ["run", "a.m4a", "--speakers", "4", "--title", "排期评审", "--transcript-only"]
    )
    assert args.speakers == 4 and args.transcript_only and args.title == "排期评审"
    assert MeetingApplication.application_kwargs(args) == {"title": "排期评审"}

    # The two model flags must not collapse into one key.
    args = parser.parse_args(
        ["run", "a.m4a", "--whisper-model", "medium", "--llm-model", "gpt-5-mini"]
    )
    assert MeetingApplication.application_kwargs(args) == {
        "whisper_model": "medium", "llm_model": "gpt-5-mini"
    }, MeetingApplication.application_kwargs(args)

    args = parser.parse_args(["notes", "t.md", "--llm-model", "gpt-5-mini"])
    assert MeetingApplication.application_kwargs(args) == {"llm_model": "gpt-5-mini"}
    print("参数解析 OK")

    assert parse_speaker_names("SPEAKER_00=张三,SPEAKER_01=李四") == {
        "SPEAKER_00": "张三", "SPEAKER_01": "李四"
    }
    try:
        parse_speaker_names("乱写")
    except ValueError as error:
        print(f"坏格式正确报错: {error}")
    else:
        raise AssertionError("坏格式应该报错")

    application = MeetingApplication()
    assert application.note_taking.directory is application.directory, "人员库必须是同一个实例"
    print(f"人员库共享 OK（{len(application.directory.names())} 人，"
          f"{len(application.directory.voices)} 条声纹）")


def main() -> None:
    """With arguments this is the command line; without, it self-tests."""
    use_utf8_output()
    if len(sys.argv) > 1:
        raise SystemExit(MeetingApplication.run_cli())
    demo_application()


if __name__ == "__main__":
    main()
