"""Phase 8B — Answer Generator 工厂（可插拔 Provider）。

上层只通过 build_answer_generator() 获取 AnswerGenerator 抽象，切换 provider
只改 app/config.py 的 llm_provider 或传入 provider= 参数，无需改动调用方。
"""

from __future__ import annotations

from app.config import settings
from app.llm.base import AnswerGenerator


class AnswerGeneratorProviderError(ValueError):
    """未知 / 不支持的 provider。"""


def build_answer_generator(provider: str | None = None, **kwargs) -> AnswerGenerator:
    """构造 AnswerGenerator。

    provider=None 时回落到 settings.llm_provider。
    支持："deepseek"（真实，需 DEEPSEEK_API_KEY）、"fake"（确定性桩）。
    未知 provider 直接 fail-fast（抛 AnswerGeneratorProviderError）。
    """
    provider = provider or settings.llm_provider
    if provider == "deepseek":
        # 延迟导入，避免默认测试路径触碰 openai / 环境变量
        from app.llm.deepseek_provider import DeepSeekAnswerGenerator

        return DeepSeekAnswerGenerator(**kwargs)
    if provider == "fake":
        from app.llm.fake import FakeAnswerGenerator

        return FakeAnswerGenerator(**kwargs)
    raise AnswerGeneratorProviderError(f"unknown llm provider: {provider!r}")
