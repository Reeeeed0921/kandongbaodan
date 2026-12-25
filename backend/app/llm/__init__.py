"""Phase 8B — LLM / Answer Generator 模块。

导出：AnswerGenerator 抽象、具体实现、工厂。上层只依赖 AnswerGenerator。
"""

from app.llm.base import AnswerGenerator
from app.llm.fake import FakeAnswerGenerator
from app.llm.factory import AnswerGeneratorProviderError, build_answer_generator

__all__ = [
    "AnswerGenerator",
    "FakeAnswerGenerator",
    "build_answer_generator",
    "AnswerGeneratorProviderError",
]
