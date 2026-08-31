"""会议纪要网页界面：把各个 tab 组装成一个页面。

    uv run python -m app.ui_meet.ui_main
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import gradio as gr

from app.ui_meet.context import meeting_context
from app.ui_meet.tabs.note_taking_tab import NoteTakingTab
from app.ui_meet.tabs.speaker_annotation_tab import SpeakerAnnotationTab
from config.settings import PathConfig, RecordingConfig, SpeakerConfig, use_utf8_output


class MeetingUI:
    """The page. Every tab talks to the same `meeting_context`, so Start and
    Stop act on the same capture threads and both tabs read one library."""

    TITLE = "会议纪要"

    def __init__(self) -> None:
        self.note_taking_tab = NoteTakingTab()
        self.annotation_tab = SpeakerAnnotationTab()

    def build(self) -> gr.Blocks:
        with gr.Blocks(title=self.TITLE) as page:
            gr.Markdown(f"# {self.TITLE}")
            with gr.Tab(NoteTakingTab.LABEL):
                self.note_taking_tab.build()
            with gr.Tab(SpeakerAnnotationTab.LABEL):
                self.annotation_tab.build()

            # Wired after both tabs exist: finishing a meeting on the first
            # tab has to refresh the second tab's components.
            self.annotation_tab.wire()
            self.note_taking_tab.wire(self.annotation_tab)
            page.load(self.annotation_tab.refresh,
                      inputs=[self.annotation_tab.which],
                      outputs=self.annotation_tab.outputs)
        return page

    @staticmethod
    def allowed_paths() -> list[str]:
        """Directories the page may serve audio from.

        Gradio only serves files under the working directory, so a recording
        in output/ — or a voice sample in data/speakers/clips/ — is refused
        whenever the app starts from anywhere but the project root, which is
        what running `ui_main.py` directly from an IDE does. Allowing
        BASE_DIR covers every folder the page plays from at once.
        """
        return [str(PathConfig.BASE_DIR)]

    def launch(self, **kwargs) -> None:
        for directory in (PathConfig.MEETING_DIR, PathConfig.OUTPUT_DIR, SpeakerConfig.CLIPS_DIR):
            Path(directory).mkdir(parents=True, exist_ok=True)
        self.build().launch(
            server_name=kwargs.get("host", RecordingConfig.UI_HOST),
            server_port=kwargs.get("port", RecordingConfig.UI_PORT),
            inbrowser=kwargs.get("inbrowser", True),
            allowed_paths=self.allowed_paths(),
        )


def demo_ui() -> None:
    """Builds the whole page without launching, to catch layout errors."""
    print(f"录音目录: {meeting_context.meeting_dir}")
    print(f"纪要目录: {meeting_context.output_dir}")
    print(f"人员库  : {meeting_context.speaker_dir}")
    print(f"麦克风  : {meeting_context.default_microphone()}")
    print(f"扬声器  : {meeting_context.default_speaker()}")
    print(f"人员库  : {len(meeting_context.directory.names())} 人，"
          f"声纹 {len(meeting_context.directory.voices)} 条，"
          f"待确认 {len(meeting_context.directory.unconfirmed)} 条")

    ui = MeetingUI()
    ui.build()
    assert ui.note_taking_tab.annotation is ui.annotation_tab, "两个 tab 没接上"

    # Gradio refuses to serve audio outside the working directory, so every
    # folder the page plays from has to be declared — otherwise starting from
    # anywhere but the project root breaks playback.
    allowed = [Path(p).resolve() for p in ui.allowed_paths()]
    for label, folder in (("录音", PathConfig.MEETING_DIR),
                          ("纪要", PathConfig.OUTPUT_DIR),
                          ("声纹样本", SpeakerConfig.CLIPS_DIR)):
        covered = any(
            Path(folder).resolve() == root or root in Path(folder).resolve().parents
            for root in allowed
        )
        assert covered, f"{label}目录不在 allowed_paths 覆盖范围内：{folder}"
    print(f"allowed_paths OK: {', '.join(str(p) for p in allowed)}")
    print("页面构建 OK")
    print(f"\n启动: uv run python -m app.ui_meet.ui_main "
          f"(http://{RecordingConfig.UI_HOST}:{RecordingConfig.UI_PORT})")


def main() -> None:
    use_utf8_output()
    MeetingUI().launch()


if __name__ == "__main__":
    main()
