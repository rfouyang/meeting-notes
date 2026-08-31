"""Normalise any recording into the one audio format the models accept."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import json
import shutil
import subprocess

from config.settings import AudioConfig, PathConfig, use_utf8_output


class FFmpegMissing(RuntimeError):
    pass


class AudioHelper:
    """Transcode meeting recordings to 16kHz mono PCM via ffmpeg."""

    def __init__(self, cache_dir: Path = PathConfig.CACHE_DIR, **kwargs) -> None:
        self.cache_dir = Path(cache_dir)
        self.sample_rate = kwargs.get("sample_rate", AudioConfig.SAMPLE_RATE)
        self.channels = kwargs.get("channels", AudioConfig.CHANNELS)
        self.codec = kwargs.get("codec", AudioConfig.CODEC)

    @staticmethod
    def _require(tool: str) -> str:
        found = shutil.which(tool)
        if found:
            return found
        raise FFmpegMissing(
            f"找不到 {tool}。请先安装 ffmpeg：\n"
            f"  {AudioConfig.INSTALL_HINT}\n"
            f"如果已经装过，说明启动本程序的终端 / IDE 是在装之前打开的，"
            f"它继承了旧的 PATH —— 重启它即可。"
        )

    def duration(self, path: Path) -> float:
        """Length in seconds; 0.0 when ffprobe cannot read the file."""
        result = subprocess.run(
            [self._require("ffprobe"), "-v", "error", "-show_entries",
             "format=duration", "-of", "json", str(path)],
            capture_output=True, text=True, check=False,
        )
        if result.returncode != 0:
            return 0.0
        try:
            return float(json.loads(result.stdout)["format"]["duration"])
        except (KeyError, ValueError, json.JSONDecodeError):
            return 0.0

    def to_wav(self, source: Path, target: Path, **kwargs) -> Path:
        """Transcode source into target. Reuses target unless overwrite=True."""
        if target.exists() and not kwargs.get("overwrite", False):
            return target

        target.parent.mkdir(parents=True, exist_ok=True)
        command = [
            self._require("ffmpeg"), "-y", "-i", str(source),
            "-vn",                                  # drop any video track
            "-ac", str(self.channels),
            "-ar", str(self.sample_rate),
            "-c:a", self.codec,
            "-loglevel", "error",
            str(target),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise RuntimeError(f"ffmpeg 转码失败：\n{result.stderr.strip()}")
        return target

    def prepare(self, source: str | Path, **kwargs) -> tuple[Path, float]:
        """Return (wav path, duration seconds) for any supported recording."""
        source = Path(source).expanduser().resolve()
        if not source.exists():
            raise FileNotFoundError(f"音频文件不存在：{source}")
        if source.suffix.lower() not in AudioConfig.SUPPORTED_SUFFIXES:
            print(f"[warn] 未识别的扩展名 {source.suffix}，仍然尝试用 ffmpeg 处理")

        wav = self.cache_dir / f"{source.stem}.{self.sample_rate // 1000}k.wav"
        self.to_wav(source, wav, **kwargs)
        return wav, self.duration(wav)

    @staticmethod
    def format_timestamp(seconds: float) -> str:
        total = int(seconds)
        return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def demo_prepare(source: str | None = None) -> None:
    audio = AudioHelper()
    if not source:
        print("用法: uv run python -m util.audio_helper <录音文件>")
        print(f"ffmpeg: {shutil.which('ffmpeg') or '未在 PATH 中'}")
        return
    wav, seconds = audio.prepare(source)
    print(f"wav : {wav}")
    print(f"时长: {AudioHelper.format_timestamp(seconds)} ({seconds:.1f}s)")


def main() -> None:
    use_utf8_output()
    demo_prepare(sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
