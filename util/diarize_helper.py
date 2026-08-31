"""Local speaker diarization with pyannote: who spoke when.

First run needs a HuggingFace read token in .env as HF_TOKEN, and the model
licences accepted on the web (otherwise the download returns 401):
see DiarizeConfig.LICENCE_URLS.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import os
from typing import TypedDict
import time
import wave

from config.settings import DiarizeConfig, PathConfig, use_utf8_output


class Turn(TypedDict):
    """One stretch of a single speaker — what diarize() hands back.

    `speaker` is a per-run cluster id (SPEAKER_00…), not a person; turning
    those into people is the caller's job.
    """

    start: float
    end: float
    speaker: str


class DiarizationUnavailable(RuntimeError):
    pass


class DiarizeHelper:
    """Split a wav into speaker turns."""

    def __init__(self, model: str = DiarizeConfig.MODEL, **kwargs) -> None:
        self.model_name = model
        self.token = kwargs.get("token") or os.getenv(DiarizeConfig.TOKEN_ENV)
        self.model_dir = Path(kwargs.get("model_dir", PathConfig.MODEL_DIR)) / "pyannote"
        self.pipeline = None
        # {SPEAKER_xx: 256-d vector} from the last diarize() call, used to
        # recognise the same person in later meetings.
        self.embeddings = {}

    def load(self) -> None:
        if self.pipeline is not None:
            return
        if not self.token:
            raise DiarizationUnavailable(
                f"未设置 {DiarizeConfig.TOKEN_ENV}，无法做说话人分离。"
                "去 https://huggingface.co/settings/tokens 建一个 read token 写进 .env，"
                "或者加 --no-diarize 跳过。"
            )
        try:
            import torch
            from pyannote.audio import Pipeline
        except ImportError as error:
            raise DiarizationUnavailable("缺少 pyannote.audio，执行 uv sync 安装依赖") from error

        self.model_dir.mkdir(parents=True, exist_ok=True)
        print(f"[diarize] 加载 {self.model_name} <- {self.model_dir}…", flush=True)
        try:
            # pyannote.audio 4.x renamed use_auth_token to token.
            pipeline = Pipeline.from_pretrained(
                self.model_name, token=self.token, cache_dir=str(self.model_dir)
            )
        except Exception as error:
            # A gated repo is the usual cause, but not the only one — say so
            # rather than asserting the licence is the problem.
            raise DiarizationUnavailable(
                f"加载 {self.model_name} 失败：{error}\n"
                "如果报的是 401（token 无效）或 403 / gated repo（token 有效但没接受条款），"
                "去这两个网页各点一次同意：\n  "
                + "\n  ".join(DiarizeConfig.LICENCE_URLS)
            ) from error

        if pipeline is None:
            # from_pretrained returns None rather than raising when the token
            # lacks access to the gated repo.
            raise DiarizationUnavailable(
                f"{self.model_name} 返回空 pipeline —— "
                f"通常意味着 {DiarizeConfig.TOKEN_ENV} 没权限访问该模型。"
            )

        if torch.cuda.is_available():
            pipeline.to(torch.device("cuda"))
            print("[diarize] 使用 GPU", flush=True)
        self.pipeline = pipeline

    @staticmethod
    def load_waveform(wav: Path) -> dict:
        """Read the wav ourselves instead of letting pyannote decode the file.

        pyannote 4.x decodes through torchcodec, which on Windows needs
        FFmpeg's shared DLLs — the common winget/static ffmpeg build ships
        only executables, so passing a path fails with "Could not load
        libtorchcodec". AudioHelper has already produced 16kHz mono PCM, so
        reading it here with the stdlib sidesteps that dependency entirely.
        """
        import numpy as np
        import torch

        with wave.open(str(wav), "rb") as handle:
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate()
            raw = handle.readframes(handle.getnframes())

        if width != 2:
            raise DiarizationUnavailable(
                f"{wav.name} 不是 16bit PCM（采样宽度 {width} 字节），"
                "应该由 AudioHelper 转码后再传进来。"
            )

        samples = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
        # pyannote wants (channel, time).
        waveform = torch.from_numpy(samples.reshape(-1, channels).T.copy())
        return {"waveform": waveform, "sample_rate": rate}

    @staticmethod
    def _collect_embeddings(result, annotation) -> dict:
        """{SPEAKER_xx: vector} from a 4.x result, or {} on 3.x.

        pyannote returns one row per speaker in the order labels() gives, so
        the two are zipped rather than looked up by name.
        """
        embeddings = getattr(result, "speaker_embeddings", None)
        if embeddings is None:
            return {}
        labels = annotation.labels()
        if len(labels) != len(embeddings):
            print(
                f"[diarize] 说话人数({len(labels)})与嵌入数({len(embeddings)})不一致，"
                "跳过声纹识别",
                flush=True,
            )
            return {}
        return {label: vector for label, vector in zip(labels, embeddings)}

    def diarize(self, wav: Path, **kwargs) -> list[Turn]:
        """Return [{start, end, speaker}].

        num_speakers= is worth passing whenever it is known — a fixed count is
        markedly more accurate than letting the clustering guess.
        """
        self.load()
        options = {
            key: kwargs[key]
            for key in ("num_speakers", "min_speakers", "max_speakers")
            if kwargs.get(key)
        }
        if "num_speakers" in options:
            options.pop("min_speakers", None)
            options.pop("max_speakers", None)

        started = time.time()
        print("[diarize] 分析中（无进度条，一小时音频约几分钟）…", flush=True)
        result = self.pipeline(self.load_waveform(wav), **options)
        # pyannote 4.x returns a DiarizeOutput wrapper; 3.x returned the
        # Annotation directly.
        annotation = getattr(result, "speaker_diarization", result)
        self.embeddings = self._collect_embeddings(result, annotation)

        turns: list[Turn] = [
            {"start": segment.start, "end": segment.end, "speaker": speaker}
            for segment, _, speaker in annotation.itertracks(yield_label=True)
        ]
        speakers = sorted({turn["speaker"] for turn in turns})
        print(
            f"[diarize] 完成：{len(turns)} 个片段，{len(speakers)} 个说话人 "
            f"({', '.join(speakers)})，耗时 {time.time() - started:.0f}s",
            flush=True,
        )
        return turns


def demo_diarize(source: str | None = None) -> None:
    from util.audio_helper import AudioHelper

    if not source:
        token = os.getenv(DiarizeConfig.TOKEN_ENV)
        print("用法: uv run python -m util.diarize_helper <录音文件> [说话人数]")
        print(f"{DiarizeConfig.TOKEN_ENV}: {'已设置' if token else '未设置'}")
        return

    speakers = int(sys.argv[2]) if len(sys.argv) > 2 else None
    wav, _ = AudioHelper().prepare(source)
    turns = DiarizeHelper().diarize(wav, num_speakers=speakers)
    for turn in turns[:15]:
        start = AudioHelper.format_timestamp(turn["start"])
        end = AudioHelper.format_timestamp(turn["end"])
        print(f"{start} - {end}  {turn['speaker']}")


def main() -> None:
    use_utf8_output()
    demo_diarize(sys.argv[1] if len(sys.argv) > 1 else None)


if __name__ == "__main__":
    main()
