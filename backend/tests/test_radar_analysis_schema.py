"""R2 model output is data, not a source of new event provenance."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.schemas.radar import (
    RadarClauseType,
    RadarEventAnalysis,
    RadarInformationBasis,
    RadarInsuranceType,
)


def _analysis(**changes):
    payload = {
        "summary": "一名消费者反映重大疾病理赔存在争议，相关情况尚未得到确认。",
        "insurance_type": "critical_illness",
        "companies": [],
        "products": [],
        "disease_terms": [],
        "clause_types": ["disease_definition", "claim_condition"],
        "dispute_points": ["重大疾病定义是否满足理赔条件"],
        "keywords": ["重大疾病", "理赔争议"],
        "consumer_impact": "可能影响消费者了解理赔条件及提出异议。",
        "information_basis": "consumer_allegation",
    }
    payload.update(changes)
    return payload


def test_analysis_validates_json_and_preserves_uncertainty() -> None:
    payload = _analysis(insurance_type=None, consumer_impact=None)
    analysis = RadarEventAnalysis.model_validate_json(json.dumps(payload, ensure_ascii=False))

    assert analysis.insurance_type is None
    assert analysis.companies == analysis.products == analysis.disease_terms == []
    assert analysis.clause_types == [
        RadarClauseType.DISEASE_DEFINITION,
        RadarClauseType.CLAIM_CONDITION,
    ]
    assert analysis.information_basis == RadarInformationBasis.CONSUMER_ALLEGATION
    assert RadarInsuranceType.AUTO.value == "auto"
    assert "sources" not in analysis.model_dump()


@pytest.mark.parametrize(
    ("changes", "expected_error"),
    [
        ({"insurance_type": "invented_insurance"}, "insurance_type"),
        ({"clause_types": ["not_a_clause"]}, "clause_types"),
        ({"companies": [123]}, "companies"),
        ({"companies": "某保险公司"}, "companies"),
        ({"companies": ("某保险公司",)}, "companies"),
        ({"keywords": ["重复", "重复"]}, "keywords"),
        ({"summary": "  "}, "summary"),
        ({"summary": "甲" * 181}, "summary"),
        ({"information_basis": "proven_illegal"}, "information_basis"),
        ({"source_url": "https://invented.example"}, "source_url"),
        ({"published_at": "2026-10-21T00:00:00Z"}, "published_at"),
    ],
)
def test_analysis_rejects_invalid_or_untrusted_fields(changes, expected_error) -> None:
    with pytest.raises(ValidationError) as exc_info:
        RadarEventAnalysis.model_validate(_analysis(**changes))
    assert expected_error in str(exc_info.value)


def test_analysis_requires_all_contract_keys_and_valid_json() -> None:
    payload = _analysis()
    del payload["information_basis"]
    with pytest.raises(ValidationError, match="information_basis"):
        RadarEventAnalysis.model_validate(payload)

    with pytest.raises(ValidationError):
        RadarEventAnalysis.model_validate_json('{"summary":')

