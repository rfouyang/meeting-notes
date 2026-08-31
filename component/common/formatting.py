"""会议里各处共用的展示格式。

Lives in common rather than on one of the steps: the transcript, the meta
block and the recording panel all show durations, so hanging it off any one
step would make the others depend on that step for a formatting rule.
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.settings import use_utf8_output


def format_timestamp(seconds: float) -> str:
    """Seconds as HH:MM:SS — the form the transcript cites."""
    total = int(seconds)
    return f"{total // 3600:02d}:{total % 3600 // 60:02d}:{total % 60:02d}"


def demo_formatting() -> None:
    cases = [0, 5, 59, 60, 61, 599, 3599, 3600, 3661, 45296.7]
    for seconds in cases:
        print(f"{seconds:>10} -> {format_timestamp(seconds)}")

    assert format_timestamp(0) == "00:00:00"
    assert format_timestamp(61) == "00:01:01"
    assert format_timestamp(3661) == "01:01:01"
    # Fractional seconds truncate rather than round, so a timestamp never
    # points past the moment it labels.
    assert format_timestamp(45296.7) == "12:34:56"
    print("\n时间格式 OK")


def main() -> None:
    use_utf8_output()
    demo_formatting()


if __name__ == "__main__":
    main()
