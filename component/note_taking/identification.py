"""识别人物：先分出谁在什么时候说话，再对上人员库里的人。

Step 2 of a meeting. Owns the diarization call, because splitting the audio
by speaker is what produces the clusters this step then has to put names to —
running it anywhere else would leave this module with an input it cannot
explain.

Diarization gives anonymous clusters (SPEAKER_00…); each is compared against
the people library and decided as:

  score >= MATCH_THRESHOLD    assigned to that person, flagged for review
  score >= SUGGEST_THRESHOLD  left unassigned, but carries a suggestion
  below that                  left blank for you to name

Whatever is not recognised is filed with a sample clip, so the annotation tab
can put a name to it and the next meeting knows that voice.

The library itself lives in the speaker_annotation block — this module only
runs the per-meeting decision.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import uuid
import wave

import numpy as np

from component.speaker_annotation.service import SpeakerAnnotationService
from config.settings import SpeakerConfig, use_utf8_output
from util.diarize_helper import DiarizationUnavailable, DiarizeHelper, Turn


class SpeakerIdentification:
    """Split the audio by speaker, then name the clusters we recognise."""

    def __init__(self, directory: SpeakerAnnotationService | None = None, **kwargs) -> None:
        self.directory = directory or SpeakerAnnotationService(**kwargs)
        self.diarizer = DiarizeHelper(
            **{k: v for k, v in kwargs.items() if k in {"model_name", "token"}}
        )
        self.threshold = kwargs.get("threshold", SpeakerConfig.MATCH_THRESHOLD)
        self.suggest_threshold = kwargs.get(
            "suggest_threshold", SpeakerConfig.SUGGEST_THRESHOLD
        )
        self.max_samples = kwargs.get("max_samples", SpeakerConfig.MAX_SAMPLES_PER_PERSON)
        self.clip_seconds = kwargs.get("clip_seconds", SpeakerConfig.CLIP_SECONDS)
        self.min_clip_seconds = kwargs.get(
            "min_clip_seconds", SpeakerConfig.MIN_CLIP_SECONDS
        )

    # ---- sample clips -----------------------------------------------------

    def extract_clip(self, wav: Path, turns: list[Turn], speaker: str, target: Path) -> float:
        """Write up to clip_seconds of this speaker's speech. Returns seconds.

        Longest turns first, so the clip is made of the passages where they
        actually talked rather than a string of one-word interjections.
        """
        with wave.open(str(wav), "rb") as handle:
            rate = handle.getframerate()
            frames = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")

        mine = sorted(
            (t for t in turns if t["speaker"] == speaker),
            key=lambda t: t["end"] - t["start"],
            reverse=True,
        )
        pieces, total = [], 0.0
        for turn in mine:
            if total >= self.clip_seconds:
                break
            piece = frames[int(turn["start"] * rate):int(turn["end"] * rate)]
            if len(piece) == 0:
                continue
            pieces.append(piece)
            total += len(piece) / rate

        if not pieces:
            return 0.0
        target.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(target), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(np.concatenate(pieces).tobytes())
        return total

    # ---- the step ---------------------------------------------------------

    def diarize(self, wav: Path, **kwargs) -> list[Turn]:
        """Who spoke when. Empty means 'carry on without speaker labels'.

        A missing token or an unaccepted licence should degrade the notes,
        not kill the run — you still get a usable transcript.
        """
        if kwargs.get("no_diarize"):
            return []
        try:
            return self.diarizer.diarize(wav, **kwargs)
        except DiarizationUnavailable as error:
            print(f"[warn] 跳过说话人分离：{error}", file=sys.stderr)
            return []

    def run(self, wav: Path, **kwargs) -> tuple[list[Turn], dict]:
        """The whole step: diarize, then put names to the clusters.

        Returns (turns, {SPEAKER_xx: name}). An explicit --names always wins
        over a match.
        """
        manual = kwargs.get("names") or {}
        turns = self.diarize(wav, **kwargs)
        if not turns or not self.diarizer.embeddings:
            return turns, manual

        recognised = self.identify(wav, turns, self.diarizer.embeddings, **kwargs)
        waiting = len(self.directory.unconfirmed)
        if waiting:
            print(
                f"[识别] 待确认声纹 {waiting} 条 —— 到网页「声音标注」标签页复核",
                flush=True,
            )
        return turns, {**recognised, **manual}

    def identify(self, wav: Path, turns: list[Turn], embeddings: dict, **kwargs) -> dict:
        """Return {SPEAKER_xx: name} for confident matches.

        The caller feeds that straight into the transcript; everything else
        ends up in the annotation queue.
        """
        directory = self.directory
        meeting = kwargs.get("meeting", "")
        resolved: dict[str, str] = {}

        for speaker, embedding in embeddings.items():
            embedding = np.asarray(embedding, dtype="float32")
            person, score = directory.match(embedding)
            confident = person is not None and score >= self.threshold

            if confident:
                resolved[speaker] = person["name"]
                # A regular would otherwise gain a clip every single meeting.
                if len(directory.voices_of(person["id"], confirmed_only=True)) >= self.max_samples:
                    print(
                        f"[识别] {speaker} -> {person['name']}"
                        f"（相似度 {score:.2f}，样本已够，不再新增）",
                        flush=True,
                    )
                    continue

            clip = directory.clips_dir / f"{uuid.uuid4().hex[:12]}.wav"
            seconds = self.extract_clip(wav, turns, speaker, clip)
            if seconds < self.min_clip_seconds:
                clip.unlink(missing_ok=True)
                print(f"[识别] {speaker} 只有 {seconds:.1f}s 有效语音，太短，不入库", flush=True)
                continue

            suggested = person if (person and score >= self.suggest_threshold) else None
            directory.enrol(
                embedding, clip,
                person_id=person["id"] if confident else None,
                confirmed=False,          # even a confident match stays reviewable
                suggested_person_id=suggested["id"] if (suggested and not confident) else None,
                score=score,
                meeting=meeting, speaker=speaker, seconds=seconds,
            )
            if confident:
                print(
                    f"[识别] {speaker} -> {person['name']}"
                    f"（相似度 {score:.2f}，已标注，可在页面复核）",
                    flush=True,
                )
            elif suggested:
                print(
                    f"[识别] {speaker} 疑似 {suggested['name']}"
                    f"（相似度 {score:.2f}，把握不足，留给你确认）",
                    flush=True,
                )
            else:
                print(
                    f"[识别] {speaker} 不认识（最高相似度 {score:.2f}），"
                    f"已存 {seconds:.0f}s 样本待标注",
                    flush=True,
                )
        return resolved


def demo_identification() -> None:
    """The three decision bands, against a throwaway library."""
    import shutil
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="identify-"))
    directory = SpeakerAnnotationService(
        library_file=workdir / "library.json", clips_dir=workdir / "clips"
    )
    step = SpeakerIdentification(directory)

    rng = np.random.default_rng(0)

    def like(base: np.ndarray, similarity: float) -> np.ndarray:
        """A vector whose cosine with base is exactly `similarity`.

        Built rather than sampled so each band is hit on purpose — random
        noise happens to land wherever it lands, which makes the test a
        coin toss rather than a check.
        """
        unit = base / np.linalg.norm(base)
        noise = rng.normal(size=base.size).astype("float32")
        perpendicular = noise - np.dot(noise, unit) * unit
        perpendicular /= np.linalg.norm(perpendicular)
        return (similarity * unit
                + np.sqrt(1 - similarity ** 2) * perpendicular).astype("float32")

    alice = rng.normal(size=256).astype("float32")
    alice_again = like(alice, 0.80)   # 同一个人换支麦：过 MATCH_THRESHOLD
    vague = like(alice, 0.47)         # 似像非像：落在 SUGGEST 和 MATCH 之间
    bob = like(alice, 0.05)           # 陌生人：低于 SUGGEST_THRESHOLD

    # A 30s wav where each speaker gets a 10s stretch.
    wav = workdir / "meeting.wav"
    with wave.open(str(wav), "wb") as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(16000)
        handle.writeframes((rng.normal(scale=3000, size=16000 * 30)).astype("<i2").tobytes())
    turns = [
        {"start": 0.0, "end": 10.0, "speaker": "SPEAKER_00"},
        {"start": 10.0, "end": 20.0, "speaker": "SPEAKER_01"},
        {"start": 20.0, "end": 30.0, "speaker": "SPEAKER_02"},
    ]

    # Teach it Alice first, confirmed — only confirmed samples count.
    first = directory.enrol(alice, workdir / "clips" / "seed.wav", meeting="上一场会")
    directory.assign(first["id"], "张三")

    print(f"张三 vs 同人另一支麦 {directory.cosine(alice, alice_again):+.2f}")
    print(f"张三 vs 似像非像     {directory.cosine(alice, vague):+.2f}")
    print(f"张三 vs 陌生人       {directory.cosine(alice, bob):+.2f}\n")

    resolved = step.identify(
        wav, turns,
        {"SPEAKER_00": alice_again, "SPEAKER_01": vague, "SPEAKER_02": bob},
        meeting="本场会",
    )
    assert resolved == {"SPEAKER_00": "张三"}, resolved

    voices = {v["speaker"]: v for v in directory.voices if v.get("meeting") == "本场会"}
    assert voices["SPEAKER_00"]["person_id"] and not voices["SPEAKER_00"]["confirmed"], \
        "认出来的也要留给人复核"
    assert voices["SPEAKER_01"]["person_id"] is None \
        and voices["SPEAKER_01"]["suggested_person_id"], "似像非像的应该只给建议、不占名字"
    assert voices["SPEAKER_02"]["person_id"] is None \
        and voices["SPEAKER_02"]["suggested_person_id"] is None, "陌生人应该完全留空"
    print("\n三档判定 OK：认出 1 人、疑似 1 人、完全不认识 1 人")

    shutil.rmtree(workdir, ignore_errors=True)


def main() -> None:
    use_utf8_output()
    demo_identification()


if __name__ == "__main__":
    main()
