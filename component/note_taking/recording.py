"""Record one meeting: both sides, mixed, filed under the meeting's name.

A meeting has two halves — what you say (microphone) and what everyone else
says (whatever the speakers are playing). Capturing only the mic gives a
transcript of one person talking to themselves, so both are recorded and
mixed here. The device-level work lives in util/audio_capture_helper.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import time

import numpy as np

from component.common.naming import meeting_folder_name
from config.settings import PathConfig, RecordingConfig, use_utf8_output
from util.audio_capture_helper import AudioCaptureHelper


class MeetingRecording:
    """Start/stop a meeting recording and save it ready for the pipeline."""

    def __init__(self, meeting_dir: Path = PathConfig.MEETING_DIR, **kwargs) -> None:
        # Raw audio, not a generated artefact — it goes under data/ so that
        # clearing output/ can never take a recording with it.
        self.meeting_dir = Path(kwargs.get("meeting_dir", meeting_dir))
        self.keep_tracks = kwargs.get("keep_tracks", RecordingConfig.KEEP_TRACKS)
        self.capture = AudioCaptureHelper(**kwargs)

    # ---- devices, passed through so the UI has one thing to talk to -------

    def list_microphones(self) -> list[str]:
        return self.capture.list_microphones()

    def list_speakers(self) -> list[str]:
        return self.capture.list_speakers()

    def default_microphone(self) -> str:
        return self.capture.default_microphone()

    def default_speaker(self) -> str:
        return self.capture.default_speaker()

    @property
    def recording(self) -> bool:
        return self.capture.capturing

    @property
    def elapsed(self) -> float:
        return self.capture.elapsed

    # ---- recording --------------------------------------------------------

    def start(self, **kwargs) -> str:
        return "录制中" if self.capture.start(**kwargs) else "已经在录了"

    @staticmethod
    def mix(mic: np.ndarray, system: np.ndarray) -> np.ndarray:
        """Sum both sides, padded to the longer one.

        Each side is halved so two loud speakers cannot clip: whisper cares
        about clarity rather than level, and clipping is not recoverable.
        """
        length = max(len(mic), len(system))
        if length == 0:
            return np.zeros(0, dtype="float32")
        buffer = np.zeros(length, dtype="float32")
        buffer[:len(mic)] += mic * 0.5
        buffer[:len(system)] += system * 0.5
        return np.clip(buffer, -1.0, 1.0)

    def stop(self, **kwargs) -> dict:
        """Stop, mix and write. Returns paths plus a per-side summary."""
        if not self.recording:
            return {"error": "当前没有在录制"}

        captured = self.capture.stop()
        mic, system = captured[self.capture.MIC], captured[self.capture.SYSTEM]
        if len(mic) == 0 and len(system) == 0:
            return {"error": f"两路都没录到数据。{captured['errors'] or ''}"}

        name = meeting_folder_name(kwargs.get("name"))
        folder = self.meeting_dir / name
        rate = self.capture.sample_rate
        target = self.capture.write_wav(folder / f"{name}.wav", self.mix(mic, system))

        result = {
            "path": target,
            "name": name,
            "seconds": captured["seconds"],
            "mic_seconds": len(mic) / rate,
            "system_seconds": len(system) / rate,
            "mic_level": self.capture.level(mic),
            "system_level": self.capture.level(system),
            "errors": captured["errors"],
        }
        if self.keep_tracks:
            # Separate tracks make it possible to tell later whether a garbled
            # passage came from your side or theirs.
            result["mic_path"] = self.capture.write_wav(folder / "track-mic.wav", mic)
            result["system_path"] = self.capture.write_wav(folder / "track-system.wav", system)
        return result


def demo_record(seconds: int = 5) -> None:
    recorder = MeetingRecording()
    print(f"麦克风: {recorder.default_microphone()}")
    print(f"扬声器: {recorder.default_speaker()}")
    print(f"\n开始录 {seconds} 秒 —— 请说句话，并放点声音出来测系统录制…")

    recorder.start()
    for remaining in range(seconds, 0, -1):
        print(f"  {remaining}…", end="", flush=True)
        time.sleep(1)
    print()

    result = recorder.stop(name="demo-recording")
    if "error" in result:
        print("失败:", result["error"])
        return

    print(f"\n文件  : {result['path']}")
    print(f"时长  : {result['seconds']:.1f}s")
    print(f"麦克风: {result['mic_seconds']:.1f}s  电平 {result['mic_level']:.4f}"
          f"{'  <- 没声音' if result['mic_level'] < 1e-4 else ''}")
    print(f"系统  : {result['system_seconds']:.1f}s  电平 {result['system_level']:.4f}"
          f"{'  <- 没声音（录制时没有音频在播就是正常的）' if result['system_level'] < 1e-4 else ''}")
    if result["errors"]:
        print("错误  :", result["errors"])


def main() -> None:
    use_utf8_output()
    demo_record()


if __name__ == "__main__":
    main()
