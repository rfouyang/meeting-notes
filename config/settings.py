"""Project configuration, split by domain. Loaded once from .env."""

from pathlib import Path
import sys

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def use_utf8_output() -> None:
    """Make stdout/stderr able to print Chinese.

    Windows consoles default to a legacy codepage, so printing a speaker name
    or a transcript line raises UnicodeEncodeError — which, inside a try block,
    looks like the operation itself failed. Entry points call this first.
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


class PathConfig:
    """哪些目录存什么。

    Raw audio and the people library are the two things that cannot be
    regenerated, so they live under data/ and are **never** deleted by any
    tooling. Everything under output/ and data/cache/ is derived and can be
    rebuilt from them.
    """

    BASE_DIR = BASE_DIR

    # --- 不可再生，永不删除 ---
    # 会议录音的原始音频。
    MEETING_DIR = BASE_DIR / "data" / "meeting"
    # 人员库与声纹样本。
    SPEAKER_DIR = BASE_DIR / "data" / "speaker"
    # 生成的文字稿与纪要。重跑能再生，但那要花转写和 API 的钱，所以也不删。
    OUTPUT_DIR = BASE_DIR / "output" / "meeting"
    # 词汇表，手工维护的。
    TERM_DIR = BASE_DIR / "data" / "term"

    # --- 可随时重建 ---
    # Transcoded wav and cached transcripts. Re-running a meeting after fixing
    # speaker names must not pay for transcription twice.
    CACHE_DIR = BASE_DIR / "data" / "cache"
    # Downloaded weights live with the project rather than in the user-wide
    # HuggingFace cache, so the whole thing is self-contained and easy to wipe.
    MODEL_DIR = BASE_DIR / "model"

    # 清理工具只允许碰这两个。
    DISPOSABLE = (CACHE_DIR,)
    PROTECTED = (MEETING_DIR, SPEAKER_DIR, OUTPUT_DIR, TERM_DIR)


class AudioConfig:
    """Both whisper and pyannote want 16kHz mono PCM, so everything is
    normalised to that once, up front."""

    SAMPLE_RATE = 16_000
    CHANNELS = 1
    CODEC = "pcm_s16le"
    SUPPORTED_SUFFIXES = {
        ".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma",
        ".mp4", ".mkv", ".mov", ".webm", ".avi",
    }
    INSTALL_HINT = "winget install --id Gyan.FFmpeg -e"


class RecordingConfig:
    """Live capture of mic + system audio.

    Recording at 48kHz rather than the pipeline's 16kHz because that is the
    rate WASAPI actually runs at — resampling once in ffmpeg later beats
    fighting the driver here.
    """

    SAMPLE_RATE = 48_000
    # ~0.1s per read: small enough that stop() responds promptly, large enough
    # not to spin the capture threads.
    BLOCK_FRAMES = 4_800
    JOIN_TIMEOUT = 5.0
    # Also keep the unmixed sides, so a garbled passage can be traced to
    # whichever side produced it.
    KEEP_TRACKS = True
    UI_HOST = "127.0.0.1"
    UI_PORT = 7862


class TranscribeConfig:
    MODEL = "large-v3"
    # auto resolves to cuda when torch sees a GPU, else cpu.
    DEVICE = "auto"
    # Empty picks per device: float16 on GPU, int8 on CPU.
    COMPUTE_TYPE = ""
    # None auto-detects. Set to "zh" / "en" when the meeting language is known.
    LANGUAGE = None
    BEAM_SIZE = 5
    VAD_SILENCE_MS = 500


class DiarizeConfig:
    """Speaker diarization runs locally; the token is only used to download
    the model weights, which are gated behind a licence click-through."""

    MODEL = "pyannote/speaker-diarization-3.1"
    TOKEN_ENV = "HF_TOKEN"
    # All three are separately gated and all three must be accepted: 3.1 pulls
    # in segmentation-3.0, and pyannote.audio 4.x additionally pulls
    # community-1 for its speaker embeddings. Accepting only the first still
    # fails with a 403, naming whichever repo it reached.
    LICENCE_URLS = (
        "https://hf.co/pyannote/speaker-diarization-3.1",
        "https://hf.co/pyannote/segmentation-3.0",
        "https://hf.co/pyannote/speaker-diarization-community-1",
    )


class SpeakerConfig:
    """The people database and their voice samples.

    People are first-class records and one person holds many voice samples
    (1:N): the same colleague sounds different on a headset, a phone and a
    conference-room mic, and shows up across many meetings. Samples are kept
    separate rather than averaged into one vector per person, so any one of
    them can produce the match.
    """

    LIBRARY_DIR = PathConfig.SPEAKER_DIR
    LIBRARY_FILE = LIBRARY_DIR / "library.json"
    CLIPS_DIR = LIBRARY_DIR / "clips"
    # Cosine similarity above which a voice is auto-assigned to a person.
    # pyannote embeddings put same-speaker pairs around 0.7-0.95 and different
    # speakers below ~0.4; 0.55 leaves room for channel differences without
    # inviting false matches. Every comparison is logged with its score.
    MATCH_THRESHOLD = 0.55
    # Between this and MATCH_THRESHOLD the guess is offered as a suggestion to
    # confirm rather than applied. Below it the sample is left blank for the
    # user to name.
    SUGGEST_THRESHOLD = 0.40
    # Stop collecting new samples for a person once they have this many
    # confirmed ones — a regular attendee would otherwise accumulate a clip
    # per meeting forever, and the later ones add nothing to matching.
    MAX_SAMPLES_PER_PERSON = 8
    # Seconds of speech kept per sample clip — enough to recognise a voice by
    # ear when labelling, short enough to skim through a backlog.
    CLIP_SECONDS = 12.0
    # Below this a cluster is too thin to be worth enrolling.
    MIN_CLIP_SECONDS = 2.0


class VocabularyConfig:
    """会议里反复出现、但语音识别一定听不准的专有名词。

    Whisper hears "fast leo" for FastLio and "梯艾斯" for T&S unless it is
    told these exist. The lists are fed to it as a hint before transcription,
    and given to the summariser as the one correct spelling.

    The words live in `data/term/*.txt`, one per line, so adding one needs no
    code change. They are read on each access rather than cached at import,
    so editing a file takes effect on the next run without a restart.
    """

    # 人名 / 地名 / 机构与部门 / 专业术语，分开四个文件。
    PERSON_FILE = PathConfig.TERM_DIR / "person.txt"
    PLACE_FILE = PathConfig.TERM_DIR / "place.txt"
    ORGANISATION_FILE = PathConfig.TERM_DIR / "organisation.txt"
    TECHNICAL_FILE = PathConfig.TERM_DIR / "technical.txt"

    @staticmethod
    def read_terms(path: Path) -> list[str]:
        """One term per line. Blank lines and `#` comments are ignored.

        A missing file is not an error — a category you have nothing for yet
        should not stop a meeting from being summarised.
        """
        if not path.exists():
            return []
        terms = []
        for line in path.read_text(encoding="utf-8").splitlines():
            word = line.strip()
            if word and not word.startswith("#") and word not in terms:
                terms.append(word)
        return terms

    @classmethod
    def people(cls) -> list[str]:
        return cls.read_terms(cls.PERSON_FILE)

    @classmethod
    def places(cls) -> list[str]:
        return cls.read_terms(cls.PLACE_FILE)

    @classmethod
    def organisations(cls) -> list[str]:
        return cls.read_terms(cls.ORGANISATION_FILE)

    @classmethod
    def technical(cls) -> list[str]:
        return cls.read_terms(cls.TECHNICAL_FILE)

    @classmethod
    def all_terms(cls) -> list[str]:
        seen = []
        for term in [*cls.people(), *cls.places(),
                     *cls.organisations(), *cls.technical()]:
            if term not in seen:
                seen.append(term)
        return seen


class TranscriptionConfig:
    UNKNOWN_SPEAKER = "未知说话人"
    # Same speaker, gap below this, and the lines are joined into one turn.
    # Meeting speech pauses a lot; 2s keeps sentences together without
    # swallowing a genuine hand-off to another person.
    MERGE_GAP_SECONDS = 2.0
    # Cap on a merged block. A merged block keeps only its first timestamp, so
    # without this one long monologue — or a whole no-diarize run — collapses
    # into a single [00:00:00], and the notes lose the citations that make
    # each action item traceable back to the audio.
    MERGE_MAX_SECONDS = 45.0


class OpenAIConfig:
    MODEL = "gpt-5.5"
    PROMPT_DIR = BASE_DIR / "config"
    SYSTEM_PROMPT_PATH = PROMPT_DIR / "system_prompt.md"
    NOTES_PROMPT_PATH = PROMPT_DIR / "notes_prompt.md"
    CHUNK_PROMPT_PATH = PROMPT_DIR / "chunk_prompt.md"
    MERGE_PROMPT_PATH = PROMPT_DIR / "merge_prompt.md"
    # Above this many input tokens the transcript is digested in parts and
    # then merged, instead of being sent in one request.
    CHUNK_TOKEN_LIMIT = 100_000
    FALLBACK_ENCODING = "o200k_base"
