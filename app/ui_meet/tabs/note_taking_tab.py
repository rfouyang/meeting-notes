"""录制与纪要 tab：录一场会，然后一键出纪要。"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[3]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import gradio as gr

from app.ui_meet.context import meeting_context
from config.settings import use_utf8_output


class NoteTakingTab:
    """Record both sides of a meeting, then run it through the pipeline."""

    LABEL = "录制与纪要"
    INTRO = (
        "同时录麦克风和系统输出（对方的声音），存到 `output/`，"
        "再一键转成文字稿和会议纪要。音频和转写全程在本机，只有文字稿会发给模型。"
    )

    def __init__(self) -> None:
        # Set when a recording finishes; the notes step reads it.
        self.last_recording = None
        # Refreshed after a meeting, because a run files new voice samples.
        self.annotation = None

    # ---- handlers --------------------------------------------------------

    def start(self, mic_name: str, speaker_name: str, title: str) -> tuple:
        if meeting_context.recording:
            return "⏺ 已经在录了", gr.update(), gr.update(interactive=True)

        meeting_context.start_recording(mic_name=mic_name, speaker_name=speaker_name)
        return (
            f"⏺ **录制中** — {meeting_context.folder_name(title)}\n\n开完会点「停止录制」。",
            gr.update(interactive=False),
            gr.update(interactive=True),
        )

    def stop(self, title: str) -> tuple:
        result = meeting_context.stop_recording(name=title)
        if "error" in result:
            return (
                f"⚠️ {result['error']}",
                gr.update(interactive=True), gr.update(interactive=False),
                None, gr.update(interactive=False),
            )

        self.last_recording = result["path"]
        lines = [
            f"✅ **已保存** `{result['path']}`",
            "",
            f"- 时长：{meeting_context.format_timestamp(result['seconds'])}",
            f"- 麦克风：{result['mic_seconds']:.0f}s，电平 {result['mic_level']:.4f}"
            + ("  ⚠️ 几乎没有声音，检查麦克风是否选对/静音" if result["mic_level"] < 1e-4 else ""),
            f"- 系统声音：{result['system_seconds']:.0f}s，电平 {result['system_level']:.4f}"
            + ("  ⚠️ 几乎没有声音，检查是否选对了正在出声的扬声器"
               if result["system_level"] < 1e-4 else ""),
        ]
        if result.get("errors"):
            lines.append(f"- 采集错误：{result['errors']}")
        return (
            "\n".join(lines),
            gr.update(interactive=True), gr.update(interactive=False),
            str(result["path"]), gr.update(interactive=True),
        )

    def load_file(self, uploaded: str | None) -> tuple:
        """Take an existing recording instead of making one.

        Same downstream path as a fresh recording — it just skips step 1.
        """
        if not uploaded:
            self.last_recording = None
            return "准备就绪。", None, gr.update(interactive=False)

        source = Path(uploaded)
        if source.suffix.lower() not in meeting_context.supported_audio_suffixes():
            return (
                f"⚠️ 不支持的格式 `{source.suffix}`。支持："
                f"{'、'.join(sorted(meeting_context.supported_audio_suffixes()))}",
                None, gr.update(interactive=False),
            )

        self.last_recording = str(source)
        return (
            f"📂 **已载入** `{source.name}`\n\n直接点「生成纪要」即可；"
            f"填了会议主题就用它命名输出目录。",
            str(source), gr.update(interactive=True),
        )

    def make_notes(self, title: str, speakers: int, no_diarize: bool, which: str,
                   progress=gr.Progress()):
        refresh = self.annotation.refresh(which)
        if meeting_context.recording:
            return "还在录制中，先点「停止录制」。", None, *refresh
        if not self.last_recording or not Path(self.last_recording).exists():
            return "还没有录音 —— 先录一段，或在下面选一个已有文件。", None, *refresh

        progress(0.1, desc="转写中（首次会加载模型，稍慢）…")
        try:
            result = meeting_context.process(
                self.last_recording,
                title=title or None,
                # A chosen file lands wherever it lives; name its output folder
                # after the meeting title so it sits with everything else.
                out=str(meeting_context.output_dir / meeting_context.folder_name(title))
                if title else None,
                num_speakers=int(speakers) if speakers and not no_diarize else None,
                no_diarize=no_diarize,
            )
        except Exception as error:
            # The page is the only surface here, so a failure has to be
            # readable in it rather than only in the terminal.
            return f"⚠️ 生成失败：{error}", None, *self.annotation.refresh(which)

        progress(1.0, desc="完成")
        return (
            Path(result["notes"]).read_text(encoding="utf-8"),
            str(result["notes"]),
            *self.annotation.refresh(which),
        )

    # ---- layout ----------------------------------------------------------

    def build(self) -> None:
        gr.Markdown(self.INTRO)
        with gr.Row():
            self.title = gr.Textbox(label="会议主题", placeholder="留空则用时间戳命名",
                                    lines=1, scale=2)
            self.mic = gr.Dropdown(label="麦克风", choices=meeting_context.microphones(),
                                   value=meeting_context.default_microphone(), scale=2)
            self.speaker = gr.Dropdown(label="扬声器（录对方声音的来源）",
                                       choices=meeting_context.speakers(),
                                       value=meeting_context.default_speaker(), scale=2)
        with gr.Row():
            self.start_button = gr.Button("⏺ 开始录制", variant="primary")
            self.stop_button = gr.Button("⏹ 停止录制", interactive=False)

        self.status = gr.Markdown("准备就绪。")
        self.audio = gr.Audio(label="录音回放", type="filepath", interactive=False)

        gr.Markdown("**或者**：不用现场录，直接选一个已有的录音文件。")
        self.upload = gr.File(
            label="选择录音文件",
            file_types=sorted(meeting_context.supported_audio_suffixes()),
            type="filepath",
        )

        gr.Markdown("---\n### 生成纪要")
        with gr.Row():
            self.speakers = gr.Number(label="说话人数（知道就填，分离会准很多）",
                                      value=2, precision=0, minimum=1, maximum=20)
            self.no_diarize = gr.Checkbox(label="跳过说话人分离", value=False)
            self.notes_button = gr.Button("生成纪要", variant="primary", interactive=False)

        self.notes = gr.Markdown()
        self.notes_file = gr.File(label="notes.md")

    def wire(self, annotation) -> None:
        """Finishing a meeting adds voice samples, so the annotate tab is
        refreshed in the same event."""
        self.annotation = annotation
        self.start_button.click(
            self.start, inputs=[self.mic, self.speaker, self.title],
            outputs=[self.status, self.start_button, self.stop_button],
        )
        self.stop_button.click(
            self.stop, inputs=[self.title],
            outputs=[self.status, self.start_button, self.stop_button,
                     self.audio, self.notes_button],
        )
        self.upload.change(
            self.load_file, inputs=[self.upload],
            outputs=[self.status, self.audio, self.notes_button],
        )
        self.notes_button.click(
            self.make_notes,
            inputs=[self.title, self.speakers, self.no_diarize, annotation.which],
            outputs=[self.notes, self.notes_file, *annotation.outputs],
        )


def demo_load_file() -> None:
    """Choosing an existing recording, without touching the microphone."""
    import tempfile
    import wave

    tab = NoteTakingTab()
    workdir = Path(tempfile.mkdtemp(prefix="load-file-"))
    recording = workdir / "上周周会.wav"
    with wave.open(str(recording), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * 16000)

    message, audio, button = tab.load_file(str(recording))
    print(message.splitlines()[0])
    assert tab.last_recording == str(recording)
    assert audio == str(recording) and button["interactive"] is True

    # A format ffmpeg was never going to accept is refused up front, rather
    # than failing several slow steps later.
    message, audio, button = tab.load_file(str(workdir / "笔记.txt"))
    assert tab.last_recording == str(recording), "被拒的文件不该覆盖已载入的"
    assert audio is None and button["interactive"] is False
    print(message.split("。")[0] + "。")

    # Clearing the picker goes back to the initial state.
    message, audio, button = tab.load_file(None)
    assert tab.last_recording is None and button["interactive"] is False
    print(f"清空后: {message}")

    import shutil
    shutil.rmtree(workdir, ignore_errors=True)
    print("选择已有录音 OK")


def demo_record_tab() -> None:
    """Builds the tab without launching a server or touching the microphone."""
    from app.ui_meet.tabs.speaker_annotation_tab import SpeakerAnnotationTab

    tab, annotation = NoteTakingTab(), SpeakerAnnotationTab()
    print(f"麦克风: {meeting_context.default_microphone()}")
    print(f"扬声器: {meeting_context.default_speaker()}")
    print(f"录音   : {meeting_context.meeting_dir}")
    print(f"纪要   : {meeting_context.output_dir}")

    with gr.Blocks():
        tab.build()
        annotation.build()
        annotation.wire()
        tab.wire(annotation)
    assert tab.annotation is annotation, "两个 tab 没接上"
    print("会议记录 tab 构建 OK")


def main() -> None:
    use_utf8_output()
    demo_load_file()
    demo_record_tab()


if __name__ == "__main__":
    main()
