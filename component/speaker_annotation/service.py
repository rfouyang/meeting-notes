"""人物标注：认出回头客，认不出的留样本给你标。

After each meeting every speaker cluster is compared against the confirmed
samples:

  score >= MATCH_THRESHOLD    assigned to that person, flagged for review
  score >= SUGGEST_THRESHOLD  left unassigned, but carries a suggestion
  below that                  left blank for you to name

Only samples **you** confirmed are used as references for future matching.
A machine guess never becomes evidence for the next guess, so one bad match
cannot quietly poison the library.

Storage lives in repository.py; this module decides who a voice belongs to.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import wave

import numpy as np

from component.speaker_annotation.repository import SpeakerRepository
from config.settings import SpeakerConfig, use_utf8_output


class SpeakerAnnotationService:
    """Match voices against known people, and file the rest for labelling."""

    def __init__(self, **kwargs) -> None:
        self.repository = SpeakerRepository(**kwargs)

    # ---- the store, passed through so callers hold one object -------------

    @property
    def people(self) -> list[dict]:
        return self.repository.people

    @property
    def voices(self) -> list[dict]:
        return self.repository.voices

    @property
    def unconfirmed(self) -> list[dict]:
        return self.repository.unconfirmed

    @property
    def unassigned(self) -> list[dict]:
        return self.repository.unassigned

    @property
    def clips_dir(self) -> Path:
        return self.repository.clips_dir

    def load(self) -> None:
        self.repository.load()

    def names(self) -> list[str]:
        return self.repository.names()

    def roster(self) -> list[dict]:
        return self.repository.roster()

    def voice(self, voice_id: str) -> dict | None:
        return self.repository.voice(voice_id)

    def person(self, person_id: str | None) -> dict | None:
        return self.repository.person(person_id)

    def person_by_name(self, name: str | None) -> dict | None:
        return self.repository.person_by_name(name)

    def person_name(self, person_id: str | None) -> str:
        return self.repository.person_name(person_id)

    def voices_of(self, person_id: str, **kwargs) -> list[dict]:
        return self.repository.voices_of(person_id, **kwargs)

    def assign(self, voice_id: str, name: str) -> dict | None:
        return self.repository.assign(voice_id, name)

    def unassign(self, voice_id: str) -> bool:
        return self.repository.unassign(voice_id)

    def delete_voice(self, voice_id: str, **kwargs) -> bool:
        return self.repository.delete_voice(voice_id, **kwargs)

    def rename_person(self, person_id: str, new_name: str) -> bool:
        return self.repository.rename_person(person_id, new_name)

    def merge_people(self, source_id: str, target_id: str) -> int:
        return self.repository.merge_people(source_id, target_id)

    def delete_person(self, person_id: str, **kwargs) -> int:
        return self.repository.delete_person(person_id, **kwargs)

    def enrol(self, embedding: np.ndarray, clip: Path, **kwargs) -> dict:
        return self.repository.enrol(embedding, clip, **kwargs)

    # ---- matching ---------------------------------------------------------

    @staticmethod
    def cosine(a: np.ndarray, b: np.ndarray) -> float:
        denominator = np.linalg.norm(a) * np.linalg.norm(b)
        return float(np.dot(a, b) / denominator) if denominator else 0.0

    def match(self, embedding: np.ndarray) -> tuple[dict | None, float]:
        """Best-scoring person over confirmed samples, plus the raw score.

        Only confirmed samples are compared against: a machine guess must
        never become the evidence for the next guess. The caller applies the
        threshold — this reports what it found.
        """
        best_person, best_score = None, 0.0
        for voice in self.voices:
            if not voice.get("confirmed") or not voice.get("person_id"):
                continue
            score = self.cosine(embedding, np.array(voice["embedding"], dtype="float32"))
            if score > best_score:
                best_person, best_score = self.person(voice["person_id"]), score
        return best_person, best_score


def demo_annotation() -> None:
    """Matching rules, against a throwaway library."""
    import shutil
    import tempfile

    workdir = Path(tempfile.mkdtemp(prefix="speaker-service-"))
    service = SpeakerAnnotationService(
        library_file=workdir / "library.json", clips_dir=workdir / "clips"
    )

    rng = np.random.default_rng(0)
    alice = rng.normal(size=256).astype("float32")
    bob = rng.normal(size=256).astype("float32")
    alice_headset = alice + rng.normal(scale=0.35, size=256).astype("float32")
    alice_phone = alice + rng.normal(scale=0.8, size=256).astype("float32")

    print(f"张三 vs 李四         {service.cosine(alice, bob):+.2f}")
    print(f"张三 vs 张三(头戴麦) {service.cosine(alice, alice_headset):+.2f}")
    print(f"张三 vs 张三(手机)   {service.cosine(alice, alice_phone):+.2f}")

    def clip(name: str) -> Path:
        path = workdir / "clips" / f"{name}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(16000)
            handle.writeframes(np.zeros(16000, dtype="<i2").tobytes())
        return path

    first = service.enrol(alice, clip("a1"), meeting="第一次会", speaker="SPEAKER_00")
    person = service.assign(first["id"], "张三")
    service.assign(service.enrol(alice_headset, clip("a2"))["id"], "张三")

    _, stranger_score = service.match(bob)
    assert stranger_score < SpeakerConfig.SUGGEST_THRESHOLD, f"陌生人得分过高：{stranger_score:.2f}"

    matched, score = service.match(alice_phone)
    assert matched and matched["name"] == "张三", f"应认出张三，实际 {matched}"
    assert score >= SpeakerConfig.MATCH_THRESHOLD, f"同一个人得分应过阈值，实际 {score:.2f}"
    print(f"\n手机录的那条 -> {matched['name']}（{score:.2f}），陌生人最高 {stranger_score:.2f}")

    # An unconfirmed guess must not become evidence for the next match.
    guess = service.enrol(bob, clip("a3"), person_id=person["id"], confirmed=False)
    _, after = service.match(bob)
    assert after == stranger_score, "未确认的样本不该参与比对"
    service.delete_voice(guess["id"])

    # Reloading from disk must give the same answers.
    reloaded = SpeakerAnnotationService(
        library_file=workdir / "library.json", clips_dir=workdir / "clips"
    )
    assert reloaded.match(alice_phone)[0]["name"] == "张三", "重新加载后应该还认得"

    shutil.rmtree(workdir, ignore_errors=True)
    print("人物标注 OK")


def main() -> None:
    use_utf8_output()
    demo_annotation()


if __name__ == "__main__":
    main()
