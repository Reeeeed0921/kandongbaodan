"""Phase 8B/8C — DeepSeek Answer Generator（OpenAI 兼容 API）。

安全约束（来自 spec）：
- API Key 通过 os.getenv("DEEPSEEK_API_KEY") 读取；本地 .env 可由配置模块补入，
  绝不写进代码 / 日志 / Git。
- 构造时若 Key 缺失或为空 → fail fast（RuntimeError），不 fallback 到任何硬编码值。
- 绝不打印 API Key。
- 仅在真实调用路径（KDBD_DEEPSEEK_SMOKE / KDBD_RAG_E2E_SMOKE / 真实请求）才会实例化本类；
  默认测试使用 FakeAnswerGenerator，不会 import / 连接 openai。

结构化输出（Phase 8C item 4）：
- 要求模型只返回 JSON：{"answer":..., "citation_ids":["E1",...], "insufficient_evidence":bool}
- 后端 JSON 解析 → schema 校验 → citation_id 校验（必须 ∈ EvidencePack）
  → 从 EvidenceItem 程序映射 page_start/page_end/chunk_id（模型不得决定这些）
- 以下视为 invalid（item 5）：JSON 解析失败 / citation_ids 类型错误 / E99 不存在 /
  insufficient_evidence=false 但 citation_ids 为空 / answer 为空
- 允许最多 1 次 retry；retry 后仍失败 → 抛 RAGGenerationError（受控错误）

指标（item 11/14/16）：记录 last_prompt_tokens / last_completion_tokens / last_latency_s /
llm_call_count，供 E2E smoke 报告使用。
"""

from __future__ import annotations

import json
import os
import re
import time

from app.config import settings
from app.evidence.builder import render_evidence_context
from app.llm.base import AnswerGenerator, RAGGenerationError
from app.schemas.evidence import AnswerCitation, EvidencePack, GroundedAnswer

# 惰性导入：默认测试路径不依赖 openai；仅真实 provider 实例化时用到。
try:  # pragma: no cover - import guard
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment]

# citation id 形如 E1 / E23（严格匹配，拒绝 E99 不存在于 pack 的情况）
_CITATION_ID_RE = re.compile(r"^E\d+$")


_SYSTEM_PROMPT = (
    "你是一个保险保单条款问答助手。只能依据下面提供的【证据】回答用户问题。\n"
    "你必须只返回一个 JSON 对象，不要包含任何额外文字，也不要使用 markdown 代码块。\n"
    "JSON 字段：\n"
    "  answer: 字符串，基于证据的回答；关键事实用 [E1]、[E2] 等标记引用证据编号。\n"
    "  citation_ids: 字符串数组，列出正文实际引用到的全部证据编号（只能取自提供的 E1..En）。\n"
    "  insufficient_evidence: 布尔值，证据不能完整回答个人问题时为 true；仍须保留已引用条款的 citation_ids。\n"
    "要求：\n"
    "1. 所有结论必须来自证据文本，不得编造、不得补充证据之外的条款内容。\n"
    "2. 不得自行决定页码或 chunk 编号——页码由系统从证据映射，你只需给出 evidence 编号。\n"
    "3. 缺少个人保险单时，不能推断金额或日期，insufficient_evidence 置 true；"
    "若条款已说明相关规则或需要保险单，应引用该条款并保留 citation_ids。"
    "只有完全没有可引用依据、正文也未引用证据时，citation_ids 才为 []。正文每个 E 编号必须在 citation_ids 中列出。\n"
    "4. 区分本合同的保险期间、交费期间及被豁免的其他合同范围，不能将不同合同对象的期间限制混用。"
    "遇到复合问题，分别给出各项的对应原文依据；个人金额、年期或日期需保险单载明而未提供时明确说明。\n"
    "5. 目录和阅读指引只能用于导航，不能替代对应的正文条款作为责任或期间约定的依据。\n"
)


class DeepSeekAnswerGenerator(AnswerGenerator):
    """通过 DeepSeek OpenAI 兼容接口生成带引用的回答（结构化 JSON 输出）。"""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        temperature: float = 0.0,
        max_retries: int = 1,
    ) -> None:
        self._model = model or settings.deepseek_model
        self._base_url = base_url or settings.deepseek_base_url

        # 关键安全点：Key 只从环境变量读取，缺失即 fail fast。
        key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY")
        if not key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")
        self._api_key = key  # 仅在内存中存在，绝不落盘 / 打印

        if OpenAI is None:
            raise RuntimeError(
                "openai package is not installed; cannot use DeepSeekAnswerGenerator"
            )

        self._client = OpenAI(api_key=self._api_key, base_url=self._base_url)
        self._temperature = temperature
        self._max_retries = max_retries

        # 指标（供 E2E 报告）
        self.llm_call_count = 0
        self.last_prompt_tokens = 0
        self.last_completion_tokens = 0
        self.last_latency_s = 0.0

    @property
    def name(self) -> str:
        return f"deepseek:{self._model}"

    def _build_user_prompt(self, query: str, context: str) -> str:
        return (
            f"【证据】\n{context}\n\n"
            f"【用户问题】\n{query}\n\n"
            "请仅返回要求的 JSON 对象："
        )

    @staticmethod
    def _strip_fences(text: str) -> str:
        """去掉模型偶尔包裹的 ```json ... ``` 围栏。"""
        t = text.strip()
        if t.startswith("```"):
            t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
            t = re.sub(r"\n?```$", "", t)
        return t.strip()

    def _call_api(self, query: str, context: str) -> str:
        t0 = time.time()
        resp = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": self._build_user_prompt(query, context)},
            ],
            temperature=self._temperature,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
        )
        self.llm_call_count += 1
        self.last_latency_s = time.time() - t0
        usage = getattr(resp, "usage", None)
        if usage is not None:
            self.last_prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
            self.last_completion_tokens = getattr(usage, "completion_tokens", 0) or 0
        return resp.choices[0].message.content or ""

    def _validate_and_build(
        self, raw: str, pack: EvidencePack
    ) -> tuple[GroundedAnswer | None, bool]:
        """解析 + 校验 + 映射。返回 (GroundedAnswer, is_valid)。

        invalid 情形（item 5）：JSON 解析失败 / citation_ids 类型错误 /
        E99 不存在 / insufficient=false 但 citation_ids 为空 / answer 为空。
        """
        try:
            data = json.loads(self._strip_fences(raw))
        except (json.JSONDecodeError, ValueError):
            return None, False
        if not isinstance(data, dict):
            return None, False

        answer = data.get("answer")
        citation_ids = data.get("citation_ids", [])
        insufficient = bool(data.get("insufficient_evidence", False))

        if not isinstance(answer, str) or not answer.strip():
            return None, False
        if not isinstance(citation_ids, list) or not all(
            isinstance(x, str) for x in citation_ids
        ):
            return None, False

        by_id = {ev.evidence_id: ev for ev in pack.evidences}
        seen: set[str] = set()
        resolved: list[AnswerCitation] = []
        for cid in citation_ids:
            if cid in seen:
                continue
            if not _CITATION_ID_RE.match(cid) or cid not in by_id:
                return None, False  # E99 不存在 或 格式错误
            ev = by_id[cid]
            resolved.append(
                AnswerCitation(
                    evidence_id=ev.evidence_id,
                    page_start=ev.page_start,
                    page_end=ev.page_end,
                    chunk_id=ev.chunk_id,
                )
            )
            seen.add(cid)

        inline_ids=set(re.findall(r'(?<![A-Za-z0-9_])E\d+(?![A-Za-z0-9_])',answer))
        if not inline_ids.issubset(seen):
            return None, False

        if insufficient:
            # Missing personal facts and having source-backed contract rules
            # can coexist. Do not discard the valid rule citations or fabricate
            # replacement identifiers from the answer's text.
            return (
                GroundedAnswer(answer=answer, citations=resolved, insufficient_evidence=True),
                True,
            )

        if len(resolved) == 0:
            # insufficient=false 但没有任何有效引用 → invalid
            return None, False

        return (
            GroundedAnswer(
                answer=answer, citations=resolved, insufficient_evidence=False
            ),
            True,
        )

    def generate(self, query: str, pack: EvidencePack) -> GroundedAnswer:
        # 没有任何证据 → 直接标记为证据不足，跳过 LLM 调用（item 6：LLM call count = 0）
        if not pack.evidences:
            return GroundedAnswer(answer="", citations=[], insufficient_evidence=True)

        allowed = json.dumps([ev.evidence_id for ev in pack.evidences], ensure_ascii=False)
        context = (
            f"本次唯一合法证据编号列表：{allowed}。\n"
            "证据编号由系统给定，与条款号、页码不同。一条证据可包含多个条款，"
            "引用其中不同条款时仍须使用该证据的原编号，不得新增或重编 E 编号。\n\n"
            + render_evidence_context(pack)
        )
        last_err: object = "no attempts"
        for _ in range(self._max_retries + 1):
            try:
                raw = self._call_api(query, context)
            except Exception as exc:  # 网络 / API 错误
                last_err = exc
                continue
            grounded, ok = self._validate_and_build(raw, pack)
            if ok and grounded is not None:
                return grounded
            last_err = "invalid structured output"
            context += f"\n上次输出未通过结构校验。请重新核对 JSON 和引用编号，合法编号仅为 {allowed}。"
        raise RAGGenerationError(
            f"DeepSeek 生成结果校验失败（已重试 {self._max_retries} 次）：{last_err}"
        )
