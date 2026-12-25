"""R2 event understanding orchestration; no policy matching or user delivery."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import ValidationError

from app.llm.radar_deepseek import DeepSeekRadarGenerator, RadarGenerationError
from app.schemas.radar import RadarEventAnalysis, RadarEventRecord
from app.services.radar_store import RadarAccessError, RadarStore


class RadarAnalyzer(Protocol):
    def analyze(self, event: RadarEventRecord) -> RadarEventAnalysis | dict[str, Any] | str: ...


@dataclass(frozen=True)
class RadarProcessResult:
    status: Literal["processed", "skipped", "failed"]
    event: RadarEventRecord
    error_code: str | None = None


class _InvalidAnalysis(ValueError):
    pass


class _InvalidJSON(_InvalidAnalysis):
    pass


class _InvalidSchema(_InvalidAnalysis):
    pass


_MISCONDUCT = re.compile(r"违法|违规|欺诈|骗保|非法|恶意拒赔|虚假宣传")
_ALLEGATION_QUALIFIER = re.compile(
    r"投诉|指控|指称|声称|主张|质疑|涉嫌|疑似|可能|是否|"
    r"尚未|未经|未被|未获|并未|待核实|争议"
)
_REGULATOR = re.compile(
    r"监管(?:机关|机构|部门|局|总局)|银保监(?:会|局)|"
    r"金融监管(?:总局|局)|国家金融监督管理总局|保监会"
)
_REGULATORY_ACT = re.compile(r"认定|确认|查明|行政处罚|处罚决定|责令整改|罚款")
_COURT = re.compile(r"法院|法庭|裁判文书|判决书")
_JUDICIAL_ACT = re.compile(r"判决|裁定|认定|确认|查明")
_NEGATED_FINDING = re.compile(r"尚未|未经|未被|未获|没有|无正式|无任何|据称|声称|传言")
_URL_LIKE = re.compile(r"(?i)(?:https?://|www\.)")
_BASIS_BY_EVENT_TYPE = {
    "consumer_complaint": {"consumer_allegation"},
    "claim_dispute": {"consumer_allegation", "unconfirmed", "unknown"},
    "regulation": {"regulatory_finding", "unconfirmed", "unknown"},
    "court_case": {"judicial_finding", "unconfirmed", "unknown"},
    "company_notice": {"company_statement", "unconfirmed", "unknown"},
    "media_report": {
        "media_report", "regulatory_finding", "judicial_finding",
        "consumer_allegation", "company_statement", "unconfirmed", "unknown",
    },
}


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_nonfinite(_value: str) -> None:
    raise ValueError("non-finite JSON value")


def _parse_output(value: RadarEventAnalysis | dict[str, Any] | str) -> RadarEventAnalysis:
    """Revalidate even fake or prebuilt model output at the processor boundary."""
    if isinstance(value, RadarEventAnalysis):
        raw = value.model_dump_json()
    elif isinstance(value, dict):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise _InvalidSchema("Output cannot be serialized") from None
    elif isinstance(value, str):
        raw = value
    else:
        raise _InvalidSchema("Output is not a JSON object")
    try:
        data = json.loads(
            raw, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_nonfinite
        )
    except (TypeError, ValueError):
        raise _InvalidJSON("Output is not valid JSON") from None
    if not isinstance(data, dict):
        raise _InvalidSchema("Output is not a JSON object")
    try:
        return RadarEventAnalysis.model_validate_json(raw, strict=True)
    except ValidationError:
        raise _InvalidSchema("Output fails RadarEventAnalysis") from None


def _has_formal_finding(original: str, basis: str) -> bool:
    authority = _REGULATOR if basis == "regulatory_finding" else _COURT
    action = _REGULATORY_ACT if basis == "regulatory_finding" else _JUDICIAL_ACT
    # A filing category or source name is not a finding. The authority and
    # decision must both appear in an original sentence without a negation.
    return any(
        authority.search(sentence) and action.search(sentence)
        and not _NEGATED_FINDING.search(sentence)
        for sentence in re.split(r"[。！？；;\n]", original)
    )


def _validate_against_event(event: RadarEventRecord, analysis: RadarEventAnalysis) -> None:
    """Do not promote an allegation or infer entities absent from the input."""
    basis = analysis.information_basis.value
    if basis not in _BASIS_BY_EVENT_TYPE[event.event_type.value]:
        raise _InvalidAnalysis("Analysis basis conflicts with original event type")
    original = event.title + "。" + event.content
    formally_supported = (
        basis in {"regulatory_finding", "judicial_finding"}
        and _has_formal_finding(original, basis)
    )
    if basis in {"regulatory_finding", "judicial_finding"} and not formally_supported:
        raise _InvalidAnalysis("Original event has no explicit formal finding")
    passages = [analysis.summary, *analysis.dispute_points]
    if analysis.consumer_impact:
        passages.append(analysis.consumer_impact)
    for passage in passages:
        for match in _MISCONDUCT.finditer(passage):
            # A bare “某公司违法” is an assertion. It requires a formal
            # original finding, regardless of the event's filing category.
            if not formally_supported and not _ALLEGATION_QUALIFIER.search(
                passage[max(0, match.start() - 14):match.start()]
            ):
                raise _InvalidAnalysis("Unsupported misconduct assertion")
    output = analysis.model_dump(mode="json")
    for value in output.values():
        texts = value if isinstance(value, list) else [value]
        if any(isinstance(item, str) and _URL_LIKE.search(item) for item in texts):
            raise _InvalidAnalysis("Analysis must not contain source URLs")
    original = re.sub(r"\s+", "", original)
    for term in [*analysis.companies, *analysis.products, *analysis.disease_terms]:
        if re.sub(r"\s+", "", term) not in original:
            raise _InvalidAnalysis("Extracted entity is absent from original event")


def _error_code(exc: Exception) -> str:
    if isinstance(exc, RadarGenerationError):
        return {
            "timeout": "timeout",
            "network": "network",
            "request_failed": "api_error",
            "invalid_json": "invalid_json",
            "invalid_schema": "invalid_schema",
            "invalid_claim_status": "invalid_analysis",
        }.get(exc.reason, "unexpected")
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, ConnectionError):
        return "network"
    if isinstance(exc, _InvalidJSON):
        return "invalid_json"
    if isinstance(exc, _InvalidSchema):
        return "invalid_schema"
    if isinstance(exc, _InvalidAnalysis):
        return "invalid_analysis"
    if isinstance(exc, ValidationError):
        return "invalid_schema"
    return "unexpected"


class RadarProcessor:
    """Process one event or a bounded page with an injected or real analyzer."""

    def __init__(self, store: RadarStore, generator: RadarAnalyzer | None = None) -> None:
        self.store = store
        self.generator = generator if generator is not None else DeepSeekRadarGenerator()

    def process_event(
        self, event_id: str, *, include_test_data: bool = False
    ) -> RadarProcessResult:
        event, token = self.store.claim_event_for_processing(
            event_id, include_test_data=include_test_data
        )
        if token is None:
            return RadarProcessResult("skipped", event)
        try:
            analysis = _parse_output(self.generator.analyze(event))
            _validate_against_event(event, analysis)
            completed = self.store.complete_event_processing(event_id, token, analysis)
            return RadarProcessResult("processed", completed)
        except RadarAccessError:
            # A stale worker's claim may have been superseded. Its late result
            # must not overwrite the newer claim or turn it into a failure.
            current = self.store.get_event(event_id, include_test_data=include_test_data)
            if current is None:
                raise
            return RadarProcessResult("skipped", current)
        except Exception as exc:
            code = _error_code(exc)
            try:
                failed = self.store.fail_event_processing(event_id, token, code)
            except RadarAccessError:
                current = self.store.get_event(event_id, include_test_data=include_test_data)
                if current is None:
                    raise
                return RadarProcessResult("skipped", current)
            return RadarProcessResult("failed", failed, code)

    def process_pending(
        self,
        *,
        limit: int = 100,
        include_test_data: bool = False,
        include_failed: bool = False,
    ) -> list[RadarProcessResult]:
        """Process a finite page; one event failure does not stop the rest."""
        events = self.store.list_events(
            processing_status="pending", limit=limit, include_test_data=include_test_data
        )
        if include_failed and len(events) < limit:
            events += self.store.list_events(
                processing_status="failed", limit=limit - len(events),
                include_test_data=include_test_data,
            )
        results: list[RadarProcessResult] = []
        for event in events:
            try:
                results.append(self.process_event(
                    event.event_id, include_test_data=include_test_data
                ))
            except Exception:
                # A single malformed row or storage issue remains localized.
                # Do not include raw exception text or event content in output.
                results.append(RadarProcessResult("failed", event, "unexpected"))
        return results
