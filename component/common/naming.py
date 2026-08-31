"""How a meeting gets its name on disk.

Shared by the recorder and the UI so a meeting recorded from the page and one
recorded from a script land in the same place under the same rules.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from datetime import datetime
import json

from config.settings import use_utf8_output

# Kept in names because meeting titles read badly without them; everything
# else is dropped so the result is always a usable folder name.
SAFE_PUNCTUATION = " -_（）()"


def meeting_folder_name(title: str | None) -> str:
    """A folder name from the meeting title, or a timestamp when it is empty."""
    cleaned = "".join(
        character for character in (title or "").strip()
        if character.isalnum() or character in SAFE_PUNCTUATION
    ).strip()
    return cleaned or f"meeting-{datetime.now():%Y%m%d-%H%M%S}"


def parse_speaker_names(raw: str | None) -> dict[str, str]:
    """Map cluster labels to people: a JSON file, or `SPEAKER_00=张三,...`.

    Lives here rather than with the command line because it is a domain rule
    — how a diarization label becomes a person — and the UI may want it too.
    """
    if not raw:
        return {}
    path = Path(raw)
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    names = {}
    for pair in raw.split(","):
        if "=" not in pair:
            raise ValueError(f"说话人映射格式不对：{pair!r}，应为 SPEAKER_00=张三")
        label, name = pair.split("=", 1)
        names[label.strip()] = name.strip()
    return names


def demo_naming() -> None:
    cases = [
        "Q3 排期评审",
        "  周会  ",
        "release/2026-Q3 * planning?",
        "",
        None,
        "///",
    ]
    for title in cases:
        print(f"{str(title)!r:35} -> {meeting_folder_name(title)}")

    assert meeting_folder_name("Q3 排期评审") == "Q3 排期评审"
    assert meeting_folder_name("release/2026-Q3 * planning?") == "release2026-Q3  planning"
    # Anything that reduces to nothing must still yield a usable folder name.
    for empty in ("", None, "///", "   "):
        assert meeting_folder_name(empty).startswith("meeting-"), empty
    print("\n会议命名 OK")


def main() -> None:
    use_utf8_output()
    demo_naming()


if __name__ == "__main__":
    main()
