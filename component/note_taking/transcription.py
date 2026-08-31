"""转文字：把录音变成一份带说话人和时间戳的对话稿。

Step 3 of a meeting. Owns the speech-to-text call and everything that turns
its output into a readable transcript: aligning the recognised segments with
the speaker timeline from step 2, merging, and writing the files out.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import hashlib
import json

from component.common.formatting import format_timestamp
from component.common.types import Utterance
from config.settings import (
    PathConfig, TranscribeConfig, TranscriptionConfig, VocabularyConfig, use_utf8_output,
)
from util.diarize_helper import Turn
from util.transcribe_helper import Segment, TranscribeHelper


class MeetingTranscription:
    """Recording (+ speaker turns) -> transcript."""

    def __init__(self, **kwargs) -> None:
        self.unknown = kwargs.get("unknown", TranscriptionConfig.UNKNOWN_SPEAKER)
        self.merge_gap = kwargs.get("merge_gap", TranscriptionConfig.MERGE_GAP_SECONDS)
        self.merge_max = kwargs.get("merge_max", TranscriptionConfig.MERGE_MAX_SECONDS)
        self.cache_dir = Path(kwargs.get("cache_dir", PathConfig.CACHE_DIR))
        self.vocabulary = kwargs.get("vocabulary") or VocabularyConfig.all_terms()
        self.recogniser = TranscribeHelper(
            model=kwargs.get("whisper_model", TranscribeConfig.MODEL),
            language=kwargs.get("language", TranscribeConfig.LANGUAGE),
            initial_prompt=self.vocabulary_hint(),
            **{k: v for k, v in kwargs.items() if k in {"device", "compute_type", "beam_size"}},
        )

    def vocabulary_hint(self) -> str:
        """The names to expect, phrased as a sentence.

        Whisper treats the hint as preceding transcript rather than as a
        word list, so a bare comma-separated dump biases it towards writing
        lists. A normal sentence gets the spellings in without that.
        """
        if not self.vocabulary:
            return ""
        return "本次会议会提到：" + "、".join(self.vocabulary) + "。"

    # ---- speech to text ---------------------------------------------------

    def cache_file(self, stem: str) -> Path:
        """Where this recording's segments are cached.

        The vocabulary is part of the key: editing the term list changes what
        whisper produces, and silently reusing the old transcript would make
        the edit look like it did nothing.
        """
        fingerprint = hashlib.sha1(
            f"{self.recogniser.model_size}|{self.vocabulary_hint()}".encode("utf-8")
        ).hexdigest()[:8]
        return self.cache_dir / f"{stem}.{fingerprint}.segments.json"

    def recognise(self, wav: Path, stem: str, duration: float, **kwargs) -> list[Segment]:
        """Transcribe, or reuse the cached result from a previous run.

        This is the slow, deterministic step; speaker names and prompts are
        what actually get iterated on, so caching here is what makes the
        fix-names-and-rerun loop usable.
        """
        cache_file = self.cache_file(stem)
        if cache_file.exists() and not kwargs.get("overwrite", False):
            print(f"[转写] 复用缓存 {cache_file.name}（--no-cache 强制重跑）", flush=True)
            return json.loads(cache_file.read_text(encoding="utf-8"))

        segments = self.recogniser.transcribe(wav, duration=duration)
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
        return segments

    @staticmethod
    def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
        return max(0.0, min(a_end, b_end) - max(a_start, b_start))

    def assign_speakers(self, segments: list[Segment], turns: list[Turn]) -> list[Utterance]:
        """Give each segment the speaker it overlaps with most.

        Whisper and pyannote cut the audio at different points, so a segment
        rarely lines up with exactly one turn. Longest overlap wins; a segment
        with no overlap at all (whisper heard speech pyannote called silence)
        falls back to the nearest turn rather than being dropped.
        """
        turns = sorted(turns, key=lambda turn: turn["start"])
        utterances: list[Utterance] = []
        for segment in segments:
            speaker, best = self.unknown, 0.0
            for turn in turns:
                if turn["start"] >= segment["end"]:
                    break                                   # sorted: no later turn can overlap
                overlap = self._overlap(
                    segment["start"], segment["end"], turn["start"], turn["end"]
                )
                if overlap > best:
                    speaker, best = turn["speaker"], overlap

            if best == 0.0 and turns:
                middle = (segment["start"] + segment["end"]) / 2
                nearest = min(
                    turns,
                    key=lambda turn: 0.0 if turn["start"] <= middle <= turn["end"]
                    else min(abs(turn["start"] - middle), abs(turn["end"] - middle)),
                )
                speaker = nearest["speaker"]

            utterances.append({
                "start": segment["start"], "end": segment["end"],
                "speaker": speaker, "text": segment["text"],
            })
        return utterances

    def as_single_speaker(self, segments: list[Segment]) -> list[Utterance]:
        """Degraded form used when diarization is skipped or unavailable."""
        return [
            {"start": s["start"], "end": s["end"], "speaker": self.unknown, "text": s["text"]}
            for s in segments
        ]

    def merge_consecutive(self, utterances: list[Utterance]) -> list[Utterance]:
        """Join one speaker's consecutive lines so it reads as dialogue, not subtitles.

        Blocks are capped at merge_max seconds: only the first timestamp
        survives a merge, and the notes cite those timestamps as the source of
        every action item.
        """
        merged: list[Utterance] = []
        for utterance in utterances:
            previous = merged[-1] if merged else None
            if (
                previous
                and previous["speaker"] == utterance["speaker"]
                and utterance["start"] - previous["end"] <= self.merge_gap
                and utterance["end"] - previous["start"] <= self.merge_max
            ):
                joiner = "" if previous["text"][-1:] in "，。！？、,.!?" else " "
                previous["text"] = previous["text"] + joiner + utterance["text"]
                previous["end"] = utterance["end"]
            else:
                merged.append(dict(utterance))
        return merged

    @staticmethod
    def apply_names(utterances: list[dict], names: dict[str, str]) -> list[dict]:
        """SPEAKER_00 -> a real name. Unmapped labels are left alone."""
        for utterance in utterances:
            utterance["speaker"] = names.get(utterance["speaker"], utterance["speaker"])
        return utterances

    def to_markdown(self, utterances: list[dict]) -> str:
        return "\n\n".join(
            f"[{format_timestamp(u['start'])}] **{u['speaker']}**：{u['text']}"
            for u in utterances
        )

    @staticmethod
    def speaker_stats(utterances: list[dict]) -> list[tuple[str, float, int]]:
        """(speaker, total seconds, turn count), longest first."""
        stats: dict[str, list[float]] = {}
        for utterance in utterances:
            entry = stats.setdefault(utterance["speaker"], [0.0, 0.0])
            entry[0] += utterance["end"] - utterance["start"]
            entry[1] += 1
        return sorted(
            ((name, duration, int(count)) for name, (duration, count) in stats.items()),
            key=lambda row: row[1],
            reverse=True,
        )

    def run(self, wav: Path, stem: str, duration: float, turns: list[Turn] | None,
            out_dir: Path, **kwargs) -> tuple[list[Utterance], Path]:
        """The whole step: recognise -> align -> merge -> write.

        `turns` and `names` come from step 2; without them the transcript is
        still produced, just without speaker labels.
        """
        segments = self.recognise(wav, stem, duration, **kwargs)
        if not segments:
            raise RuntimeError("没有转写出任何内容，检查一下音频里是否真的有人声。")

        utterances = self.build(segments, turns, **kwargs)
        return utterances, self.save(utterances, out_dir)

    def build(self, segments: list[Segment], turns: list[Turn] | None, **kwargs) -> list[Utterance]:
        """Full pipeline: assign -> merge -> rename.

        Merging only runs when there are speakers to tell apart. With one
        label for everyone it would fuse the whole meeting into a single block
        keeping just the first timestamp — losing exactly the citations the
        action items are built on, and buying no readability in return.
        """
        if turns:
            utterances = self.merge_consecutive(self.assign_speakers(segments, turns))
        else:
            utterances = self.as_single_speaker(segments)
        return self.apply_names(utterances, kwargs.get("names") or {})

    def save(self, utterances: list[dict], out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        markdown = self.to_markdown(utterances)
        (out_dir / "transcript.md").write_text(markdown, encoding="utf-8")
        (out_dir / "transcript.json").write_text(
            json.dumps(utterances, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return out_dir / "transcript.md"


def demo_align() -> None:
    """Fixed sample: segment 4 is a whisper/pyannote boundary mismatch, and the
    last one has no overlapping turn at all."""
    segments = [
        {"start": 0.0, "end": 3.0, "text": "今天我们对一下 Q3 的排期。"},
        {"start": 3.2, "end": 6.0, "text": "接口那块我这周三之前给出来。"},
        {"start": 6.5, "end": 9.0, "text": "行，那我按这个时间做联调。"},
        {"start": 9.1, "end": 11.0, "text": "没问题。"},
        {"start": 20.0, "end": 22.0, "text": "另外压测环境还没申请下来。"},
    ]
    turns = [
        {"start": 0.0, "end": 3.1, "speaker": "SPEAKER_00"},
        {"start": 3.1, "end": 6.2, "speaker": "SPEAKER_01"},
        {"start": 6.4, "end": 9.05, "speaker": "SPEAKER_02"},
        {"start": 9.05, "end": 11.2, "speaker": "SPEAKER_01"},
    ]

    helper = MeetingTranscription()
    utterances = helper.build(
        segments, turns, names={"SPEAKER_00": "张三", "SPEAKER_01": "李四"}
    )
    print(helper.to_markdown(utterances))
    print()
    for name, duration, count in helper.speaker_stats(utterances):
        print(f"{name}: {format_timestamp(duration)} / {count} 次发言")

    speakers = [u["speaker"] for u in utterances]
    assert speakers == ["张三", "李四", "SPEAKER_02", "李四", "李四"], speakers
    assert len(utterances) == 5, "间隔 9 秒的两句不该被合并"

    close = [
        {"start": 0.0, "end": 2.0, "speaker": "A", "text": "第一句"},
        {"start": 2.3, "end": 4.0, "speaker": "A", "text": "第二句。"},
        {"start": 4.2, "end": 6.0, "speaker": "A", "text": "第三句"},
        {"start": 6.1, "end": 8.0, "speaker": "B", "text": "换人了"},
    ]
    merged = helper.merge_consecutive(close)
    assert len(merged) == 2, merged
    assert merged[0]["text"] == "第一句 第二句。第三句", merged[0]["text"]
    assert merged[0]["end"] == 6.0

    # A long monologue must not collapse into one block: merging keeps only the
    # first timestamp, and the notes cite timestamps as their source.
    monologue = [
        {"start": t, "end": t + 5.0, "speaker": "A", "text": f"第{t // 5}段"}
        for t in range(0, 120, 5)
    ]
    capped = helper.merge_consecutive(monologue)
    assert len(capped) > 1, "45 秒上限没有生效"
    assert all(u["end"] - u["start"] <= helper.merge_max for u in capped), capped
    stamps = [format_timestamp(u["start"]) for u in capped]
    print(f"\n120 秒独白 -> {len(capped)} 块，时间戳 {stamps}")
    print("对齐 / 合并 / 改名 OK")


def main() -> None:
    use_utf8_output()
    demo_align()


if __name__ == "__main__":
    main()
