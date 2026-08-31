"""Capture the microphone and the system output at the same time.

Technical layer only: enumerate devices, run two capture threads, hand back
raw float arrays. What to do with them — mixing, naming, where to save — is
business logic and lives in component/record.

System audio is captured through WASAPI loopback, which needs no virtual
cable and no extra tool.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import threading
import time
import wave

import numpy as np
import soundcard as sc

from config.settings import RecordingConfig, use_utf8_output


class AudioCaptureHelper:
    """Start/stop simultaneous capture of two sources."""

    MIC = "mic"
    SYSTEM = "system"

    def __init__(self, **kwargs) -> None:
        self.sample_rate = kwargs.get("sample_rate", RecordingConfig.SAMPLE_RATE)
        self.block_frames = kwargs.get("block_frames", RecordingConfig.BLOCK_FRAMES)
        self.join_timeout = kwargs.get("join_timeout", RecordingConfig.JOIN_TIMEOUT)
        self.mic_name = kwargs.get("mic_name")
        self.speaker_name = kwargs.get("speaker_name")
        # Live state while a capture is running.
        self.capturing = False
        self.started_at = None
        self.threads = []
        self.chunks = {self.MIC: [], self.SYSTEM: []}
        self.errors = {}

    # ---- devices ----------------------------------------------------------

    @staticmethod
    def list_microphones() -> list[str]:
        return [str(m.name) for m in sc.all_microphones(include_loopback=False)]

    @staticmethod
    def list_speakers() -> list[str]:
        return [str(s.name) for s in sc.all_speakers()]

    @staticmethod
    def default_microphone() -> str:
        return str(sc.default_microphone().name)

    @staticmethod
    def default_speaker() -> str:
        return str(sc.default_speaker().name)

    def _resolve_mic(self):
        return sc.get_microphone(self.mic_name) if self.mic_name else sc.default_microphone()

    def _resolve_loopback(self):
        """The system-output device, opened as a recording source."""
        name = self.speaker_name or str(sc.default_speaker().name)
        return sc.get_microphone(str(name), include_loopback=True)

    # ---- capture ----------------------------------------------------------

    def _capture(self, label: str, device, channels: int) -> None:
        """Append blocks until stop() clears the flag. Runs on its own thread."""
        try:
            with device.recorder(samplerate=self.sample_rate, channels=channels) as recorder:
                while self.capturing:
                    self.chunks[label].append(recorder.record(numframes=self.block_frames))
        except Exception as error:
            # One dead source must not take the other down — a missing mic
            # still leaves a usable recording of the far end, and vice versa.
            self.errors[label] = str(error)

    def start(self, **kwargs) -> bool:
        """False when a capture is already running."""
        if self.capturing:
            return False

        self.mic_name = kwargs.get("mic_name", self.mic_name)
        self.speaker_name = kwargs.get("speaker_name", self.speaker_name)
        self.chunks = {self.MIC: [], self.SYSTEM: []}
        self.errors = {}
        self.capturing = True
        self.started_at = time.time()

        sources = [
            (self.MIC, self._resolve_mic(), 1),
            (self.SYSTEM, self._resolve_loopback(), 2),
        ]
        self.threads = [
            threading.Thread(target=self._capture, args=source, daemon=True)
            for source in sources
        ]
        for thread in self.threads:
            thread.start()
        return True

    @property
    def elapsed(self) -> float:
        return time.time() - self.started_at if self.started_at else 0.0

    def stop(self) -> dict:
        """Return {mic, system: mono float arrays, seconds, errors}."""
        if not self.capturing:
            return {}
        self.capturing = False
        for thread in self.threads:
            thread.join(timeout=self.join_timeout)
        return {
            self.MIC: self.to_mono(self.chunks[self.MIC]),
            self.SYSTEM: self.to_mono(self.chunks[self.SYSTEM]),
            "seconds": self.elapsed,
            "errors": dict(self.errors),
        }

    # ---- buffers ----------------------------------------------------------

    @staticmethod
    def to_mono(chunks: list) -> np.ndarray:
        if not chunks:
            return np.zeros(0, dtype="float32")
        data = np.concatenate(chunks, axis=0)
        return data.mean(axis=1) if data.ndim > 1 else data

    @staticmethod
    def level(samples: np.ndarray) -> float:
        return float(np.sqrt((samples ** 2).mean())) if len(samples) else 0.0

    def write_wav(self, path: Path, mono: np.ndarray) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(self.sample_rate)
            handle.writeframes((mono * 32767).astype("<i2").tobytes())
        return path


def demo_capture(seconds: int = 5) -> None:
    capture = AudioCaptureHelper()
    print(f"麦克风: {capture.default_microphone()}")
    print(f"扬声器: {capture.default_speaker()}")
    print(f"\n采集 {seconds} 秒 —— 请说句话，并放点声音出来测系统录制…")

    capture.start()
    for remaining in range(seconds, 0, -1):
        print(f"  {remaining}…", end="", flush=True)
        time.sleep(1)
    print()

    result = capture.stop()
    for label in (capture.MIC, capture.SYSTEM):
        samples = result[label]
        level = capture.level(samples)
        note = "  <- 没声音" if level < 1e-4 else ""
        print(f"{label:7}: {len(samples) / capture.sample_rate:5.1f}s  电平 {level:.4f}{note}")
    if result["errors"]:
        print("错误:", result["errors"])


def main() -> None:
    use_utf8_output()
    demo_capture()


if __name__ == "__main__":
    main()
