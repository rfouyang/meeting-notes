"""Turn a dialogue transcript into structured meeting notes."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from config.settings import OpenAIConfig, VocabularyConfig, use_utf8_output
from util.openai_helper import OpenAIHelper


class MeetingSummarizer:
    """Assemble the prompts, chunk when the transcript is too long, and write
    the notes.

    Prompts live in config/*.md rather than in this file so they can be edited
    without touching code — they are the part that gets tuned most often.
    """

    def __init__(self, model: str = OpenAIConfig.MODEL, **kwargs) -> None:
        self.notes_template = OpenAIConfig.NOTES_PROMPT_PATH.read_text(encoding="utf-8")
        self.chunk_template = OpenAIConfig.CHUNK_PROMPT_PATH.read_text(encoding="utf-8")
        self.merge_template = OpenAIConfig.MERGE_PROMPT_PATH.read_text(encoding="utf-8")
        self.token_limit = kwargs.get("chunk_token_limit", OpenAIConfig.CHUNK_TOKEN_LIMIT)
        self.people = kwargs.get("people") or VocabularyConfig.people()
        self.places = kwargs.get("places") or VocabularyConfig.places()
        self.organisations = kwargs.get("organisations") or VocabularyConfig.organisations()
        self.technical = kwargs.get("technical") or VocabularyConfig.technical()
        # Appended rather than kept in the .md so the word list stays editable
        # in one place — config — and every call (notes, chunk, merge) gets it.
        self.system_prompt = (
            OpenAIConfig.SYSTEM_PROMPT_PATH.read_text(encoding="utf-8").strip()
            + self.vocabulary_block()
        )
        self.llm = OpenAIHelper(
            instructions=self.system_prompt,
            model=model,
            **{k: v for k, v in kwargs.items() if k in {"api_key", "base_url"}},
        )

    def vocabulary_block(self) -> str:
        """The canonical spellings, as a section of the system prompt.

        Categories are kept apart rather than merged into one list: knowing
        that GTO is a department and GraspNet a model helps the model decide
        whether a mis-heard word is one of them.
        """
        sections = [
            ("人名", self.people),
            ("地名", self.places),
            ("机构 / 部门", self.organisations),
            ("专业术语与项目名", self.technical),
        ]
        return "".join(
            f"\n\n### {label}（照此拼写）\n\n" + "\n".join(f"- {term}" for term in terms)
            for label, terms in sections if terms
        )

    @property
    def structure(self) -> str:
        """The 'shape of the notes' half of the notes prompt, reused when the
        merge step has to produce the same structure from digests."""
        return self.notes_template.split("---")[0].strip()

    @staticmethod
    def split(transcript: str, parts: int) -> list[str]:
        """Split into roughly equal parts on utterance boundaries.

        Cutting mid-utterance would hand the model half a sentence with no
        speaker attached, so paragraphs are the smallest unit.
        """
        paragraphs = [p for p in transcript.split("\n\n") if p.strip()]
        per_part = max(1, -(-len(paragraphs) // parts))
        return [
            "\n\n".join(paragraphs[index:index + per_part])
            for index in range(0, len(paragraphs), per_part)
        ]

    def digest(self, chunk: str, index: int, total: int) -> str:
        print(f"[summarize] 提取第 {index}/{total} 块要点…", flush=True)
        return self.llm.ask(
            self.chunk_template.format(index=index, total=total, transcript=chunk)
        )

    def summarize(self, transcript: str, meta: str) -> str:
        prompt = self.notes_template.format(meta=meta, transcript=transcript)
        tokens = self.llm.estimate_tokens(self.system_prompt + prompt)
        print(f"[summarize] 输入约 {tokens:,} tokens，模型 {self.llm.model}", flush=True)

        if tokens <= self.token_limit:
            print("[summarize] 单次生成纪要…", flush=True)
            return self.llm.ask(prompt)

        # One extra part, because each digest prompt carries its own overhead.
        chunks = self.split(transcript, -(-tokens // self.token_limit) + 1)
        print(f"[summarize] 超出单次上限，分 {len(chunks)} 块提要点后合成", flush=True)
        digests = [
            self.digest(chunk, index, len(chunks))
            for index, chunk in enumerate(chunks, 1)
        ]
        joined = "\n\n".join(
            f"### 第 {index} 部分\n\n{digest}" for index, digest in enumerate(digests, 1)
        )
        print("[summarize] 合成完整纪要…", flush=True)
        return self.llm.ask(
            self.merge_template.format(structure=self.structure, meta=meta, digests=joined)
        )


def demo_vocabulary() -> None:
    """Offline: the term files load, and every word reaches the instructions."""
    for label, path, terms in (
        ("人名", VocabularyConfig.PERSON_FILE, VocabularyConfig.people()),
        ("地名", VocabularyConfig.PLACE_FILE, VocabularyConfig.places()),
        ("机构", VocabularyConfig.ORGANISATION_FILE, VocabularyConfig.organisations()),
        ("术语", VocabularyConfig.TECHNICAL_FILE, VocabularyConfig.technical()),
    ):
        print(f"{label} {path.name:20} {len(terms):>2} 条  {'、'.join(terms) or '（空）'}")

    summarizer = MeetingSummarizer.__new__(MeetingSummarizer)   # no API key needed
    summarizer.people = VocabularyConfig.people()
    summarizer.places = VocabularyConfig.places()
    summarizer.organisations = VocabularyConfig.organisations()
    summarizer.technical = VocabularyConfig.technical()
    block = summarizer.vocabulary_block()

    for term in VocabularyConfig.all_terms():
        assert f"- {term}" in block, f"{term} 没进提示词"
    print(f"\n共 {len(VocabularyConfig.all_terms())} 条，全部进入提示词 OK")

    # Comment lines and blanks in the .txt must not become "terms".
    assert not any(t.startswith("#") for t in VocabularyConfig.all_terms()), "注释行被当成词了"
    assert all(t.strip() for t in VocabularyConfig.all_terms()), "空行被当成词了"
    print("注释与空行已忽略 OK")

    summarizer.people = summarizer.places = []
    summarizer.organisations = summarizer.technical = []
    assert summarizer.vocabulary_block() == "", "词表为空时不该留空标题"
    print("空词表 OK")


def demo_summarize() -> None:
    """Runs a short fake meeting through the real API.

    The transcript is built to exercise the parts that are easy to get wrong:
    mis-heard proper nouns, a commitment with both deliverable and date, one
    with neither, and work nobody claimed.
    """
    transcript = "\n\n".join([
        "[00:00:00] **张三**：今天对一下 Q3 排期，重点是 fast leo 的定位精度能不能达标。",
        # 完整承诺：有交付物、有时间
        "[00:00:12] **李四**：我这边在 unreal CV 里搭好仿真了，抓取用的 grasp net。"
        "下周五之前我出一份精度对比报告，把 fast leo 和基线放一起。",
        # 有承诺但没时间没交付物；中文机构名没有英文，必须原样保留
        "[00:00:30] **王五**：南洋理工那边 gab m 的评测我来对接，哈佛的数据我也去催，"
        "北京人行和智元那两家我一并跟。",
        "[00:00:45] **张三**：T and S 和 GTO 都要看这个结果。falcon 那条线我来跟，"
        "月底前给他们一个结论。",
        # 无人认领
        "[00:01:02] **李四**：HTX 的接口谁来定？这个还没人管。",
        "[00:01:10] **张三**：先放着，下次会再说。",
    ])
    meta = "- 文件：demo\n- 时长：00:01:15\n- 发言分布：张三、李四、王五"

    summarizer = MeetingSummarizer()
    print(f"结构说明 {len(summarizer.structure)} 字，分块阈值 {summarizer.token_limit:,} tokens")
    notes = summarizer.summarize(transcript, meta)
    print(notes)

    print("\n--- 检查 ---")
    for heading in ("讨论要点", "Goal", "Next Step", "需要补充的信息"):
        assert heading in notes, f"纪要里没有「{heading}」"
    print(f"六节结构齐全 OK")

    # Entries with no English form must survive as written, not get translated.
    for chinese in ("北京人行", "智元"):
        if chinese in VocabularyConfig.all_terms():
            assert chinese in notes, f"{chinese} 没有按词表原文保留"
    print("无英文名的中文条目按原文保留 OK")

    restored = [term for term in VocabularyConfig.all_terms() if term in notes]
    print(f"还原出的专有名词（{len(restored)}）：{'、'.join(restored)}")


def demo_split() -> None:
    """Offline check: splitting must not lose or reorder anything."""
    transcript = "\n\n".join(f"[00:0{i}:00] **A**：第{i}句" for i in range(9))
    for parts in (1, 2, 3, 4):
        chunks = MeetingSummarizer.split(transcript, parts)
        assert "\n\n".join(chunks) == transcript, f"parts={parts} 内容丢失或错序"
        assert all(chunk.strip() for chunk in chunks), chunks
        print(f"parts={parts} -> {len(chunks)} 块，段数 {[c.count(chr(10) * 2) + 1 for c in chunks]}")
    assert MeetingSummarizer.split("", 3) == []
    print("split OK")


def main() -> None:
    use_utf8_output()
    demo_split()
    demo_vocabulary()
    demo_summarize()


if __name__ == "__main__":
    main()
