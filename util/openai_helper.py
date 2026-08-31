"""OpenAI Responses API: one-shot asks with a fixed system prompt."""

from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from openai import OpenAI

from config.settings import OpenAIConfig, use_utf8_output


class OpenAIHelper:
    """Send a prompt, get text back. No conversation memory — every meeting
    note is a single stateless request."""

    def __init__(
        self,
        instructions: str,
        model: str = OpenAIConfig.MODEL,
        **kwargs,
    ) -> None:
        self.client = OpenAI(**{k: v for k, v in kwargs.items() if k in {"api_key", "base_url"}})
        self.model = model
        self.instructions = instructions
        self.encoding = None

    def ask(self, prompt: str) -> str:
        response = self.client.responses.create(
            model=self.model,
            instructions=self.instructions,
            input=prompt,
        )
        return (response.output_text or "").strip()

    def estimate_tokens(self, text: str) -> int:
        """Exact with tiktoken installed, otherwise a character-based estimate.

        Only used to decide whether the transcript needs chunking, so being a
        few percent off is harmless — but treating Chinese as ~4 chars/token
        would not be, hence the CJK split in the fallback.
        """
        if self.encoding is None:
            try:
                import tiktoken

                try:
                    self.encoding = tiktoken.encoding_for_model(self.model)
                except KeyError:
                    self.encoding = tiktoken.get_encoding(OpenAIConfig.FALLBACK_ENCODING)
            except ImportError:
                self.encoding = False

        if self.encoding is False:
            cjk = sum(1 for character in text if "一" <= character <= "鿿")
            return int(cjk + (len(text) - cjk) / 3.5)
        return len(self.encoding.encode(text))


def demo_ask() -> None:
    llm = OpenAIHelper(instructions="你是一个简洁的助手，只回答问题本身。")
    sample = "今天我们对一下 Q3 的排期，接口那块我周三之前给出来。"
    print(f"模型: {llm.model}")
    print(f"估算 tokens: {llm.estimate_tokens(sample)} (原文 {len(sample)} 字)")
    print("提问: 用一句话说明什么是会议纪要？")
    print("回答:", llm.ask("用一句话说明什么是会议纪要？"))


def main() -> None:
    use_utf8_output()
    demo_ask()


if __name__ == "__main__":
    main()
