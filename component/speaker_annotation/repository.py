"""人员库的存储：人、声纹样本，以及两者的一对多关系。

A person is a record with an id and a name; a voice sample belongs to at most
one person, so one person accumulates many samples across meetings and
microphones (1:N).

This module owns reading, writing and editing that store. Deciding *who* a
new voice belongs to is the service's job.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from datetime import datetime
import json
import uuid

import numpy as np

from config.settings import SpeakerConfig, use_utf8_output


class SpeakerRepository:
    """CRUD over people and their voice samples, persisted as one JSON file."""

    def __init__(self, **kwargs) -> None:
        self.library_file = Path(kwargs.get("library_file", SpeakerConfig.LIBRARY_FILE))
        self.clips_dir = Path(kwargs.get("clips_dir", SpeakerConfig.CLIPS_DIR))
        self.people: list[dict] = []
        self.voices: list[dict] = []
        self.load()

    # ---- storage ----------------------------------------------------------

    def load(self) -> None:
        if not self.library_file.exists():
            self.people, self.voices = [], []
            return
        data = json.loads(self.library_file.read_text(encoding="utf-8"))
        if isinstance(data, list):
            # Pre-people-database format: a flat list of samples carrying a
            # name string. Promote each distinct name to a person record.
            self.people, self.voices = [], []
            for entry in data:
                person = self.person_by_name(entry.get("name")) if entry.get("name") else None
                if entry.get("name") and person is None:
                    person = self.add_person(entry["name"], save=False)
                self.voices.append({
                    "id": entry.get("id", uuid.uuid4().hex[:12]),
                    "person_id": person["id"] if person else None,
                    "confirmed": bool(person),
                    "suggested_person_id": None,
                    "suggested_score": 0.0,
                    "embedding": entry["embedding"],
                    "clip": entry.get("clip", ""),
                    "meeting": entry.get("meeting", ""),
                    "speaker": entry.get("speaker", ""),
                    "seconds": entry.get("seconds", 0.0),
                    "created": entry.get("created", ""),
                })
            self.save()
            return
        self.people = data.get("people", [])
        self.voices = data.get("voices", [])

    def save(self) -> None:
        self.library_file.parent.mkdir(parents=True, exist_ok=True)
        self.library_file.write_text(
            json.dumps({"people": self.people, "voices": self.voices},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ---- people -----------------------------------------------------------

    def add_person(self, name: str, **kwargs) -> dict:
        person = {
            "id": uuid.uuid4().hex[:12],
            "name": name.strip(),
            "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        self.people.append(person)
        if kwargs.get("save", True):
            self.save()
        return person

    def person(self, person_id: str | None) -> dict | None:
        return next((p for p in self.people if p["id"] == person_id), None)

    def person_by_name(self, name: str | None) -> dict | None:
        if not name:
            return None
        return next((p for p in self.people if p["name"] == name.strip()), None)

    def ensure_person(self, name: str) -> dict:
        """Look up by name, creating the person on first sight."""
        return self.person_by_name(name) or self.add_person(name)

    def person_name(self, person_id: str | None) -> str:
        person = self.person(person_id)
        return person["name"] if person else ""

    def names(self) -> list[str]:
        return sorted(person["name"] for person in self.people)

    def voices_of(self, person_id: str, **kwargs) -> list[dict]:
        rows = [v for v in self.voices if v.get("person_id") == person_id]
        if kwargs.get("confirmed_only"):
            rows = [v for v in rows if v.get("confirmed")]
        return rows

    def roster(self) -> list[dict]:
        """One row per person, for the people table."""
        rows = []
        for person in sorted(self.people, key=lambda p: p["name"]):
            mine = self.voices_of(person["id"])
            rows.append({
                "id": person["id"],
                "name": person["name"],
                "samples": len(mine),
                "confirmed": sum(1 for v in mine if v.get("confirmed")),
                "last_seen": max((v.get("created", "") for v in mine), default=""),
                "meetings": sorted({v.get("meeting", "") for v in mine if v.get("meeting")}),
            })
        return rows

    def rename_person(self, person_id: str, new_name: str) -> bool:
        person = self.person(person_id)
        if not person or not new_name.strip():
            return False
        person["name"] = new_name.strip()
        self.save()
        return True

    def merge_people(self, source_id: str, target_id: str) -> int:
        """Move every sample from source onto target and drop source.

        Needed whenever the same colleague got enrolled twice — a bad cluster
        one week, a good one the next — which is easy to do and otherwise
        leaves their samples split across two half-useful records.
        """
        source, target = self.person(source_id), self.person(target_id)
        if not source or not target or source_id == target_id:
            return 0
        moved = 0
        for voice in self.voices:
            if voice.get("person_id") == source_id:
                voice["person_id"] = target_id
                moved += 1
        self.people.remove(source)
        self.save()
        return moved

    def delete_person(self, person_id: str, **kwargs) -> int:
        """Remove the person. Their samples go too unless keep_voices is set."""
        person = self.person(person_id)
        if not person:
            return 0
        mine = self.voices_of(person_id)
        for voice in list(mine):
            if kwargs.get("keep_voices"):
                voice["person_id"], voice["confirmed"] = None, False
            else:
                self.delete_voice(voice["id"], save=False)
        self.people.remove(person)
        self.save()
        return len(mine)

    # ---- voice samples ----------------------------------------------------

    def voice(self, voice_id: str) -> dict | None:
        return next((v for v in self.voices if v["id"] == voice_id), None)

    @property
    def unconfirmed(self) -> list[dict]:
        """Everything awaiting your judgement: blank ones and machine guesses."""
        return [v for v in self.voices if not v.get("confirmed")]

    @property
    def unassigned(self) -> list[dict]:
        """No person at all — the ones the matcher could not place."""
        return [v for v in self.voices if not v.get("person_id")]

    def enrol(self, embedding: np.ndarray, clip: Path, **kwargs) -> dict:
        voice = {
            "id": uuid.uuid4().hex[:12],
            "person_id": kwargs.get("person_id"),
            "confirmed": bool(kwargs.get("confirmed")),
            "suggested_person_id": kwargs.get("suggested_person_id"),
            "suggested_score": round(float(kwargs.get("score", 0.0)), 3),
            "embedding": [float(value) for value in embedding],
            "clip": str(clip),
            "meeting": kwargs.get("meeting", ""),
            "speaker": kwargs.get("speaker", ""),
            "seconds": round(kwargs.get("seconds", 0.0), 1),
            "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        self.voices.append(voice)
        self.save()
        return voice

    def assign(self, voice_id: str, name: str) -> dict | None:
        """Confirm who this voice is, creating the person if new."""
        voice = self.voice(voice_id)
        if not voice or not (name or "").strip():
            return None
        person = self.ensure_person(name)
        voice["person_id"] = person["id"]
        voice["confirmed"] = True
        voice["suggested_person_id"] = None
        self.save()
        return person

    def unassign(self, voice_id: str) -> bool:
        """Back to blank — for when a guess was wrong and you cannot say who."""
        voice = self.voice(voice_id)
        if not voice:
            return False
        voice["person_id"], voice["confirmed"] = None, False
        self.save()
        return True

    def delete_voice(self, voice_id: str, **kwargs) -> bool:
        voice = self.voice(voice_id)
        if not voice:
            return False
        self.voices.remove(voice)
        if voice.get("clip"):
            Path(voice["clip"]).unlink(missing_ok=True)
        if kwargs.get("save", True):
            self.save()
        return True


def demo_repository() -> None:
    """Round-trips a throwaway store so nothing touches the real one."""
    import shutil
    import tempfile
    import wave

    workdir = Path(tempfile.mkdtemp(prefix="speaker-repo-"))
    repo = SpeakerRepository(
        library_file=workdir / "library.json", clips_dir=workdir / "clips"
    )
    rng = np.random.default_rng(0)

    def clip(name: str) -> Path:
        path = workdir / "clips" / f"{name}.wav"
        path.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(16000)
            handle.writeframes(np.zeros(16000, dtype="<i2").tobytes())
        return path

    first = repo.enrol(rng.normal(size=256), clip("a1"), meeting="第一次会", speaker="SPEAKER_00")
    assert repo.unassigned, "未标注的样本应该等着认领"
    person = repo.assign(first["id"], "张三")

    second = repo.enrol(rng.normal(size=256), clip("a2"), meeting="第二次会", speaker="SPEAKER_01")
    repo.assign(second["id"], "张三")
    assert len(repo.people) == 1, "同名不该建出第二个人"
    assert repo.roster()[0]["samples"] == 2, repo.roster()
    print(f"张三 现有 {repo.roster()[0]['samples']} 条声纹")

    stranger = repo.enrol(rng.normal(size=256), clip("b1"), meeting="第三次会")
    repo.assign(stranger["id"], "李四")
    repo.unassign(stranger["id"])
    assert stranger in repo.unassigned, "清空标注后应回到未标注"
    repo.assign(stranger["id"], "李四")

    duplicate = repo.enrol(rng.normal(size=256), clip("a3"))
    repo.assign(duplicate["id"], "张三丰")
    moved = repo.merge_people(repo.person_by_name("张三丰")["id"],
                              repo.person_by_name("张三")["id"])
    assert moved == 1 and len(repo.people) == 2, repo.roster()
    print(f"合并后：{ {r['name']: r['samples'] for r in repo.roster()} }")

    reloaded = SpeakerRepository(
        library_file=workdir / "library.json", clips_dir=workdir / "clips"
    )
    assert {r["name"]: r["samples"] for r in reloaded.roster()} == {"张三": 3, "李四": 1}
    assert reloaded.rename_person(reloaded.person_by_name("李四")["id"], "李四光")
    assert set(reloaded.names()) == {"李四光", "张三"}, reloaded.names()
    assert reloaded.delete_person(reloaded.person_by_name("李四光")["id"]) == 1
    assert reloaded.names() == ["张三"]

    shutil.rmtree(workdir, ignore_errors=True)
    print("人员库存储 OK")


def main() -> None:
    use_utf8_output()
    demo_repository()


if __name__ == "__main__":
    main()
