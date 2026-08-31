"""会议记录里的业务形状。

`Segment` and `Turn` are not re-exported here on purpose: they belong to the
util helpers that produce them, so whoever calls a helper gets its shape from
the same import instead of reaching past it into a shared types module.
"""

from __future__ import annotations

from typing import TypedDict


class Utterance(TypedDict):
    """A recognised segment with a speaker attached — the transcript's unit.

    Unlike a diarization `Turn`, `speaker` here may already be a real
    person's name: step 2 resolves cluster ids to people before the
    transcript is built.
    """

    start: float
    end: float
    speaker: str
    text: str