"""Pre-download the local model weights into model/.

Run this once after `uv sync` so the first real meeting does not stall for
several GB of downloads midway through the pipeline:

    uv run python -m model.download_models
    uv run python -m model.download_models --whisper medium
    uv run python -m model.download_models --only whisper
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import argparse
import shutil

from config.settings import DiarizeConfig, PathConfig, TranscribeConfig, use_utf8_output
from util.diarize_helper import DiarizationUnavailable, DiarizeHelper
from util.transcribe_helper import TranscribeHelper


class ModelDownloader:
    """Fetch whisper and pyannote weights, then report what landed on disk."""

    def __init__(self, whisper_model: str = TranscribeConfig.MODEL, **kwargs) -> None:
        self.whisper_model = whisper_model
        self.diarize_model = kwargs.get("diarize_model", DiarizeConfig.MODEL)
        self.model_dir = PathConfig.MODEL_DIR
        # Downloading must not depend on a GPU being free, and CPU int8 loads
        # the same files the GPU run will reuse.
        self.device = kwargs.get("device", "cpu")

    @staticmethod
    def folder_size(path) -> float:
        """Size in MB of everything under path."""
        if not path.exists():
            return 0.0
        total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
        return total / 1024 / 1024

    def download_whisper(self) -> bool:
        print(f"\n=== whisper: {self.whisper_model} ===", flush=True)
        try:
            helper = TranscribeHelper(
                model=self.whisper_model, device=self.device, compute_type="int8"
            )
            helper.load()
            print(f"[ok] {helper.model_dir} ({self.folder_size(helper.model_dir):.0f} MB)")
            return True
        except Exception as error:
            print(f"[fail] {error}")
            return False

    def download_diarize(self) -> bool:
        print(f"\n=== pyannote: {self.diarize_model} ===", flush=True)
        helper = DiarizeHelper(model=self.diarize_model)
        try:
            helper.load()
            print(f"[ok] {helper.model_dir} ({self.folder_size(helper.model_dir):.0f} MB)")
            return True
        except DiarizationUnavailable as error:
            print(f"[fail] {error}")
            return False

    def run(self, only: str | None = None) -> int:
        print(f"模型目录: {self.model_dir}")
        results = {}
        if only in (None, "whisper"):
            results["whisper"] = self.download_whisper()
        if only in (None, "diarize"):
            results["diarize"] = self.download_diarize()

        print("\n=== 汇总 ===")
        for name, ok in results.items():
            print(f"  {name:9} {'OK' if ok else '失败'}")
        print(f"  合计 {self.folder_size(self.model_dir):.0f} MB")

        if not shutil.which("ffmpeg"):
            print("\n[warn] ffmpeg 未安装，模型下好了也还跑不了转写：")
            print("  winget install --id Gyan.FFmpeg -e")
        return 0 if all(results.values()) else 1


def demo_download() -> None:
    """Report what is already on disk, without downloading anything."""
    downloader = ModelDownloader()
    print(f"模型目录: {downloader.model_dir}")
    for name in ("whisper", "pyannote"):
        path = downloader.model_dir / name
        size = downloader.folder_size(path)
        print(f"  {name:9} {'已下载 ' + format(size, '.0f') + ' MB' if size else '未下载'}")
    print("\n下载: uv run python -m model.download_models")


def main() -> None:
    use_utf8_output()
    parser = argparse.ArgumentParser(description="预下载本地模型到 model/")
    parser.add_argument("--whisper", default=TranscribeConfig.MODEL,
                        help=f"whisper 模型，默认 {TranscribeConfig.MODEL}")
    parser.add_argument("--only", choices=("whisper", "diarize"), help="只下其中一个")
    parser.add_argument("--check", action="store_true", help="只看已下载了什么，不下载")
    args = parser.parse_args()

    if args.check:
        demo_download()
        return
    raise SystemExit(ModelDownloader(whisper_model=args.whisper).run(args.only))


if __name__ == "__main__":
    main()
