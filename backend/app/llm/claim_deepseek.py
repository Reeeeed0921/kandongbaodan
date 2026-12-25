"""Phase 9.7 — DeepSeek Claim Verification Generator。

安全约束（与 DeepSeekAnswerGenerator 一致）：
- API Key 从 os.getenv("DEEPSEEK_API_KEY") 读取；本地 .env 可由配置模块补入，
  绝不打印 / 进日志 / 提交 Git。
- 缺失即 fail fast（RuntimeError），不 fallback 到任何硬编码值。
- 绝不打印 API Key 或完整 Evidence 文本。

与 /ask 的差异：
- 独立 system prompt（核查销售说法，而非直接问答）
- 独立输出 Schema（claim_type / verdict / reason_codes / explanation /
  conditions / citation_ids），不复用 GroundedAnswer
- citation 的 page / chunk_id / text 一律由后端从 EvidencePack 映射

LLM 只允许看到：claim + EvidencePack。
"""

from __future__ import annotations

import json
import os
import re
import time

from app.config import settings
from app.evidence.builder import render_evidence_context
from app.llm.claim_base import ClaimVerificationError, ClaimVerificationGenerator
from app.schemas.claim import (
    ClaimType,
    ClaimVerificationResult,
    ClaimVerdict,
    ReasonCode,
    validate_verdict_consistency,
)
from app.schemas.evidence import EvidencePack

# 惰性导入：默认测试路径不依赖 openai
try:  # pragma: no cover - import guard
    from openai import OpenAI
except ImportError:  # pragma: no cover
    OpenAI = None  # type: ignore[assignment]

_CITATION_ID_RE = re.compile(r"^E\d+$")

_SYSTEM_PROMPT = (
    "你是一个保险保单条款核查助手，负责判断「销售人员的说法」是否被合同条款支持。\n"
    "你只能依据下面提供的【合同证据】判断，不得使用未提供的保险常识。\n"
    "你必须只返回一个 JSON 对象，不要包含任何额外文字，也不要使用 markdown 代码块。\n"
    "JSON 字段：\n"
    "  claim_type: 字符串，取值之一：coverage / exclusion / premium / payment_period /\n"
    "      insurance_period / waiting_period / grace_period / cooling_off_period / benefit_amount /\n"
    "      surrender / cash_value / eligibility / renewal / termination /\n"
    "      claim_process / other\n"
    "  verdict: 字符串，取值之一：supported / supported_with_conditions /\n"
    "      partially_supported / contradicted / not_found / unclear / not_verifiable\n"
    "  reason_codes: 字符串数组，可为空[]，取值只能来自：waiting_period / grace_period /\n"
    "      deductible / coverage_scope / exclusion / eligibility_condition / time_limit /\n"
    "      amount_limit / hospital_restriction / cash_value / surrender_rule /\n"
    "      payment_obligation / policy_definition / renewal_condition /\n"
    "      termination_condition / missing_evidence / conflicting_clauses /\n"
    "      multiple_conditions / other\n"
    "  explanation: 字符串，基于证据的解释。\n"
    "  conditions: 字符串数组。当 verdict 为 supported_with_conditions 或\n"
    "      partially_supported 时，列出合同中实际存在的前提/限制（必须来自证据，\n"
    "      不得凭常识补充保险规则）；否则可为 []。\n"
    "  citation_ids: 字符串数组，你实际依据的证据编号（只能取自提供的 E1..En）。\n"
    "判定要求：\n"
    "1. 所有结论必须来自证据文本，不得编造、不得补充证据之外的条款内容。\n"
    "2. 不得自行决定页码或 chunk 编号——页码由系统从证据映射，你只需给出 evidence 编号。\n"
    "3. 不得猜测销售人员的意图，不得评价销售是否撒谎。\n"
    "4. **不得把 absence of evidence（没找到证据）当作 contradiction（合同否定）。**\n"
    "   若证据不足以支持或反驳，应判 not_found 或 unclear，而不是 contradicted。\n"
    "5. supported 表示证据明确支持；若合同存在重要前提/限制，用 supported_with_conditions。\n"
    "6. 若说法只是主观价值判断或市场比较（如“最划算”“最好”），判 not_verifiable，\n"
    "   此时 citation_ids 应为 []。\n"
)


class DeepSeekClaimVerificationGenerator(ClaimVerificationGenerator):
    """通过 DeepSeek OpenAI 兼容接口核查销售说法（结构化 JSON 输出）。"""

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

        key = api_key if api_key is not None else os.getenv("DEEPSEEK_API_KEY")
        if not key:
            raise RuntimeError("DEEPSEEK_API_KEY is not configured")
        self._api_key = key  # 仅内存，绝不落盘 / 打印

        if OpenAI is None:
            raise RuntimeError(
                "openai package is not installed; cannot use DeepSeekClaimVerificationGenerator"
            )
        self._client = OpenAI(api_key=self._api_key, base_url=self._base_url)
        self._temperature = temperature
        self._max_retries = max_retries

        self._llm_call_count = 0
        self._retry_count = 0
        self.last_latency_s = 0.0

    @property
    def name(self) -> str:
        return f"deepseek-claim:{self._model}"

    @property
    def llm_call_count(self) -> int:
        return self._llm_call_count

    @property
    def structured_retry_count(self) -> int:
        return self._retry_count

    @staticmethod
    def _strip_fences(text: str) -> str:
        t = text.strip()
        if t.startswith("```"):
            t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
            t = re.sub(r"\n?```$", "", t)
        return t.strip()

    def _call_api(self, claim: str, context: str) -> str:
        t0 = time.time()
        resp = self._client.chat.completions.create(
            model=self._model,
            messages=[
                {"role": "system", "content": _SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"【合同证据】\n{context}\n\n"
                        f"【待核查的销售说法】\n{claim}\n\n"
                        "请仅返回要求的 JSON 对象："
                    ),
                },
            ],
            temperature=self._temperature,
            response_format={"type": "json_object"},
            extra_body={"thinking": {"type": "disabled"}},
        )
        self._llm_call_count += 1
        self.last_latency_s = time.time() - t0
        return resp.choices[0].message.content or ""

    def _validate_and_build(
        self, raw: str, claim: str, pack: EvidencePack
    ) -> tuple[ClaimVerificationResult | None, bool]:
        """解析 + 枚举校验 + citation 安全映射 + verdict 一致性。"""
        try:
            data = json.loads(self._strip_fences(raw))
        except (json.JSONDecodeError, ValueError):
            return None, False
        if not isinstance(data, dict):
            return None, False

        # 枚举校验（非法枚举值 → invalid）
        try:
            claim_type = ClaimType(data.get("claim_type"))
            verdict = ClaimVerdict(data.get("verdict"))
        except (ValueError, TypeError):
            return None, False

        raw_reasons = data.get("reason_codes", []) or []
        if not isinstance(raw_reasons, list):
            return None, False
        reason_codes: list[ReasonCode] = []
        for r in raw_reasons:
            try:
                reason_codes.append(ReasonCode(r))
            except (ValueError, TypeError):
                return None, False  # 非法 reason_code 直接判 invalid

        explanation = data.get("explanation")
        if not isinstance(explanation, str) or not explanation.strip():
            return None, False

        raw_conditions = data.get("conditions", []) or []
        if not isinstance(raw_conditions, list) or not all(
            isinstance(c, str) for c in raw_conditions
        ):
            return None, False
        conditions = [c.strip() for c in raw_conditions if c.strip()]

        citation_ids = data.get("citation_ids", []) or []
        if not isinstance(citation_ids, list) or not all(
            isinstance(x, str) for x in citation_ids
        ):
            return None, False

        # citation 安全：E99 / 格式错误 → invalid；重复去重
        by_id = {ev.evidence_id: ev for ev in pack.evidences}
        seen: set[str] = set()
        resolved_ids: list[str] = []
        for cid in citation_ids:
            if cid in seen:
                continue
            if not _CITATION_ID_RE.match(cid) or cid not in by_id:
                return None, False
            seen.add(cid)
            resolved_ids.append(cid)

        # verdict 一致性（item 6）
        problems = validate_verdict_consistency(
            verdict=verdict,
            citation_count=len(resolved_ids),
            conditions=conditions,
            explanation=explanation,
            has_evidence=bool(pack.evidences),
        )
        if problems:
            return None, False

        result = ClaimVerificationResult.from_generator(
            policy_id=pack.policy_id,
            claim=claim,
            claim_type=claim_type,
            verdict=verdict,
            reason_codes=reason_codes,
            explanation=explanation.strip(),
            conditions=conditions,
            citation_ids=resolved_ids,
            pack=pack,
        )
        return result, True

    def verify(self, claim: str, pack: EvidencePack) -> ClaimVerificationResult:
        # 无证据：不走 LLM，直接判 not_found（item 6：不得因此判 contradicted）
        if not pack.evidences:
            return ClaimVerificationResult(
                policy_id=pack.policy_id,
                claim=claim,
                claim_type=ClaimType.OTHER,
                verdict=ClaimVerdict.NOT_FOUND,
                reason_codes=[ReasonCode.MISSING_EVIDENCE],
                explanation="在当前合同证据中未找到足够依据支持或反驳该说法。",
                conditions=[],
                citation_ids=[],
                citations=[],
            )

        allowed = json.dumps([ev.evidence_id for ev in pack.evidences], ensure_ascii=False)
        context = (
            f"本次唯一合法证据编号列表：{allowed}。\n"
            "证据编号与条款号、页码不同。一条证据可包含多个条款，"
            "核对不同条款时仍须引用该证据的原编号，不得新增或重编 E 编号。\n\n"
            + render_evidence_context(pack)
        )
        last_err: object = "no attempts"
        for attempt in range(self._max_retries + 1):
            try:
                raw = self._call_api(claim, context)
            except Exception as exc:  # 网络 / API 错误
                last_err = exc
                if attempt < self._max_retries:
                    self._retry_count += 1
                continue
            result, ok = self._validate_and_build(raw, claim, pack)
            if ok and result is not None:
                return result
            last_err = "invalid structured output"
            context += f"\n上次输出未通过结构校验。请重新核对 JSON 和引用编号，合法编号仅为 {allowed}。"
            if attempt < self._max_retries:
                self._retry_count += 1

        raise ClaimVerificationError(
            f"DeepSeek 核查结果校验失败（已重试 {self._max_retries} 次）：{last_err}"
        )
